"""compiler 求解器测试：DFA 最小化前后随机串语言等价、LL(1)/SLR(1) 合法与非法串、
FIRST/FOLLOW 教材例对拍、左递归消除性质、TAC DAG 公共子表达式、活跃变量不动点。"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import compiler_algos as C  # noqa: E402
from learnforge import verifiers  # noqa: E402


class RegexDFA(unittest.TestCase):
    def test_classic_abb(self):
        r = C.regex_dfa("(a|b)*abb")
        self.assertEqual(r["min_dfa_states"], 4)
        for s, want in (("abb", True), ("aabb", True), ("ababb", True),
                        ("ab", False), ("", False), ("aba", False), ("babb", True)):
            self.assertEqual(C.regex_dfa("(a|b)*abb", input=s)["matches"], want, s)

    def test_minimization_language_equivalence(self):
        rng = random.Random(10)
        regexes = ["(a|b)*abb", "a*b*", "(a|b)*", "ab*", "a(b|c)*d",
                   "(ab|c)+", "a?b+", "(a|b)*a(a|b)", "(a*b*)*", "a|b|c"]
        for rex in regexes:
            full = C.regex_dfa(rex, minimize=False)["dfa"]
            mini = C.regex_dfa(rex)["min_dfa"]
            alpha = C.regex_dfa(rex)["alphabet"]
            self.assertLessEqual(mini["num_states"], full["num_states"])
            for _ in range(400):
                s = "".join(rng.choice(alpha) for _ in range(rng.randint(0, 9)))
                self.assertEqual(C._dfa_match(full, s), C._dfa_match(mini, s), f"{rex} {s!r}")

    def test_operators(self):
        self.assertTrue(C.regex_dfa("a+", input="aaa")["matches"])
        self.assertFalse(C.regex_dfa("a+", input="")["matches"])
        self.assertTrue(C.regex_dfa("a?", input="")["matches"])
        self.assertTrue(C.regex_dfa("a?", input="a")["matches"])
        self.assertFalse(C.regex_dfa("a?", input="aa")["matches"])
        self.assertTrue(C.regex_dfa("ε", input="")["matches"])

    def test_invalid(self):
        for bad in ("(a", "a)", "*a", "a||b", ")"):
            with self.assertRaises(ValueError):
                C.regex_dfa(bad)


class FirstFollow(unittest.TestCase):
    def test_dragon_expr(self):
        g = {"E": ["E + T", "T"], "T": ["T * F", "F"], "F": ["( E )", "id"]}
        ff = C.first_follow(g, "E")
        self.assertEqual(ff["first"]["E"], ["(", "id"])
        self.assertEqual(ff["first"]["F"], ["(", "id"])
        self.assertEqual(ff["follow"]["E"], ["$", ")"])
        self.assertEqual(ff["follow"]["T"], ["$", ")", "+"])
        self.assertEqual(ff["follow"]["F"], ["$", ")", "*", "+"])
        # 左递归被消除：E 不再以 E 开头
        self.assertFalse(any(p and p[0] == "E" for p in ff["grammar"]["E"]))

    def test_epsilon_follow(self):
        g = {"S": ["A B"], "A": ["a", "ε"], "B": ["b", "ε"]}
        ff = C.first_follow(g, "S")
        self.assertIn("ε", ff["first"]["A"])
        self.assertEqual(ff["follow"]["A"], ["$", "b"])
        self.assertEqual(ff["follow"]["S"], ["$"])

    def test_left_factoring(self):
        g = {"S": ["a b", "a c"]}
        ff = C.first_follow(g, "S")
        # 提取左公因子后 S 只有一个以 a 开头的产生式
        a_prods = [p for p in ff["grammar"]["S"] if p and p[0] == "a"]
        self.assertEqual(len(a_prods), 1)

    def test_indirect_left_recursion(self):
        g = {"S": ["A a", "b"], "A": ["S c", "d"]}
        ff = C.first_follow(g, "S")
        self.assertFalse(any(p and p[0] == "S" for p in ff["grammar"]["S"]))
        self.assertFalse(any(p and p[0] == "A" for p in ff["grammar"]["A"]))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            C.first_follow({})
        with self.assertRaises(ValueError):
            C.first_follow({"S": ["a"]}, start="X")
        with self.assertRaises(ValueError):
            C.first_follow("S a b")


class LL1(unittest.TestCase):
    def test_ll1_grammar_parse(self):
        g = {"S": ["A B"], "A": ["a A", "ε"], "B": ["b", "ε"]}
        r = C.ll1(g, "S")
        self.assertTrue(r["is_ll1"])
        for s, want in (("a a b", True), ("a b", True), ("b", True), ("", True),
                        ("b a", False), ("a a", True), ("c", False)):
            self.assertEqual(C.ll1(g, "S", input=s)["parse"]["accepted"], want, s)

    def test_conflict_detection(self):
        r = C.ll1({"S": ["a b", "a c"]}, "S")
        self.assertFalse(r["is_ll1"])
        self.assertTrue(r["conflicts"])
        self.assertEqual(r["conflicts"][0]["terminal"], "a")

    def test_parse_steps_trace(self):
        r = C.ll1({"S": ["a S", "ε"]}, "S", input="a a")
        self.assertTrue(r["parse"]["accepted"])
        self.assertTrue(r["parse"]["steps"])
        self.assertIn("stack", r["parse"]["steps"][0])

    def test_left_recursive_not_ll1(self):
        # 左递归消除后 E->T E' 等是 LL(1)
        r = C.ll1({"E": ["E + T", "T"], "T": ["id"]}, "E")
        self.assertTrue(r["is_ll1"])


class LRSLR(unittest.TestCase):
    def test_slr_expr(self):
        g = {"E": ["E + T", "T"], "T": ["T * F", "F"], "F": ["( E )", "id"]}
        r = C.lr_slr(g, "E")
        self.assertTrue(r["is_slr1"])
        self.assertFalse(r["is_lr0"])  # 经典：SLR 可解但 LR(0) 有冲突
        self.assertEqual(r["states"], 12)
        for s, want in (("id + id * id", True), ("( id + id ) * id", True),
                        ("id +", False), ("id id", False), ("( id", False)):
            self.assertEqual(C.lr_slr(g, "E", input=s)["parse"]["accepted"], want, s)

    def test_lr0_grammar(self):
        r = C.lr_slr({"S": ["a S b", "c"]}, "S")
        self.assertTrue(r["is_slr1"])
        self.assertTrue(C.lr_slr({"S": ["a S b", "c"]}, "S", input="a a c b b")["parse"]["accepted"])

    def test_conflict_grammar(self):
        # 二义文法 S -> S S | a 有移进-归约/归约-归约冲突
        r = C.lr_slr({"S": ["S S", "a"]}, "S")
        self.assertFalse(r["is_slr1"])
        self.assertTrue(r["slr_conflicts"])

    def test_items_and_goto(self):
        r = C.lr_slr({"S": ["a"]}, "S")
        self.assertTrue(r["items"])
        self.assertTrue(r["goto"])
        self.assertIn("·", r["items"][0]["items"][0])


class DataflowDAG(unittest.TestCase):
    def test_cse(self):
        tac = ["t1 = a + b", "t2 = a + b", "t3 = t1 * t2", "t4 = a + b"]
        d = C.dataflow_dag(tac=tac)
        self.assertEqual(d["eliminated"], 2)
        self.assertEqual(d["optimized_tac"], ["t1 = a + b", "t2 = t1", "t3 = t1 * t2", "t4 = t1"])

    def test_no_false_cse_after_reassign(self):
        tac = ["t1 = a + b", "a = 5", "t2 = a + b"]
        d = C.dataflow_dag(tac=tac)
        self.assertEqual(d["eliminated"], 0)  # a 被重新赋值，不能复用

    def test_liveness_fixed_point(self):
        blocks = {"B1": ["a = 1", "b = 2", "c = a + b"],
                  "B2": ["d = c + a", "e = d + b"],
                  "B3": ["f = e + c"]}
        edges = [["B1", "B2"], ["B2", "B3"]]
        d = C.dataflow_dag(blocks=blocks, edges=edges, registers=3)
        self.assertEqual(d["liveness"]["OUT"]["B1"], ["a", "b", "c"])
        self.assertEqual(d["liveness"]["IN"]["B2"], ["a", "b", "c"])
        self.assertEqual(d["liveness"]["IN"]["B3"], ["c", "e"])
        self.assertTrue(d["colorable"])

    def test_register_infeasible(self):
        # 三个互相干涉的变量需要 3 色，k=2 不可行
        blocks = {"B": ["x = a + b", "y = x + c", "z = y + a"]}
        d = C.dataflow_dag(blocks=blocks, edges=[], registers=2)
        # a,b,c 在 x=a+b 处两两活跃干涉 → 三角形需 3 色
        self.assertFalse(d["colorable"])
        d3 = C.dataflow_dag(blocks=blocks, edges=[], registers=3)
        self.assertTrue(d3["colorable"])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            C.dataflow_dag()
        with self.assertRaises(ValueError):
            C.dataflow_dag(tac=[])
        with self.assertRaises(ValueError):
            C.dataflow_dag(blocks={"B": ["x = a + b"]}, edges=[["B", "X"]])


class Registry(unittest.TestCase):
    def test_registered(self):
        for name in ("compiler.regex_dfa", "compiler.first_follow", "compiler.ll1",
                     "compiler.lr_slr", "compiler.dataflow_dag"):
            self.assertIn(name, verifiers.REGISTRY)
        self.assertGreaterEqual(len(verifiers.REGISTRY), 45)  # 34 + 6 co + 5 compiler


if __name__ == "__main__":
    unittest.main()