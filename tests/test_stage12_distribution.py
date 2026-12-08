"""Stage 12 门禁：纯标准库离线 wheel、干净 venv 安装与全链路分发烟测。

本测试把仓库源码留在仓库内，但安装与运行都在临时目录进行：
1. 用 `scripts/stage12_offline_wheel.py` 构建固定时间戳 wheel，并重复构建验证确定性；
2. 新建干净 venv，`pip install --no-deps --no-index` 安装该 wheel（刻意不装 PyYAML，
   同时验证无 PyYAML 的纯标准库回退）；
3. 从与源码无关的 cwd 运行 init-data → migrate → doctor → selftest → briefing；
4. 真实 stdio MCP initialize/tools/list/ping 握手；
5. 启动 wheel 自带的 `lf serve`，读取 `/workbench`、`/api/overview`、`/api/doctor`；
6. 核验 wheel 内含 9 包、UI、德语本地原文、entry_points、RECORD，且无 pycache/holdout。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "stage12_offline_wheel.py"
PACKS = ["os", "db", "cn", "co", "compiler", "ds", "linux", "dip", "german"]


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def python_bin():
    candidate = Path(sys.base_prefix) / "bin" / f"python{sys.version_info.major}.{sys.version_info.minor}"
    if candidate.exists():
        return str(candidate)
    return sys.executable


class Stage12DistributionTests(unittest.TestCase):
    def test_offline_wheel_clean_venv_and_all_surfaces(self):
        py = python_bin()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            run_dir = td / "unrelated-cwd"
            run_dir.mkdir()
            self.assertNotIn(str(REPO), str(run_dir))
            wheel_dir = td / "wheelhouse"
            wheel_dir.mkdir()
            # 1) 两次离线构建，固定时间戳/排序/RECORD 应逐字节确定
            reports = []
            for _ in range(2):
                p = subprocess.run([sys.executable, "-B", str(SCRIPT), "--out", str(wheel_dir), "--json"],
                                   capture_output=True, text=True, timeout=120,
                                   env={**os.environ, "PYTHONPATH": ""})
                self.assertEqual(p.returncode, 0, p.stderr)
                reports.append(json.loads(p.stdout))
            self.assertEqual(reports[0]["sha256"], reports[1]["sha256"], "wheel 不确定")
            r = reports[0]
            self.assertTrue(r["ok"], r["required"])
            self.assertEqual(r["version"], "2.0.1")
            self.assertTrue(all(r["required"].values()), r["required"])
            wheel = Path(r["wheel"])
            self.assertTrue(wheel.exists())
            with zipfile.ZipFile(wheel) as zf:
                names = set(zf.namelist())
                self.assertIn("learnforge-2.0.1.dist-info/entry_points.txt", names)
                self.assertIn("learnforge-2.0.1.dist-info/METADATA", names)
                meta = zf.read("learnforge-2.0.1.dist-info/METADATA").decode()
                self.assertIn("Requires-Dist: pyyaml>=6", meta)
                self.assertFalse(any("__pycache__" in n or n.endswith(".pyc") for n in names))
                self.assertFalse(any("holdout" in n.split("/") for n in names))

            # 2) 干净 venv + 本地 wheel 安装，禁用联网与依赖下载
            venv = td / "venv"
            p = subprocess.run([py, "-m", "venv", str(venv)], capture_output=True, text=True,
                               timeout=180)
            self.assertEqual(p.returncode, 0, p.stderr)
            vpy = venv / "bin" / "python"
            lf = venv / "bin" / "lf"
            self.assertTrue(vpy.exists())
            env = {
                "PATH": f"{venv / 'bin'}:{os.environ.get('PATH', '')}",
                "HOME": str(td / "home"),
                "LF_DATA": str(td / "data"),
                "PYTHONPATH": "",
                "PYTHONUTF8": "1",
                "PIP_NO_INDEX": "1",
                "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "LF_MCP_NO_WEB": "1",
                "LF_MCP_NO_LOG": "1",
            }
            (td / "home").mkdir()
            inst = subprocess.run([str(vpy), "-m", "pip", "install", "--no-deps", "--no-index",
                                   str(wheel)], cwd=str(run_dir), capture_output=True, text=True,
                                  env=env, timeout=180)
            self.assertEqual(inst.returncode, 0, inst.stdout + inst.stderr)
            listed = subprocess.run([str(vpy), "-m", "pip", "list", "--format=json"],
                                    cwd=str(run_dir), capture_output=True, text=True, env=env,
                                    timeout=60)
            installed = {x["name"].lower() for x in json.loads(listed.stdout)}
            self.assertIn("learnforge", installed)
            self.assertNotIn("pyyaml", installed, "干净 venv 不应有 PyYAML（验证标准库回退）")
            probe = subprocess.run([str(vpy), "-c",
                                    "import learnforge,sys; print(learnforge.__version__); print(learnforge.__file__)"],
                                   cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(probe.returncode, 0, probe.stderr)
            self.assertEqual(probe.stdout.splitlines()[0], "2.0.1")
            self.assertIn(str(venv), probe.stdout.splitlines()[1])

            # 3) 从与源码无关的 cwd 跑真实 CLI 全链路
            init = subprocess.run([str(lf), "init-data", env["LF_DATA"], "--packs", ",".join(PACKS)],
                                  cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(init.returncode, 0, init.stderr)
            migrate = subprocess.run([str(lf), "migrate", env["LF_DATA"]],
                                     cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(migrate.returncode, 0, migrate.stderr)
            doctor = subprocess.run([str(lf), "doctor", "--json"],
                                    cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=180)
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            doc = json.loads(doctor.stdout)
            self.assertTrue(doc["data"]["ok"], doc)
            selftest = subprocess.run([str(lf), "selftest", "--json"],
                                      cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=180)
            self.assertEqual(selftest.returncode, 0, selftest.stderr)
            st = json.loads(selftest.stdout)
            self.assertTrue(st["all_passed"], st)
            self.assertEqual(set(st["packs"]), set(PACKS))
            brief = subprocess.run([str(lf), "briefing", "--pack", "german", "--max-chars", "300"],
                                   cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(brief.returncode, 0, brief.stderr)
            self.assertTrue(brief.stdout.strip())
            self.assertLessEqual(len(brief.stdout.strip()), 300)

            # 4) 真实 MCP stdio 握手
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "stage12-clean", "version": "1"}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
            ]
            mcp = subprocess.run([str(lf), "mcp"], cwd=str(run_dir),
                                 input="\n".join(json.dumps(x) for x in reqs) + "\n",
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(mcp.returncode, 0, mcp.stderr)
            replies = [json.loads(x) for x in mcp.stdout.splitlines() if x.strip()]
            self.assertEqual([x["id"] for x in replies], [1, 2, 3])
            self.assertEqual(replies[0]["result"]["serverInfo"]["version"], "2.0.1")
            self.assertEqual(len(replies[1]["result"]["tools"]), 40)
            self.assertFalse(any("error" in x for x in replies))

            # 5) wheel 自带 serve：/workbench + /api/overview + /api/doctor
            port = free_port()
            srv = subprocess.Popen([str(lf), "serve", "--port", str(port)], cwd=str(run_dir),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env=env)
            try:
                base = f"http://127.0.0.1:{port}"
                for _ in range(150):
                    try:
                        with urllib.request.urlopen(base + "/health", timeout=0.5) as resp:
                            health = json.load(resp)
                        break
                    except Exception:
                        import time
                        time.sleep(0.05)
                else:
                    self.fail("干净 venv 的 lf serve 未在 10s 内就绪")
                self.assertEqual(health["version"], "2.0.1")
                with urllib.request.urlopen(base + "/workbench", timeout=5) as resp:
                    html = resp.read().decode()
                self.assertIn("LearnForge", html)
                with urllib.request.urlopen(base + "/api/overview", timeout=10) as resp:
                    ov = json.load(resp)
                self.assertEqual(len(ov["packs"]), 9)
                with urllib.request.urlopen(base + "/api/doctor?pack=german", timeout=15) as resp:
                    doctor_api = json.load(resp)
                self.assertTrue(doctor_api["data"]["ok"], doctor_api)
                # 安装后的资源文件（不是源码树）可读且含本地来源原文
                with urllib.request.urlopen(base + "/workbench.js", timeout=5) as resp:
                    self.assertIn(b"LearnForge", resp.read())
            finally:
                srv.kill()
                srv.wait(timeout=10)

            # 6) 安装包内的 9 包/UI/德语 sources 与 CLI 入口
            res = subprocess.run([str(vpy), "-c", (
                "from importlib import resources; import learnforge; "
                "p=resources.files('learnforge').joinpath('packs/german/sources/chunks.md'); "
                "u=resources.files('learnforge').joinpath('ui/workbench.js'); "
                "print(p.read_text(encoding='utf-8')[:20]); print(u.is_file())"
            )], cwd=str(run_dir), capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("德语", res.stdout)
            self.assertIn("True", res.stdout)
            self.assertEqual((td / "data" / "packs" / "german" / "sources" / "chunks.md").exists(), True)


if __name__ == "__main__":
    unittest.main()
