"""MySQL→SQLite 改写器语义一致测试：≥60 条多表/复杂查询，改写结果与独立参考 SQLite 查询在真实数据上比对。"""
import sqlite3
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.sql_rewrite import mysql_to_sqlite  # noqa: E402

# 有序聚合 group_concat(... ORDER BY ...) 需 SQLite >= 3.44；旧版本（如 3.10 自带 3.37）无此能力。
_ORDERED_AGG_CAPABLE = sqlite3.sqlite_version_info >= (3, 44)

DATASET = Path(__file__).resolve().parents[1] / "src/learnforge/packs/db/datasets/school_textbook.sql"

EXTRA = """
CREATE TABLE events(id INTEGER, name TEXT, d TEXT, ts TEXT);
INSERT INTO events VALUES
 (1,'开学','2024-02-26','2024-02-26 08:30:00'),
 (2,'期中','2024-04-15','2024-04-15 14:00:00'),
 (3,'期末','2024-06-20','2024-06-20 09:45:00'),
 (4,'补考','2024-09-01','2024-09-01 10:15:00');
CREATE TABLE nulltest(id INTEGER, a TEXT, b INTEGER);
INSERT INTO nulltest VALUES (1,'x',10),(2,NULL,20),(3,'y',NULL),(4,NULL,NULL);
"""


def setup():
    con = sqlite3.connect(":memory:")
    con.executescript(DATASET.read_text(encoding="utf-8"))
    con.executescript(EXTRA)
    return con


def rows(con, sql):
    cur = con.execute(sql)
    return [tuple(r) for r in cur.fetchall()]


