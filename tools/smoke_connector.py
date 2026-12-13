"""Exercise the compiled desktop with the actual Python 2.7 package."""
from pathlib import Path
import tempfile,shutil,subprocess
ROOT=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='Lite connector smoke ') as t:
    root=Path(t);exe=root/'WoTQuartermasterLite.exe'
    shutil.copy2(ROOT/'dist'/exe.name,exe)
    p=subprocess.run([str(exe),'--smoke-test','--root',str(root),'--connector-smoke',str(ROOT/'connector-dist'/'connector-fixture.json')],timeout=120)
    log=(root/'logs'/'quartermaster.log').read_text(encoding='utf-8')
    if p.returncode or 'CONNECTOR_SMOKE_READY' not in log:raise AssertionError(log)
    print('Compiled Connector install, UI, communication, corruption repair and isolated removal passed.')
