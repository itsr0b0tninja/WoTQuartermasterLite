"""Windows compiled-module tests over a real loopback HTTP fixture."""
from functools import partial
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import tempfile
import threading

def main():
    dist=Path('dist').resolve()
    sha=hashlib.sha256((dist/'components.json').read_bytes()).hexdigest()
    class Handler(SimpleHTTPRequestHandler):
        downloads=0
        def do_GET(self):
            if self.path.endswith('.qmodule'): Handler.downloads+=1
            super().do_GET()
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,directory=str(dist)))
    port=server.server_address[1]
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix='Lite modules ') as temp:
            root=Path(temp)/'app'; root.mkdir(); exe=root/'WoTQuartermasterLite.exe'
            shutil.copy2(dist/exe.name,exe)
            def run(folder,expected):
                subprocess.run([str(exe),'--smoke-test','--root',str(folder),'--module-smoke-base',f'http://127.0.0.1:{port}','--fixture-manifest-sha',sha,'--expect-module',expected],check=True,timeout=120)
            run(root,'yes')
            assert Handler.downloads==1
            installed=root/'modules'/'dummy'/'0.1.0'/'main.py'
            assert installed.is_file()
            assert (root/'modules'/'registry.json').is_file()
            sentinel=root/'accounts'/'sentinel.txt'; sentinel.write_text('keep')
            run(root,'yes')
            assert Handler.downloads==1
            installed.write_text('damaged')
            run(root,'yes'); assert Handler.downloads==2
            installed.unlink()
            run(root,'yes'); assert Handler.downloads==3
            (root/'modules'/'registry.json').write_text('corrupted')
            run(root,'yes'); assert Handler.downloads==3
            assert sentinel.read_text()=='keep'
            assert not list((root/'cache').glob('module-*'))
            server.shutdown(); server.server_close(); thread.join(timeout=5)
            run(root,'yes'); assert Handler.downloads==3
            offline=Path(temp)/'offline'; offline.mkdir()
            run(offline,'no')
            assert not (offline/'modules'/'dummy').exists()
            log=(root/'logs'/'quartermaster.log').read_text(encoding='utf-8')
            assert 'MODULE_SMOKE_READY' in log and 'SHUTDOWN' in log and 'MODULE_LOCAL_REJECTED' in log
            print('Compiled module smoke tests passed: download, activation, calculation, local restart, repair, registry rebuild, offline.')
    finally:
        if thread.is_alive(): server.shutdown()
        server.server_close()
        thread.join(timeout=5)

if __name__=='__main__': main()
