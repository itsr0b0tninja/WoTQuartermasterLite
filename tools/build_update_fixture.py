"""Compile a higher-version EXE only for isolated Windows CI; never publish it."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory(prefix='Lite fixture source ') as temp:
        root=Path(temp); shutil.copytree(ROOT/'src',root/'src')
        foundation=root/'src'/'core'/'foundation.py'
        text=foundation.read_text(encoding='utf-8')
        assert "VERSION = '0.2.4'" in text
        foundation.write_text(text.replace("VERSION = '0.2.4'","VERSION = '0.2.5'"),encoding='utf-8')
        info=(ROOT/'version_info.txt').read_text(encoding='utf-8')
        (root/'version_info.txt').write_text(info.replace('(0,2,4,0)','(0,2,5,0)').replace('0.2.4','0.2.5'),encoding='utf-8')
        subprocess.run([sys.executable,'-m','PyInstaller','--clean','--noconfirm','--onefile','--windowed',
            '--name','WoTQuartermasterLite','--icon',str(ROOT/'assets'/'quartermaster_lite.ico'),
            '--version-file',str(root/'version_info.txt'),'--add-data',str(ROOT/'assets')+';assets',
            '--distpath',str(ROOT/'fixture-exe'),'--workpath',str(root/'work'),'--specpath',str(root),
            str(root/'src'/'main.py')],check=True)

if __name__=='__main__': main()
