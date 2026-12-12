import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src')); sys.path.insert(0,str(ROOT/'tools'))
from core.foundation import prepare,setup_logging
from core.modules import *
from build_module import manifest

class FixtureTransport(Transport):
    def __init__(self,dist,fail=False):
        self.dist=dist; self.fail=fail; self.downloads=0
    def open(self,url):
        if self.fail:
            raise OSError('Offline')
        if url!=MANIFEST:
            self.downloads+=1
        return (self.dist/('components.json' if url==MANIFEST else url.rsplit('/',1)[1])).open('rb')

class ModulesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name); self.dist=self.base/'dist'; self.dist.mkdir()
        (self.dist/'WoTQuartermasterLite.exe').write_bytes(b'fixture')
        self.data=manifest(self.dist); self.entry=self.data['modules'][0]
        self.root=prepare(self.base/'app')
        self.log=setup_logging(self.root)
        self.addCleanup(self.close_log)
        self.store=Store(self.root,self.log); self.t=FixtureTransport(self.dist)
        self.cancel=threading.Event()
    def close_log(self):
        for h in tuple(self.log.handlers):
            self.log.removeHandler(h); h.close()
    def install(self):
        self.store.install(self.entry,self.t,self.cancel,lambda *a:None)
    def test_manifest(self):
        self.assertIn('dummy',parse_manifest(json.dumps(self.data).encode()))
        for change in ('bad_hash','bad_size','bad_url','bad_version','duplicate','cycle','unknown'):
            data=json.loads(json.dumps(self.data)); e=data['modules'][0]
            if change=='bad_hash': e['sha256']='x'
            elif change=='bad_size': e['size']=0
            elif change=='bad_url': e['url']='https://example.org/file'
            elif change=='bad_version': e['version']='0.1'
            elif change=='duplicate': data['modules'].append(e.copy())
            elif change=='cycle': e['dependencies']=[{'id':'dummy','min_version':'0.1.0'}]
            elif change=='unknown': e['dependencies']=[{'id':'other','min_version':'0.1.0'}]
            with self.subTest(change=change),self.assertRaises(ValueError):
                parse_manifest(json.dumps(data).encode())
        with self.assertRaises(ValueError): parse_json(b'{"x":1,"x":2}')
    def test_dependency_order(self):
        a=self.entry.copy(); b=a|{'id':'other','dependencies':[{'id':'dummy','min_version':'0.1.0'}]}
        self.assertEqual(order({'other':b,'dummy':a}),['dummy','other'])
        a['dependencies']=[{'id':'other','min_version':'0.1.0'}]
        with self.assertRaises(ValueError): order({'other':b,'dummy':a})
    def test_compatibility(self):
        self.assertTrue(compatible(self.entry))
        future='.'.join(map(str,(*version(VERSION)[:2],version(VERSION)[2]+1)))
        for change in ({'module_api':API+1},{'min_app_version':future}):
            self.assertFalse(compatible(self.entry|change))
            with self.assertRaises(ValueError): self.store.install(self.entry|change,self.t,self.cancel,lambda *a:None)
    def test_install_verify_rebuild_repair(self):
        self.install()
        self.assertIn('dummy',self.store.installed())
        self.store.set_pref('dummy','operations',3)
        self.store.registry.write_bytes(b'invalid')
        self.assertIn('dummy',self.store.installed())
        (self.store.location(self.entry)/'main.py').write_text('corrupt')
        self.assertNotIn('dummy',self.store.installed())
        self.install()
        self.assertIn('dummy',self.store.installed())
        self.assertEqual(self.store.pref('dummy')['operations'],3)
        self.assertEqual(list(self.store.cache.iterdir()),[])
    def test_checksum_size_cancel(self):
        for change in ({'sha256':'0'*64},{'size':self.entry['size']+1}):
            with self.assertRaises(ValueError): self.store.install(self.entry|change,self.t,self.cancel,lambda *a:None)
        self.cancel.set()
        with self.assertRaises(InterruptedError): self.install()
        self.assertEqual(list(self.store.cache.iterdir()),[])
        self.assertFalse(self.store.location(self.entry).exists())
    def test_unsafe_package(self):
        for name in ('../escape','/absolute','a/../escape','CON.txt','a\\b','a/colon:bad'):
            raw=io.BytesIO()
            with zipfile.ZipFile(raw,'w') as z: z.writestr(name,'bad')
            path=self.base/'bad.zip'; path.write_bytes(raw.getvalue())
            e=self.entry|{'size':len(raw.getvalue()),'sha256':hashlib.sha256(raw.getvalue()).hexdigest()}
            dest=self.base/'unpack'; dest.mkdir()
            with self.subTest(name=name),self.assertRaises(ValueError):
                unpack(path,dest,e,self.cancel)
            shutil.rmtree(dest)
    def test_manager_offline_and_no_redownload(self):
        def run(transport):
            m=Manager(self.store,transport); m.start(); m.thread.join(10)
            self.assertFalse(m.thread.is_alive())
            events=[]
            while not m.events.empty(): events.append(m.events.get_nowait())
            return events
        events=run(FixtureTransport(self.dist,True))
        self.assertEqual(events[0],('ready',{}))
        run(self.t)
        self.assertEqual(self.t.downloads,1)
        self.assertIn('dummy',self.store.installed())
        run(self.t); self.assertEqual(self.t.downloads,1)
        self.assertIn('dummy',run(FixtureTransport(self.dist,True))[0][1])
    def test_runtime_registration_failure_and_once(self):
        self.install()
        class W:
            def __init__(self): self.buttons={'Module Test':True}; self.status=''
            def add_module_page(self,n,f): self.buttons[n]=f
            def remove_module_page(self,n): self.buttons.pop(n,None)
            def module_status(self,message): self.status=message
        # PySide6 is installed on Windows CI. Test collision then good registration.
        w=W(); runtime=Runtime(self.store,w); runtime.activate({'dummy':self.entry})
        self.assertIn('dummy',runtime.failed); self.assertFalse(runtime.functions)
        w=W(); w.buttons={}; runtime=Runtime(self.store,w)
        runtime.activate({'dummy':self.entry})
        self.assertIn('dummy',runtime.loaded); self.assertEqual(runtime.call('dummy','double',21),42)
        original=w.buttons['Module Test']; runtime.activate({'dummy':self.entry})
        self.assertIs(w.buttons['Module Test'],original)
        runtime.close()

if __name__=='__main__': unittest.main()