# (mysql_sql, reference_sqlite_sql) —— 参考独立表达相同语义
CASES = [
    # IF 家族
    ("SELECT IF(Sage>=20,'senior','junior') FROM Student",
     "SELECT CASE WHEN Sage>=20 THEN 'senior' ELSE 'junior' END FROM Student"),
    ("SELECT Sname, IF(Ssex='男','M','F') FROM Student",
     "SELECT Sname, CASE WHEN Ssex='男' THEN 'M' ELSE 'F' END FROM Student"),
    ("SELECT IF(Grade>=90,'A',IF(Grade>=80,'B','C')) FROM SC",
     "SELECT CASE WHEN Grade>=90 THEN 'A' ELSE CASE WHEN Grade>=80 THEN 'B' ELSE 'C' END END FROM SC"),
    ("SELECT Sname FROM Student WHERE IF(Sage>19,1,0)=1",
     "SELECT Sname FROM Student WHERE CASE WHEN Sage>19 THEN 1 ELSE 0 END=1"),
    ("SELECT IF(Sdept='CS',Sage,NULL) FROM Student",
     "SELECT CASE WHEN Sdept='CS' THEN Sage ELSE NULL END FROM Student"),
    ("SELECT Cno, IF(Grade>85,'high','low') FROM SC WHERE Cno='1'",
     "SELECT Cno, CASE WHEN Grade>85 THEN 'high' ELSE 'low' END FROM SC WHERE Cno='1'"),
    ("SELECT IFNULL(a,'NA') FROM nulltest", "SELECT COALESCE(a,'NA') FROM nulltest"),
    ("SELECT IFNULL(b,0)+1 FROM nulltest", "SELECT COALESCE(b,0)+1 FROM nulltest"),
    ("SELECT IFNULL(Cpno,'root') FROM Course", "SELECT COALESCE(Cpno,'root') FROM Course"),
    ("SELECT Sname, IFNULL(Sdept,'unknown') FROM Student",
     "SELECT Sname, COALESCE(Sdept,'unknown') FROM Student"),
    ("SELECT IF(a IS NULL, b, 0) FROM nulltest",
     "SELECT CASE WHEN a IS NULL THEN b ELSE 0 END FROM nulltest"),
    ("SELECT IFNULL(a, IFNULL(CAST(b AS TEXT),'empty')) FROM nulltest",
     "SELECT COALESCE(a, COALESCE(CAST(b AS TEXT),'empty')) FROM nulltest"),
    # CONCAT 家族
    ("SELECT CONCAT(Sname,'(',Sdept,')') FROM Student",
     "SELECT Sname||'('||Sdept||')' FROM Student"),
    ("SELECT CONCAT(Sno,'-',Cno) FROM SC", "SELECT Sno||'-'||Cno FROM SC"),
    ("SELECT CONCAT_WS(',',Sname,Sdept) FROM Student",
     "SELECT Sname||','||Sdept FROM Student"),
    ("SELECT CONCAT(Cname,'[',Ccredit,']') FROM Course",
     "SELECT Cname||'['||Ccredit||']' FROM Course"),
    ("SELECT CONCAT(Sname, IFNULL(Sdept,'?')) FROM Student",
     "SELECT Sname||COALESCE(Sdept,'?') FROM Student"),
    ("SELECT CONCAT_WS('-',Sno,Cno,CAST(Grade AS TEXT)) FROM SC",
     "SELECT Sno||'-'||Cno||'-'||CAST(Grade AS TEXT) FROM SC"),
    # 日期函数
    ("SELECT YEAR(d) FROM events", "SELECT CAST(strftime('%Y',d) AS INTEGER) FROM events"),
    ("SELECT MONTH(d) FROM events", "SELECT CAST(strftime('%m',d) AS INTEGER) FROM events"),
    ("SELECT DAY(d) FROM events", "SELECT CAST(strftime('%d',d) AS INTEGER) FROM events"),
    ("SELECT name, YEAR(d) FROM events WHERE MONTH(d)=6",
     "SELECT name, CAST(strftime('%Y',d) AS INTEGER) FROM events WHERE CAST(strftime('%m',d) AS INTEGER)=6"),
    ("SELECT HOUR(ts), MINUTE(ts) FROM events",
     "SELECT CAST(strftime('%H',ts) AS INTEGER), CAST(strftime('%M',ts) AS INTEGER) FROM events"),
    ("SELECT DATE_FORMAT(d,'%Y-%m') FROM events", "SELECT strftime('%Y-%m',d) FROM events"),
    ("SELECT DATE_FORMAT(d,'%Y年%m月') FROM events", "SELECT strftime('%Y年%m月',d) FROM events"),
    ("SELECT DATE_FORMAT(ts,'%H:%i') FROM events", "SELECT strftime('%H:%M',ts) FROM events"),
    ("SELECT name FROM events WHERE DATE_FORMAT(d,'%Y')='2024'",
     "SELECT name FROM events WHERE strftime('%Y',d)='2024'"),
    ("SELECT DATE_FORMAT(d,'%d/%m/%Y') FROM events", "SELECT strftime('%d/%m/%Y',d) FROM events"),
    ("SELECT DATEDIFF('2024-06-20','2024-02-26')",
     "SELECT CAST(julianday('2024-06-20')-julianday('2024-02-26') AS INTEGER)"),
    ("SELECT name, DATEDIFF(d,'2024-01-01') FROM events",
     "SELECT name, CAST(julianday(d)-julianday('2024-01-01') AS INTEGER) FROM events"),
    ("SELECT DATEDIFF('2024-09-01',d) FROM events",
     "SELECT CAST(julianday('2024-09-01')-julianday(d) AS INTEGER) FROM events"),
    ("SELECT name FROM events WHERE DATEDIFF(d,'2024-04-01')>0",
     "SELECT name FROM events WHERE CAST(julianday(d)-julianday('2024-04-01') AS INTEGER)>0"),
    # GROUP_CONCAT
    ("SELECT GROUP_CONCAT(Sname) FROM Student", "SELECT group_concat(Sname) FROM Student"),
    ("SELECT GROUP_CONCAT(Sname SEPARATOR ';') FROM Student",
     "SELECT group_concat(Sname,';') FROM Student"),
    ("SELECT GROUP_CONCAT(Sname ORDER BY Sage) FROM Student",
     "SELECT group_concat(Sname ORDER BY Sage) FROM Student"),
    ("SELECT GROUP_CONCAT(Sname ORDER BY Sage DESC SEPARATOR '|') FROM Student",
     "SELECT group_concat(Sname,'|' ORDER BY Sage DESC) FROM Student"),
    ("SELECT Sdept, GROUP_CONCAT(Sname ORDER BY Sname SEPARATOR ',') FROM Student GROUP BY Sdept",
     "SELECT Sdept, group_concat(Sname,',' ORDER BY Sname) FROM Student GROUP BY Sdept"),
    ("SELECT Cno, GROUP_CONCAT(Sno ORDER BY Grade DESC SEPARATOR '/') FROM SC GROUP BY Cno",
     "SELECT Cno, group_concat(Sno,'/' ORDER BY Grade DESC) FROM SC GROUP BY Cno"),
    # LIMIT offset,count
    ("SELECT Sname FROM Student ORDER BY Sno LIMIT 1,2",
     "SELECT Sname FROM Student ORDER BY Sno LIMIT 2 OFFSET 1"),
    ("SELECT Cno FROM Course ORDER BY Cno LIMIT 0,3",
     "SELECT Cno FROM Course ORDER BY Cno LIMIT 3 OFFSET 0"),
    ("SELECT Sno,Cno FROM SC ORDER BY Sno,Cno LIMIT 2,4",
     "SELECT Sno,Cno FROM SC ORDER BY Sno,Cno LIMIT 4 OFFSET 2"),
    ("SELECT name FROM events ORDER BY d LIMIT 1,3",
     "SELECT name FROM events ORDER BY d LIMIT 3 OFFSET 1"),
    ("SELECT Sname FROM Student LIMIT 3", "SELECT Sname FROM Student LIMIT 3"),
    # 反引号
    ("SELECT `Sname`,`Sdept` FROM `Student`", 'SELECT "Sname","Sdept" FROM "Student"'),
    ("SELECT `Cname` FROM `Course` WHERE `Ccredit`>=4", 'SELECT "Cname" FROM "Course" WHERE "Ccredit">=4'),
    ("SELECT `Sno`,COUNT(*) FROM `SC` GROUP BY `Sno`", 'SELECT "Sno",COUNT(*) FROM "SC" GROUP BY "Sno"'),
    ("SELECT `name` FROM `events` WHERE `d`>'2024-04-01'", 'SELECT "name" FROM "events" WHERE "d">\'2024-04-01\''),
    # 字符串函数
    ("SELECT SUBSTRING(Sname,1,1) FROM Student", "SELECT substr(Sname,1,1) FROM Student"),
    ("SELECT SUBSTRING(Cname,2,3) FROM Course", "SELECT substr(Cname,2,3) FROM Course"),
    ("SELECT LOCATE('数据',Cname) FROM Course", "SELECT instr(Cname,'数据') FROM Course"),
    ("SELECT CHAR_LENGTH(Sname) FROM Student", "SELECT length(Sname) FROM Student"),
    ("SELECT LCASE(Sdept) FROM Student", "SELECT lower(Sdept) FROM Student"),
    ("SELECT UCASE(Sdept) FROM Student", "SELECT upper(Sdept) FROM Student"),
    # 多表复杂 + 嵌套组合
    ("SELECT S.Sname, IF(C.Grade>=90,'优','良') FROM Student S JOIN SC C ON S.Sno=C.Sno",
     "SELECT S.Sname, CASE WHEN C.Grade>=90 THEN '优' ELSE '良' END FROM Student S JOIN SC C ON S.Sno=C.Sno"),
    ("SELECT CONCAT(S.Sname,'-',C2.Cname) FROM Student S JOIN SC C ON S.Sno=C.Sno JOIN Course C2 ON C.Cno=C2.Cno",
     "SELECT S.Sname||'-'||C2.Cname FROM Student S JOIN SC C ON S.Sno=C.Sno JOIN Course C2 ON C.Cno=C2.Cno"),
    ("SELECT Sdept, IFNULL(GROUP_CONCAT(Sname ORDER BY Sname SEPARATOR ','),'none') FROM Student GROUP BY Sdept",
     "SELECT Sdept, COALESCE(group_concat(Sname,',' ORDER BY Sname),'none') FROM Student GROUP BY Sdept"),
    ("SELECT Sname, IF(Sage>(SELECT AVG(Sage) FROM Student),'above','below') FROM Student",
     "SELECT Sname, CASE WHEN Sage>(SELECT AVG(Sage) FROM Student) THEN 'above' ELSE 'below' END FROM Student"),
    ("SELECT Cno, IF(AVG(Grade)>=85,'pass','fail') FROM SC GROUP BY Cno",
     "SELECT Cno, CASE WHEN AVG(Grade)>=85 THEN 'pass' ELSE 'fail' END FROM SC GROUP BY Cno"),
    ("SELECT Sname FROM Student WHERE Sno IN (SELECT Sno FROM SC WHERE Grade>85) AND IF(Sdept='CS',1,0)=1",
     "SELECT Sname FROM Student WHERE Sno IN (SELECT Sno FROM SC WHERE Grade>85) AND CASE WHEN Sdept='CS' THEN 1 ELSE 0 END=1"),
    ("SELECT CONCAT(Sname,':',IFNULL(CAST(Sage AS TEXT),'?')) FROM Student ORDER BY Sno LIMIT 1,3",
     "SELECT Sname||':'||COALESCE(CAST(Sage AS TEXT),'?') FROM Student ORDER BY Sno LIMIT 3 OFFSET 1"),
    ("SELECT S.Sname, C.Cname, IF(SC.Grade>=90,'A','B') FROM Student S, Course C, SC WHERE S.Sno=SC.Sno AND C.Cno=SC.Cno",
     "SELECT S.Sname, C.Cname, CASE WHEN SC.Grade>=90 THEN 'A' ELSE 'B' END FROM Student S, Course C, SC WHERE S.Sno=SC.Sno AND C.Cno=SC.Cno"),
    ("SELECT IFNULL(a,'N') AS x, IF(b>15,'big','small') AS y FROM nulltest ORDER BY id",
     "SELECT COALESCE(a,'N') AS x, CASE WHEN b>15 THEN 'big' ELSE 'small' END AS y FROM nulltest ORDER BY id"),
    ("SELECT CONCAT_WS('|',IFNULL(a,'?'),CAST(IFNULL(b,0) AS TEXT)) FROM nulltest",
     "SELECT COALESCE(a,'?')||'|'||CAST(COALESCE(b,0) AS TEXT) FROM nulltest"),
    ("SELECT name, DATE_FORMAT(d,'%Y-%m') AS ym, DATEDIFF(d,'2024-01-01') AS doy FROM events ORDER BY d",
     "SELECT name, strftime('%Y-%m',d) AS ym, CAST(julianday(d)-julianday('2024-01-01') AS INTEGER) AS doy FROM events ORDER BY d"),
    ("SELECT Sdept, COUNT(*) AS n, GROUP_CONCAT(Sname ORDER BY Sage SEPARATOR ';') FROM Student GROUP BY Sdept HAVING COUNT(*)>=1",
     "SELECT Sdept, COUNT(*) AS n, group_concat(Sname,';' ORDER BY Sage) FROM Student GROUP BY Sdept HAVING COUNT(*)>=1"),
]


