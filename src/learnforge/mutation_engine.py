"""零外部依赖 Python AST 变异测试引擎。

≥8 类真实变异算子：算术替换、比较边界偏移、逻辑翻转、常数 ±1、索引切片偏移、
分支取反、返回值破坏、循环提前中断。单变异体超时保护、分模块运行。
变异体注入子进程 sys.modules 后跑关联测试套件：测试失败= killed，全过= survived，超时= timeout。
"""
from __future__ import annotations

import ast
import copy
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent


# ---------------------------------------------------------------- 变异算子

class _Mutator(ast.NodeTransformer):
    """在指定目标节点施加单一变异。target 为 (lineno, col_offset, kind) 定位。"""
    def __init__(self, target, op):
        self.target = target
        self.op = op
        self.done = False

    def _hit(self, node):
        return (getattr(node, "lineno", None), getattr(node, "col_offset", None)) == self.target[:2]

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done:
            arith = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult,
                     ast.FloorDiv: ast.Mod, ast.Mod: ast.FloorDiv}
            if self.op == "arith" and type(node.op) in arith:
                node.op = arith[type(node.op)]()
                self.done = True
        return node

    def visit_Compare(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "compare":
            swap = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
                    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In,
                    ast.Is: ast.IsNot, ast.IsNot: ast.Is}
            if not any(type(o) in swap for o in node.ops):
                return node
            new = [swap.get(type(o), type(o))() for o in node.ops]
            node.ops = new
            self.done = True
        return node

    def visit_BoolOp(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "logic":
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            self.done = True
        return node

    def visit_Constant(self, node):
        if self._hit(node) and not self.done and self.op == "const":
            if isinstance(node.value, int) and not isinstance(node.value, bool):
                node.value = node.value + 1
                self.done = True
            elif isinstance(node.value, float):
                node.value = node.value + 1.0
                self.done = True
        return node

    def visit_Subscript(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "index":
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
                node.slice.value = node.slice.value + 1
                self.done = True
            elif isinstance(node.slice, ast.Name):
                node.slice = ast.BinOp(left=node.slice, op=ast.Add(), right=ast.Constant(value=1))
                self.done = True
        return node

    def visit_If(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "branch":
            node.test = ast.UnaryOp(op=ast.Not(), operand=node.test)
            self.done = True
        return node

    def visit_Return(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "return":
            node.value = ast.Constant(value=None)
            self.done = True
        return node

    def visit_For(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "loop":
            node.body.insert(0, ast.Break())
            ast.fix_missing_locations(node)
            self.done = True
        return node

    def visit_While(self, node):
        self.generic_visit(node)
        if self._hit(node) and not self.done and self.op == "loop":
            node.body.insert(0, ast.Break())
            ast.fix_missing_locations(node)
            self.done = True
        return node


def _sites(tree):
    """枚举可变异位点：(lineno, col, op, 描述)。"""
    out = []
    for node in ast.walk(tree):
        ln, col = getattr(node, "lineno", None), getattr(node, "col_offset", None)
        if ln is None:
            continue
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod):
            out.append((ln, col, "arith", type(node.op).__name__))
        elif isinstance(node, ast.Compare):
            out.append((ln, col, "compare", "cmp"))
        elif isinstance(node, ast.BoolOp):
            out.append((ln, col, "logic", type(node.op).__name__))
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            out.append((ln, col, "const", repr(node.value)))
        elif isinstance(node, ast.Subscript):
            out.append((ln, col, "index", "subscript"))
        elif isinstance(node, ast.If):
            out.append((ln, col, "branch", "if"))
        elif isinstance(node, ast.Return) and node.value is not None:
            out.append((ln, col, "return", "return"))
        elif isinstance(node, (ast.For, ast.While)):
            out.append((ln, col, "loop", type(node).__name__))
    return out


def generate_mutants(source, max_per_op=None, ops=None):
    """返回变异体列表：{id, op, line, col, desc, source(变异后完整源码)}。"""
    tree = ast.parse(source)
    sites = _sites(tree)
    if ops:
        sites = [s for s in sites if s[2] in ops]
    by_op = {}
    mutants = []
    for (ln, col, op, desc) in sites:
        by_op.setdefault(op, 0)
        if max_per_op and by_op[op] >= max_per_op:
            continue
        mtree = copy.deepcopy(tree)
        mut = _Mutator((ln, col, op), op)
        mut.visit(mtree)
        if not mut.done:
            continue
        ast.fix_missing_locations(mtree)
        try:
            new_src = ast.unparse(mtree)
            compile(new_src, "<mutant>", "exec")
        except Exception:
            continue
        if new_src == source:
            continue
        by_op[op] += 1
        mutants.append({"id": f"{op}@{ln}:{col}", "op": op, "line": ln, "col": col,
                        "desc": desc, "source": new_src})
    return mutants


# ---------------------------------------------------------------- 子进程运行

_RUNNER = '''
import sys, types, importlib, unittest, json
name = sys.argv[1]
mutant_file = sys.argv[2]
test_names = sys.argv[3].split(",")
src = open(mutant_file, encoding="utf-8").read()
parent_name, _, leaf = name.rpartition(".")
mod = types.ModuleType(name)
mod.__name__ = name
mod.__package__ = parent_name
mod.__file__ = mutant_file
sys.modules[name] = mod
try:
    exec(compile(src, mutant_file, "exec"), mod.__dict__)
    if parent_name:
        parent = importlib.import_module(parent_name)
        setattr(parent, leaf, mod)
except Exception as e:
    print(json.dumps({"status": "error", "detail": repr(e)})); sys.exit(0)
loader = unittest.TestLoader()
try:
    suite = loader.loadTestsFromNames(test_names)
except Exception as e:
    print(json.dumps({"status": "error", "detail": repr(e)})); sys.exit(0)
import io
buf = io.StringIO()
res = unittest.TextTestRunner(stream=buf, verbosity=0).run(suite)
status = "survived" if res.wasSuccessful() else "killed"
print(json.dumps({"status": status, "tests": res.testsRun,
                  "failures": len(res.failures) + len(res.errors)}))
'''


def run_mutant(module_name, mutant_source, test_names, timeout=30):
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
        f.write(mutant_source)
        mfile = f.name
    try:
        p = subprocess.run([sys.executable, "-B", "-c", _RUNNER, module_name, mfile,
                            ",".join(test_names)],
                           capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, PYTHONPATH=str(SRC.parent)))
        line = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""
        try:
            return json.loads(line)
        except Exception:
            return {"status": "error", "detail": (p.stderr or p.stdout)[-300:]}
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    finally:
        os.unlink(mfile)


def module_source(module_name):
    mod = importlib.import_module(module_name)
    return Path(mod.__file__).read_text(encoding="utf-8")


def run_module(module_name, test_names, max_per_op=4, timeout=30, ops=None):
    src = module_source(module_name)
    mutants = generate_mutants(src, max_per_op=max_per_op, ops=ops)
    results = []
    for m in mutants:
        r = run_mutant(module_name, m["source"], test_names, timeout=timeout)
        results.append({"id": m["id"], "op": m["op"], "line": m["line"], "col": m["col"],
                        "desc": m["desc"], "status": r["status"], "detail": r.get("detail", "")})
    killed = sum(1 for r in results if r["status"] == "killed")
    survived = [r for r in results if r["status"] == "survived"]
    timeout_n = sum(1 for r in results if r["status"] == "timeout")
    error_n = sum(1 for r in results if r["status"] == "error")
    denom = len(results) - timeout_n - error_n
    rate = killed / denom if denom else 0.0
    return {"module": module_name, "total": len(results), "killed": killed,
            "survived": len(survived), "timeout": timeout_n, "error": error_n,
            "kill_rate": round(rate, 4), "survivors": survived, "results": results}