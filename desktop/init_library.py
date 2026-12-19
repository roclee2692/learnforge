import os, sys, contextlib, io, tempfile, shutil
from pathlib import Path
from types import SimpleNamespace
from learnforge import cli
from learnforge.store import LFError, file_lock

def prepare(root):
    if not root.is_absolute() or root.is_symlink():
        raise LFError('请选择独立的本机学习库目录')
    marker = root / 'learnforge.yaml'
    with file_lock(root.parent / '.learnforge31-init'):
        if marker.is_file():
            return
        if root.exists() and (not root.is_dir() or any(root.iterdir())):
            raise LFError('目录已有文件但缺少学习库标记，已停止初始化')
        # Publish a complete library only after initialization succeeds.
        scratch = Path(tempfile.mkdtemp(dir=root.parent, prefix='.lf-setup-'))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cli.cmd_init_data(SimpleNamespace(dir=str(scratch), packs='os,db,german,ds,cn,co,compiler,dip,linux',
                    no_register=True, no_packs=False))
            if marker.is_file():
                return
            if root.exists() and os.name == 'nt':
                root.rmdir()  # Only an empty directory may be replaced.
            scratch.rename(root)
        finally:
            if scratch.exists():
                shutil.rmtree(scratch)


