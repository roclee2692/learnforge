"""Pack the two pre-fetched CPython 3.13.16 x64 runtimes and local desktop sources."""
from pathlib import Path
import hashlib
import os
import shutil
import sys
import tarfile
import zipfile

VALID_TARGETS = ('Windows', 'Linux')
WIN_VENV_PATTERNS = (
    'webview',
    'proxy_tools',
    'bottle.py',
    'typing_extensions.py',
    'pywebview-*.dist-info',
    'bottle-*.dist-info',
    'typing_extensions-*.dist-info',
    'proxy_tools-*.dist-info',
)
WIN_REQUIRED_ZIP_ENTRIES = (
    'LearnForge.cmd',
    'runtime/pythonw.exe',
    'runtime/Lib/site-packages/clr.py',
    'runtime/Lib/site-packages/webview/lib/Microsoft.Web.WebView2.Core.dll',
    'runtime/Lib/site-packages/bottle.py',
    'runtime/Lib/site-packages/proxy_tools/__init__.py',
    'runtime/Lib/site-packages/typing_extensions.py',
)
LEARNFORGE_CMD = (
    b'@echo off\r\n'
    b'setlocal\r\n'
    b'cd /d "%~dp0"\r\n'
    b'set PYTHONPATH=\r\n'
    b'set PYTHONHOME=\r\n'
    b'set PYTHONUTF8=1\r\n'
    b'set PYTHONNOUSERSITE=1\r\n'
    b'start "" "%~dp0runtime\\pythonw.exe" -E -s -B "%~dp0app.py" %*\r\n'
)
CHECK_CMD = (
    b'@echo off\r\n'
    b'cd /d "%~dp0"\r\n'
    b'set PYTHONUTF8=1\r\n'
    b'runtime\\python.exe -E -s -B app.py --check\r\n'
    b'pause\r\n'
)
LEARNFORGE_SH = (
    '#!/bin/sh\n'
    'set -eu\n'
    'cd "$(dirname "$0")"\n'
    'exec ./runtime/bin/python3.13 -E -s -B linux_window.py "$@"\n'
)


def _pkg_files(root: Path) -> dict[Path, Path]:
    files = {}
    for p in root.rglob('*'):
        rel = p.relative_to(root)
        if '__pycache__' in rel.parts or p.name == '.DS_Store' or p.suffix == '.pyc':
            continue
        if rel == Path('sandbox.py'):
            continue
        if p.is_file():
            files[rel] = p
    return files


def verify_learnforge_sync(src_pkg: Path, desktop_pkg: Path) -> None:
    if not desktop_pkg.is_dir():
        sys.exit(f'Missing desktop package directory: {desktop_pkg}')
    src_files = _pkg_files(src_pkg)
    desk_files = _pkg_files(desktop_pkg)
    only_src = sorted(str(p) for p in (src_files.keys() - desk_files.keys()))
    only_desk = sorted(str(p) for p in (desk_files.keys() - src_files.keys()))
    changed = sorted(
        str(rel) for rel in (src_files.keys() & desk_files.keys())
        if src_files[rel].read_bytes() != desk_files[rel].read_bytes()
    )
    if only_src or only_desk or changed:
        lines = ['src/learnforge and desktop/learnforge have drifted:']
        if only_src:
            lines.append('  only in src/learnforge: ' + ', '.join(only_src))
        if only_desk:
            lines.append('  only in desktop/learnforge: ' + ', '.join(only_desk))
        if changed:
            lines.append('  content differs: ' + ', '.join(changed))
        sys.exit('\n'.join(lines))


def find_venv_site_packages(base: Path) -> Path:
    venv = base / '.venv'
    candidates = []
    win_site = venv / 'Lib' / 'site-packages'
    if win_site.is_dir():
        candidates.append(win_site)
    lib_dir = venv / 'lib'
    if lib_dir.is_dir():
        for p in sorted(lib_dir.glob('python*/site-packages'), reverse=True):
            if p.is_dir():
                candidates.append(p)
    if not candidates:
        sys.exit(f'Missing .venv site-packages directory under {venv}')
    return candidates[0]


