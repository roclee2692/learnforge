"""变异杀伤精确探针 VI：book BM25 精确分数与 find 页码（击杀 avg 公式与 offset 变异体）。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import book as B  # noqa: E402
from learnforge.store import Data  # noqa: E402


def repo(tmp):
    from learnforge import cli
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, ["os"])
    return root, Data(root)


class BookExact(unittest.TestCase):
    def test_bm25_single_doc_exact(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            bd = root / "packs" / "os" / "book"; bd.mkdir(parents=True)
            (bd / "b.pages.jsonl").write_text(
                json.dumps({"pdf_page": 1, "page": 1, "text": "银行家算法用于避免死锁。"}) + "\n", encoding="utf-8")
            self.assertEqual(B.find(data, "os", "银行家")[0]["score"], 0.58)

    def test_bm25_two_doc_exact(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            bd = root / "packs" / "os" / "book"; bd.mkdir(parents=True)
            (bd / "b.pages.jsonl").write_text(
                json.dumps({"pdf_page": 1, "page": 1, "text": "银行家算法用于避免死锁。"}) + "\n" +
                json.dumps({"pdf_page": 2, "page": 2, "text": "调度算法包括 FCFS 与 SJF。"}) + "\n", encoding="utf-8")
            self.assertEqual(B.find(data, "os", "银行家")[0]["score"], 1.33)

    def test_find_page_default_offset(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "b.md"
            md.write_text("# 第一章\n\n银行家算法用于避免死锁。\n", encoding="utf-8")
            B.add(data, "os", str(md))  # 默认 offset=0
            hits = B.find(data, "os", "银行家")
            self.assertEqual(hits[0]["page"], 2)  # 正文在第 2 块；offset=1 变异会使其变 1


if __name__ == "__main__":
    unittest.main()