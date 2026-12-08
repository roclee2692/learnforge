"""YAML 兼容层与跨解释器确定性测试。"""
import glob
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import yamlcompat, _yaml_fallback as FB  # noqa: E402

PACKS = Path(__file__).resolve().parents[1] / "src" / "learnforge" / "packs"


class YamlCompat(unittest.TestCase):
    def test_backend_available(self):
        self.assertIn(yamlcompat.BACKEND, ("pyyaml", "stdlib-fallback"))
        self.assertTrue(callable(yamlcompat.safe_load))
        self.assertTrue(callable(yamlcompat.safe_dump))

    def test_fallback_parses_pack_files(self):
        for f in glob.glob(str(PACKS / "*" / "*.yaml")):
            txt = Path(f).read_text(encoding="utf-8")
            val = FB.safe_load(txt)
            self.assertIsInstance(val, dict, f)

    def test_fallback_matches_pyyaml_if_present(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML 不可用（回退解释器）")
        for f in glob.glob(str(PACKS / "*" / "*.yaml")):
            txt = Path(f).read_text(encoding="utf-8")
            self.assertEqual(FB.safe_load(txt), yaml.safe_load(txt), f)

    def test_fallback_roundtrip(self):
        cases = [{"data": "/tmp/x"},
                 {"weights": {"a.b": 0.5, "c.d": 0.5}, "source": "real", "sample_size": 20},
                 {"chapters": [{"id": "c1", "concepts": [{"id": "c1.a", "prereq": ["c1.b"]}]}]},
                 {"exam_date": None, "mode": "exam", "name": "操作系统"}]
        for c in cases:
            for flow in (False, True):
                d = FB.safe_dump(c, default_flow_style=flow, sort_keys=False)
                self.assertEqual(FB.safe_load(d), c)

    def test_cn_map_structure(self):
        val = yamlcompat.safe_load((PACKS / "cn" / "map.yaml").read_text(encoding="utf-8"))
        self.assertIn("chapters", val)
        ids = [c["id"] for ch in val["chapters"] for c in ch["concepts"]]
        self.assertIn("cn.net.subnet", ids)

    def test_unsafe_tag_no_exec(self):
        from unittest import mock
        with mock.patch("os.system", side_effect=AssertionError("exec")) as m:
            try:
                yamlcompat.safe_load("!!python/object/apply:os.system ['x']")
            except Exception:
                pass
            m.assert_not_called()


class Determinism(unittest.TestCase):
    def test_generation_multi_seed_stable(self):
        import tempfile
        from learnforge import cli, pipeline as P
        from learnforge.store import Data
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["os", "db", "cn", "co", "compiler"])
            data = Data(root)
            for seed in (1, 7, 42):
                a = P.generate_questions(data, "cn", count=10, seed=seed)
                b = P.generate_questions(data, "cn", count=10, seed=seed)
                self.assertEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in b["generated"]])

    def test_synth_deterministic(self):
        from learnforge import synth
        self.assertEqual(synth.synth_questions(50, seed=9), synth.synth_questions(50, seed=9))
        self.assertEqual(synth.synth_irt(10, 10, seed=9)[0], synth.synth_irt(10, 10, seed=9)[0])


if __name__ == "__main__":
    unittest.main()