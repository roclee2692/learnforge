"""Stage 12: 纯标准库离线 wheel 构建与资产核验。

环境未安装 build/hatchling/wheel，且封板禁止联网。本脚本按 PEP 427 直接构造
`learnforge-<version>-py3-none-any.whl`：固定时间戳、排序成员、逐文件 SHA-256 RECORD、
METADATA/WHEEL/entry_points.txt，全部只用 Python 标准库。构建后可立即用
`pip install --no-deps --no-index <wheel>` 在干净 venv 中验证。

用法：
  python scripts/stage12_offline_wheel.py [--out dist] [--json]
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
SKIP_PARTS = {"__pycache__"}


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _record_hash(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode("ascii")


def _version() -> str:
    doc = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    return str(doc["project"]["version"])


def _project_files() -> list[tuple[str, bytes]]:
    files: list[tuple[str, bytes]] = []
    for p in sorted((SRC / "learnforge").rglob("*")):
        if not p.is_file() or any(part in SKIP_PARTS for part in p.parts):
            continue
        if p.suffix in (".pyc", ".pyo"):
            continue
        rel = p.relative_to(SRC).as_posix()
        files.append((rel, p.read_bytes()))
    return files


def build_wheel(out_dir: Path | str = REPO / "dist") -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    version = _version()
    name = f"learnforge-{version}-py3-none-any.whl"
    wheel = out / name
    dist_info = f"learnforge-{version}.dist-info"
    members = _project_files()

    metadata = (
        "Metadata-Version: 2.1\n"
        "Name: learnforge\n"
        f"Version: {version}\n"
        "Summary: AI 驱动的长期学习系统：引擎层（判分、验算、排期、统计）\n"
        "Requires-Python: >=3.11\n"
        "Requires-Dist: pyyaml>=6\n"
        "Provides-Extra: book\n"
        "Requires-Dist: pypdf>=4; extra == 'book'\n"
    ).encode("utf-8")
    wheel_meta = (
        "Wheel-Version: 1.0\n"
        "Generator: learnforge.stage12-offline-wheel\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
    ).encode("utf-8")
    entry_points = b"[console_scripts]\nlf = learnforge.cli:main\n"
    top_level = b"learnforge\n"
    extras = [
        (f"{dist_info}/METADATA", metadata),
        (f"{dist_info}/WHEEL", wheel_meta),
        (f"{dist_info}/entry_points.txt", entry_points),
        (f"{dist_info}/top_level.txt", top_level),
    ]
    all_members = members + extras

    record_lines = [f"{arc},sha256={_record_hash(raw)},{len(raw)}" for arc, raw in all_members]
    record_lines.append(f"{dist_info}/RECORD,,")
    record = ("\n".join(record_lines) + "\n").encode("utf-8")
    all_members.append((f"{dist_info}/RECORD", record))

    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, raw in all_members:
            info = zipfile.ZipInfo(arc, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o644 & 0xFFFF) << 16
            zf.writestr(info, raw)

    raw_wheel = wheel.read_bytes()
    report = {
        "wheel": str(wheel),
        "wheel_name": name,
        "version": version,
        "sha256": _sha256(raw_wheel),
        "bytes": len(raw_wheel),
        "members": len(all_members),
        "required": {
            "nine_packs": all(
                f"learnforge/packs/{p}/pack.yaml" in {a for a, _ in all_members}
                for p in ("os", "db", "cn", "co", "compiler", "ds", "linux", "dip", "german")),
            "ui": all(f"learnforge/ui/{f}" in {a for a, _ in all_members}
                      for f in ("app.html", "workbench.html", "workbench.css", "workbench.js")),
            "german_source": "learnforge/packs/german/sources/chunks.md" in {a for a, _ in all_members},
            "entry_points": f"{dist_info}/entry_points.txt" in {a for a, _ in all_members},
            "record": f"{dist_info}/RECORD" in {a for a, _ in all_members},
            "no_pycache": not any("__pycache__" in a or a.endswith(".pyc") for a, _ in all_members),
            "no_holdout": not any(re.search(r"(^|/)holdout(/|$)", a) for a, _ in all_members),
        },
        "member_names": sorted(a for a, _ in all_members),
    }
    report["ok"] = all(report["required"].values())
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "dist"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = build_wheel(a.out)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print(f"wheel: {r['wheel_name']} ({r['bytes']} bytes, sha256 {r['sha256']})")
        print("required: " + json.dumps(r["required"], ensure_ascii=False))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
