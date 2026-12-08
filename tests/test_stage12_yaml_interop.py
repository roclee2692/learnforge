"""Stage 12 门禁：无 PyYAML 回退解析器必须能读 PyYAML 默认块序列缩进。

PyYAML `safe_dump` 默认把映射键下的序列项输出在与键同级的列（如 `chapters:\\n- id:`），
而原回退解析器只接受更深缩进，导致 Stage 9 SIGKILL 混沌测试在 fallback 模式下把
map.yaml 读成 `chapters: None`。本测试直接覆盖该互操作边界及嵌套序列/回环。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import _yaml_fallback as fb  # noqa: E402


class FallbackPyYamlInteropTests(unittest.TestCase):
    def test_unindented_block_sequence_and_nested_sequence(self):
        text = (
            "chapters:\n"
            "- id: c1\n"
            "  name: 第一章\n"
            "  concepts:\n"
            "  - id: a\n"
            "    name: A\n"
            "    prereq: []\n"
            "  - id: b\n"
            "    name: B\n"
            "    prereq:\n"
            "    - a\n"
            "    lookup_note: 'x: y'\n"
            "weights:\n"
            "  a: 1\n"
            "  b: 2\n"
        )
        doc = fb.safe_load(text)
        self.assertEqual(doc["chapters"][0]["id"], "c1")
        self.assertEqual([c["id"] for c in doc["chapters"][0]["concepts"]], ["a", "b"])
        self.assertEqual(doc["chapters"][0]["concepts"][1]["prereq"], ["a"])
        self.assertEqual(doc["chapters"][0]["concepts"][1]["lookup_note"], "x: y")
        # 回环：dump 后再次解析必须逐值相等
        self.assertEqual(fb.safe_load(fb.safe_dump(doc, allow_unicode=True, sort_keys=False)), doc)

    def test_sequence_at_top_level_and_nested_empty(self):
        doc = fb.safe_load("- id: x\n  tags:\n  - a\n  - b\n- id: y\n  tags: []\n")
        self.assertEqual([x["id"] for x in doc], ["x", "y"])
        self.assertEqual(doc[0]["tags"], ["a", "b"])
        self.assertEqual(doc[1]["tags"], [])


if __name__ == "__main__":
    unittest.main()