def normalize_tarinfo(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = 0
    info.gid = 0
    info.uname = ''
    info.gname = ''
    return info


def main(argv=None) -> None:
    targets = list(sys.argv[1:] if argv is None else argv) or list(VALID_TARGETS)
    for target in targets:
        if target not in VALID_TARGETS:
            sys.exit(f'Unsupported target {target!r}; expected one of {", ".join(VALID_TARGETS)}.')

    base = Path(__file__).resolve().parent
    src_pkg = base.parent / 'src' / 'learnforge'
    if src_pkg.is_dir():
        verify_learnforge_sync(src_pkg, base / 'learnforge')

    os.chdir(base)
    out = base.parent / 'dist'
    out.mkdir(parents=True, exist_ok=True)
    skip = shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store')

    for target in targets:
        win = target == 'Windows'
        suffix = 'windows-x86_64-none' if win else 'linux-x86_64-gnu'
        src = base / '.build/runtime' / ('cpython-3.13.16-' + suffix)
        root = base / '.build' / target / 'LearnForge'
        root.mkdir(parents=True, exist_ok=False)
        runtime = root / 'runtime'
        shutil.copytree(src, runtime, symlinks=True, ignore=skip)
        for f in ('app.py', 'init_library.py', 'LearnForge.svg', 'README.md'):
            shutil.copy2(f, root / f)
        for doc in ('API.md', 'API-PROMPT.txt', 'river.json', 'official.json'):
            shutil.copy2(base.parent / 'docs' / doc, root / doc)
        shutil.copytree('learnforge', root / 'learnforge', ignore=skip)
        if win:
            site = runtime / 'Lib/site-packages'
            shutil.copytree('.build/winlib', site, dirs_exist_ok=True, ignore=skip)
            venv_site = find_venv_site_packages(base)
            for name in WIN_VENV_PATTERNS:
                matches = sorted(venv_site.glob(name))
                if not matches:
                    sys.exit(f'Missing required desktop package {name!r} in {venv_site}')
                for p in matches:
                    if p.is_dir():
                        shutil.copytree(p, site / p.name, ignore=skip)
                    else:
                        shutil.copy2(p, site / p.name)
            shutil.copy2('LearnForge.ico', root / 'LearnForge.ico')
            (root / 'LearnForge.cmd').write_bytes(LEARNFORGE_CMD)
            (root / 'Check.cmd').write_bytes(CHECK_CMD)
            dest = out / 'LearnForge-Windows-x64.zip'
            with zipfile.ZipFile(dest, 'x', zipfile.ZIP_DEFLATED, compresslevel=5) as z:
                for p in sorted(root.rglob('*')):
                    if p.is_file() and not p.is_symlink():
                        z.write(p, p.relative_to(root.parent))
            with zipfile.ZipFile(dest) as z:
                assert z.testzip() is None
                names = set(z.namelist())
                for f in WIN_REQUIRED_ZIP_ENTRIES:
                    assert 'LearnForge/' + f in names, f
        else:
            shutil.copy2('linux_window.py', root / 'linux_window.py')
            entry = root / 'LearnForge.sh'
            entry.write_text(LEARNFORGE_SH, encoding='utf-8', newline='\n')
            entry.chmod(0o755)
            dest = out / 'LearnForge-Linux-x64.tar.gz'
            with tarfile.open(dest, 'x:gz', compresslevel=5) as tar:
                tar.add(root, arcname=root.name, filter=normalize_tarinfo)
            with tarfile.open(dest) as tar:
                assert tar.getmember('LearnForge/LearnForge.sh').mode & 0o111
                assert tar.getmember('LearnForge/runtime/bin/python3.13').mode & 0o111
                for member in tar.getmembers():
                    assert member.uid == 0 and member.gid == 0 and member.uname == '' and member.gname == '', member.name
        print(dest.name, hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
