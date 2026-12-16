"""Exercise the compiled EXE, local HTTP downloads, helper, restart and real rollback."""
from functools import partial
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
import hashlib
import ctypes
from ctypes import wintypes
import json
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile

ROOT=Path(__file__).resolve().parents[1]
DIST=ROOT/'dist'; EXE='WoTQuartermasterLite.exe'
RELEASE='https://github.com/itsr0b0tninja/WoTQuartermasterLite/releases/download/'
BASE=json.loads((DIST/'components.json').read_text(encoding='utf-8'))
OLD=BASE['modules'][0]

def hashfile(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def asset(p,tag):
    return {'size':p.stat().st_size,'sha256':hashfile(p),'url':RELEASE+tag+'/'+p.name}

def manifest_for(folder,app,module,failed=False):
    folder.mkdir()
    if app=='bad':
        (folder/EXE).write_bytes(b'MZ invalid executable for rollback fixture')
    elif app:
        shutil.copy2(ROOT/'fixture-exe'/EXE,folder/EXE)
    else:
        shutil.copy2(DIST/EXE,folder/EXE)
    entry=asset(folder/EXE,'v0.2.3' if app else 'v0.2.2')|{'version':'0.2.3' if app else '0.2.2','description':'Isolated update fixture'}
    if module:
        ver='0.1.1'; p=folder/('dummy-'+ver+'.qmodule')
        new=OLD|{'version':ver,'min_app_version':'0.2.3' if app and app!='bad' else '0.2.2'}
        meta={k:new[k] for k in ('id','name','version','min_app_version','module_api','dependencies')}
        meta['entry_point']='main.py:register'
        source=(ROOT/'module-src'/'dummy'/'main.py').read_text(encoding='utf-8')
        if failed: source='def register(context): raise RuntimeError("Deliberate registration failure")\n'
        with zipfile.ZipFile(p,'w') as z:
            z.writestr('module.json',json.dumps(meta)); z.writestr('main.py',source)
        new.update(asset(p,'v0.2.3'))
    else:
        new=OLD.copy(); shutil.copy2(DIST/'dummy-0.1.0.qmodule',folder/'dummy-0.1.0.qmodule')
    result={'schema':1,'app':entry,'modules':[new]}
    (folder/'components.json').write_text(json.dumps(result),encoding='utf-8')
    return result

class Server:
    def __init__(self,folder):
        self.server=ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(folder)))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.args=['--module-smoke-base',f'http://127.0.0.1:{self.server.server_address[1]}',
            '--fixture-manifest-sha',hashfile(folder/'components.json')]
    def close(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=5)

def run(exe,*args):
    subprocess.run([str(exe),*args],check=True,timeout=180)

def active_files(root):
    """Check actual Windows sharing locks, not just advisory lock-file names."""
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    open_file=kernel.CreateFileW
    open_file.argtypes=(wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE)
    open_file.restype=wintypes.HANDLE
    close=kernel.CloseHandle; close.argtypes=(wintypes.HANDLE,); close.restype=wintypes.BOOL
    invalid=ctypes.c_void_p(-1).value
    files=[root/EXE,root/'logs'/'quartermaster.log',*(root/'updates').glob('tx-*/runner.exe')]
    for p in files:
        if not p.exists(): continue
        h=open_file(str(p),0x80000000|0x40000000,0,None,3,0x80,None)
        if h==invalid:
            error=ctypes.get_last_error()
            if error in (5,32,33): return True
            raise OSError(error,'Unable to verify file release: '+str(p))
        close(h)
    return False

def wait_result(root):
    deadline=time.monotonic()+220; p=root/'updates'/'result.json'
    while time.monotonic()<deadline:
        if p.exists() and not (root/'updates'/'pending.json').exists() and not (root/'updates'/'.update.lock').exists() and not (root/'.instance.lock').exists():
            if not active_files(root):
                return json.loads(p.read_text(encoding='utf-8'))
        time.sleep(.25)
    log=root/'logs'/'quartermaster.log'
    raise AssertionError('Update timed out: '+(log.read_text(encoding='utf-8',errors='replace')[-9000:] if log.exists() else 'No log'))

def test_case(temp,name,app,module,mode,fail=False,interrupt=False):
    root=temp/name; root.mkdir(); exe=root/EXE; shutil.copy2(DIST/EXE,exe)
    base=Server(DIST)
    try:
        run(exe,'--smoke-test','--root',str(root),*base.args,'--expect-module','yes')
    finally: base.close()
    old_hash=hashfile(exe)
    sentinel=root/'accounts'/'sentinel.txt'; sentinel.write_text('keep',encoding='utf-8')
    prefs=root/'components'/'module_preferences'/'dummy.json'; prefs.write_text('{"operations":7}',encoding='utf-8')
    folder=temp/(name+'-fixture')
    target=manifest_for(folder,app,module,fail)
    server=Server(folder)
    try:
        run(exe,'--smoke-test','--root',str(root),*server.args,'--update-smoke',mode)
        if mode=='stage':
            assert hashfile(exe)==old_hash, 'Live EXE modified by staging'
            assert (root/'modules'/'dummy'/'0.1.0'/'main.py').exists()
            pointer=json.loads((root/'updates'/'pending.json').read_text())
            if interrupt:
                tx=root/'updates'/('tx-'+pointer['token'])
                (tx/'state.json').write_text('{"phase":"applying"}',encoding='utf-8')
                shutil.copy2(folder/EXE,exe)
            # Ordinary startup applies previously approved staging, even if network is absent.
            server.close(); server=None
            run(exe,'--smoke-test')
        result=wait_result(root)
        expected='failed' if fail or app=='bad' or interrupt else 'success'
        assert result['status']==expected,(name,result)
        registry=json.loads((root/'modules'/'registry.json').read_text())
        if expected=='success':
            assert hashfile(exe)==target['app']['sha256']
            assert registry['modules']['dummy']['version']==target['modules'][0]['version']
        else:
            assert hashfile(exe)==old_hash
            assert registry['modules']['dummy']['version']=='0.1.0'
            assert not (root/'modules'/'dummy'/'0.1.1').exists()
        assert sentinel.read_text(encoding='utf-8')=='keep'
        assert json.loads(prefs.read_text(encoding='utf-8'))['operations']==7
        assert not (root/'updates'/'pending.json').exists()
        print('Compiled updater test passed:',name,result['status'])
    finally:
        if server: server.close()

def main():
    with tempfile.TemporaryDirectory(prefix='Lite updater CI ') as t:
        temp=Path(t)
        test_case(temp,'app-now',True,False,'now')
        test_case(temp,'module-next-launch',False,True,'stage')
        test_case(temp,'combined',True,True,'now')
        test_case(temp,'module-registration-rollback',True,True,'now',fail=True)
        test_case(temp,'invalid-exe-rollback','bad',False,'now')
        test_case(temp,'interrupted-rollback',True,False,'stage',interrupt=True)

if __name__=='__main__': main()