class SqlRewrite(unittest.TestCase):
    def setUp(self):
        self.con = setup()
        self.addCleanup(self.con.close)

    def test_at_least_60_cases(self):
        self.assertGreaterEqual(len(CASES), 60)

    def test_semantic_equivalence(self):
        skipped = 0
        for i, (mysql, ref) in enumerate(CASES):
            rewritten = mysql_to_sqlite(mysql)
            if not _ORDERED_AGG_CAPABLE and "group_concat" in rewritten and "ORDER BY" in rewritten:
                skipped += 1  # 旧 SQLite 无有序聚合能力（版本守卫，见 release_readiness.md）
                continue
            try:
                got = rows(self.con, rewritten)
            except sqlite3.Error as e:
                self.fail(f"case {i} 改写后执行失败: {e}\n  mysql={mysql}\n  rewritten={rewritten}")
            want = rows(self.con, ref)
            self.assertEqual(Counter(got), Counter(want),
                             f"case {i} 语义不一致\n  mysql={mysql}\n  rewritten={rewritten}\n  got={got}\n  want={want}")
        if _ORDERED_AGG_CAPABLE:
            self.assertEqual(skipped, 0)  # 现代 SQLite 上全部 68 条实跑

    def test_idempotent_on_plain_sqlite(self):
        plain = "SELECT Sname FROM Student WHERE Sage>19 ORDER BY Sno"
        self.assertEqual(mysql_to_sqlite(plain), plain)

    def test_string_literals_preserved(self):
        sql = "SELECT IF(Sname='a,b','x;y','p(q)') FROM Student"
        out = mysql_to_sqlite(sql)
        self.assertIn("'a,b'", out)
        self.assertIn("'x;y'", out)
        self.assertIn("'p(q)'", out)

    def test_nested_functions(self):
        sql = "SELECT IFNULL(CONCAT(Sname,IF(Sage>19,'*','')), 'none') FROM Student"
        ref = "SELECT COALESCE(Sname||CASE WHEN Sage>19 THEN '*' ELSE '' END, 'none') FROM Student"
        self.assertEqual(Counter(rows(self.con, mysql_to_sqlite(sql))), Counter(rows(self.con, ref)))


if __name__ == "__main__":
    unittest.main()