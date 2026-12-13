"""Source tests for the updater; destructive operations use disposable roots."""
import hashlib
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
from core.foundation import prepare, setup_logging, VERSION
from core.modules import Store, Transport, MANIFEST, RELEASE, save_json
from core.updater import (choose_updates, bundle_key, stage, read_plan, verify_prepared,
    apply, restore, pending, txpath, due, EXE)
from build_module import manifest

class LocalTransport(Transport):
    def __init__(self,dist):
        self.dist=dist; self.downloads=0
    def open(self,url):
        if url!=MANIFEST: self.downloads+=1
        return (self.dist/('components.json' if url==MANIFEST else url.rsplit('/',1)[1])).open('rb')

def make_asset(path,tag='v0.2.2'):
    raw=path.read_bytes()
    return {'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'url':RELEASE+tag+'/'+path.name}

class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name); self.dist=self.base/'dist'; self.dist.mkdir()
        (self.dist/EXE).write_bytes(b'MZ old test')
        self.manifest=manifest(self.dist); self.old=self.manifest['modules'][0]
        self.root=prepare(self.base/'app')
        shutil.copy2(self.dist/EXE,self.root/EXE)
        self.log=setup_logging(self.root); self.addCleanup(self.close_log)
        self.store=Store(self.root,self.log)
        self.cancel=threading.Event(); self.transport=LocalTransport(self.dist)
        self.store.install(self.old,self.transport,self.cancel,lambda *a:None)
        self.installed=self.store.installed()
        self.store.set_pref('dummy','operations',7)
        self.sentinel=self.root/'accounts'/'sentinel'; self.sentinel.write_text('keep')
        self.newdist=self.base/'new'; self.newdist.mkdir()
        (self.newdist/EXE).write_bytes(b'MZ new test')
        self.app=make_asset(self.newdist/EXE)|{'version':'0.2.2','description':'Test app'}
        self.new=self.module('0.1.1')
        self.newtransport=LocalTransport(self.newdist)
    def close_log(self):
        for h in tuple(self.log.handlers):
            self.log.removeHandler(h); h.close()
    def module(self,ver,min_app=VERSION,mid='dummy',deps=None):
        e=self.old|{'id':mid,'version':ver,'min_app_version':min_app,'dependencies':deps or []}
        p=self.newdist/(mid+'-'+ver+'.qmodule')
        meta={k:e[k] for k in ('id','name','version','min_app_version','module_api','dependencies')}
        meta['entry_point']='main.py:register'
        with zipfile.ZipFile(p,'w') as z:
            z.writestr('module.json',json.dumps(meta)); z.writestr('main.py','def register(context): pass\n')
        return e|make_asset(p)
    def plan(self,app=True,module=True):
        return choose_updates(self.app if app else self.manifest['app'],
            {'dummy':self.new if module else self.old},self.installed)
    def test_version_selection(self):
        p=self.plan()
        self.assertEqual(p['new_app'],'0.2.2')
        self.assertEqual(p['changes']['dummy']['version'],'0.1.1')
        self.assertFalse(self.plan(False,False)['changes'])
        self.assertIsNone(choose_updates(self.app|{'version':'0.1.0'},{'dummy':self.old},self.installed)['app'])
        self.assertNotEqual(bundle_key(p),bundle_key(self.plan(False,True)))
    def test_dependencies(self):
        dep=self.module('0.1.0',mid='helper')
        new=self.module('0.1.2',min_app='0.2.2',deps=[{'id':'helper','min_version':'0.1.0'}])
        p=choose_updates(self.app,{'dummy':new,'helper':dep},self.installed)
        self.assertEqual(set(p['changes']),{'dummy','helper'})
        with self.assertRaises(ValueError):
            choose_updates(self.app,{'dummy':new},self.installed)
        self.assertFalse(choose_updates(self.manifest['app'],{'dummy':new},self.installed)['changes'])
    def test_scheduling(self):
        self.assertFalse(due(100,100+86399))
        self.assertTrue(due(100,100+86400))
        self.assertTrue(due(100,100+172800))
    def test_stage_apply_restore(self):
        plan=self.plan()
        token=stage(self.root,plan,self.store,self.newtransport,self.cancel,lambda *a:None)
        self.assertEqual((self.root/EXE).read_bytes(),b'MZ old test')
        self.assertEqual(self.store.installed(),self.installed)
        p=read_plan(self.root,token); verify_prepared(self.root,p,self.store)
        apply(self.root,p,self.store)
        self.assertEqual((self.root/EXE).read_bytes(),b'MZ new test')
        self.assertEqual(self.store.installed()['dummy']['version'],'0.1.1')
        self.assertEqual(self.store.pref('dummy')['operations'],7)
        restore(self.root,p,self.store)
        self.assertEqual((self.root/EXE).read_bytes(),b'MZ old test')
        self.assertEqual(self.store.installed(),self.installed)
        self.assertFalse(self.store.location(self.new).exists())
        self.assertEqual(self.store.pref('dummy')['operations'],7)
        self.assertEqual(self.sentinel.read_text(),'keep')
    def test_stage_integrity_and_cancellation(self):
        plan=self.plan()
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            stage(self.root,plan,self.store,self.newtransport,self.cancel,lambda *a:None)
        self.assertIsNone(pending(self.root))
        self.cancel.clear()
        (self.newdist/EXE).write_bytes(b'MZ corrupt')
        with self.assertRaises(ValueError):
            stage(self.root,plan,self.store,self.newtransport,self.cancel,lambda *a:None)
        self.assertIsNone(pending(self.root))
        self.assertEqual((self.root/EXE).read_bytes(),b'MZ old test')
        self.assertEqual(self.store.installed(),self.installed)
    def test_staged_tampering_rejected(self):
        plan=self.plan()
        token=stage(self.root,plan,self.store,self.newtransport,self.cancel,lambda *a:None)
        p=read_plan(self.root,token)
        (txpath(self.root,token)/'payload'/EXE).write_bytes(b'MZ corrupt')
        with self.assertRaises(ValueError): verify_prepared(self.root,p,self.store)
        self.assertEqual((self.root/EXE).read_bytes(),b'MZ old test')

if __name__=='__main__': unittest.main()
