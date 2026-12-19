"""Native build on the target OS. Never rewrites existing outputs."""
from pathlib import Path
import os
import plistlib
import re
import subprocess
import sys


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
    if not src_pkg.is_dir():
        sys.exit(f'Missing source package directory: {src_pkg}')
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


def read_version(pkg_dir: Path) -> str:
    init_file = pkg_dir / '__init__.py'
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_file.read_text(encoding='utf-8'), re.M)
    if not match:
        sys.exit(f'Could not determine __version__ from {init_file}')
    return match.group(1)


def patch_macos_spec(spec_text: str, version: str) -> str:
    match = re.search(r'(app\s*=\s*BUNDLE\([\s\S]*?)(\n\))', spec_text)
    if not match:
        raise ValueError('BUNDLE(...) block not found in generated spec')
    body = match.group(1).rstrip()
    if not body.endswith(','):
        body += ','
    inject = (
        f"\n    version={version!r},"
        f"\n    info_plist={{'CFBundleShortVersionString': {version!r}, 'CFBundleVersion': {version!r}}},"
    )
    return spec_text[:match.start()] + body + inject + match.group(2) + spec_text[match.end():]


def main() -> None:
    base = Path(__file__).resolve().parent
    verify_learnforge_sync(base.parent / 'src' / 'learnforge', base / 'learnforge')
    if (base / 'release/LearnForge').exists() or (base / 'release/LearnForge.app').exists():
        sys.exit('Use a fresh build directory to preserve the previous release.')
    os.environ['PYINSTALLER_CONFIG_DIR'] = str(base / '.build/cache')
    version = read_version(base / 'learnforge')
    if sys.platform == 'darwin':
        spec_dir = base / '.build'
        spec_dir.mkdir(parents=True, exist_ok=True)
        makespec_options = [
            '--name', 'LearnForge',
            '--onedir',
            '--windowed',
            '--collect-data', 'learnforge',
            '--collect-data', 'webview',
            '--specpath', '.build',
            '--paths', str(base),
            '--icon', str(base / 'LearnForge.icns'),
            '--osx-bundle-identifier', 'studio.learnforge.desktop.v381',
        ]
        subprocess.run(
            [sys.executable, '-m', 'PyInstaller.utils.cliutils.makespec', *makespec_options, str(base / 'app.py')],
            check=True,
            cwd=base,
        )
        spec_path = spec_dir / 'LearnForge.spec'
        spec_path.write_text(patch_macos_spec(spec_path.read_text(encoding='utf-8'), version), encoding='utf-8')
        subprocess.run(
            [
                sys.executable, '-m', 'PyInstaller',
                '--clean', '--noconfirm', '--log-level', 'WARN',
                '--workpath', '.build/work', '--distpath', 'release',
                str(spec_path),
            ],
            check=True,
            cwd=base,
        )
        plist_path = base / 'release' / 'LearnForge.app' / 'Contents' / 'Info.plist'
        plist = plistlib.loads(plist_path.read_bytes())
        if plist.get('CFBundleShortVersionString') != version or plist.get('CFBundleVersion') != version:
            sys.exit(f'Unexpected Info.plist version: {plist.get("CFBundleShortVersionString")!r} / {plist.get("CFBundleVersion")!r}')
        return

    options = [
        '--name', 'LearnForge',
        '--onedir',
        '--windowed',
        '--clean',
        '--log-level', 'WARN',
        '--collect-data', 'learnforge',
        '--collect-data', 'webview',
        '--workpath', '.build/work',
        '--specpath', '.build',
        '--distpath', 'release',
        '--paths', str(base),
    ]
    if os.name == 'nt':
        options += ['--icon', str(base / 'LearnForge.ico')]
    else:
        options += ['--hidden-import', 'webview.platforms.gtk', '--hidden-import', 'gi.repository.WebKit2']
    subprocess.run([sys.executable, '-m', 'PyInstaller', *options, str(base / 'app.py')], check=True, cwd=base)


if __name__ == '__main__':
    main()
