import sys,tempfile,unittest,json,hashlib,sqlite3,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.foundation import prepare
from core.database import Database,manifest_entry,verify,RELEASE

FIXTURE=Path(__file__).resolve().parents[1]/'db-fixture'
class Local:
    def __init__(self,m,p):self.m=m;self.p=p;self.fail=False;self.downloads=0
    def manifest(self):
        if self.fail:raise OSError('offline')
        return self.m
    def download(self,m,p,progress):
        self.downloads+=1
        if self.fail:raise OSError('offline')
        shutil.copyfile(self.p,p);progress(m['bytes'],m['bytes'])

class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=prepare(Path(self.temp.name)/'app')
        self.m=json.loads((FIXTURE/'database.json').read_text());self.file=FIXTURE/self.m['name']
        self.t=Local(self.m,self.file);self.db=Database(self.root,self.t)
    def future(self,r):
        p=Path(self.temp.name)/('future-'+str(r));shutil.copyfile(self.file,p)
        with sqlite3.connect(p) as c:
            identity=json.loads(c.execute("SELECT value FROM manifest WHERE key='collector_identity'").fetchone()[0])
            identity['revision']=r
            c.execute("UPDATE manifest SET value=? WHERE key='collector_identity'",(json.dumps(identity),))
        h=hashlib.sha256(p.read_bytes()).hexdigest();m=self.m|{'revision':r,'bytes':p.stat().st_size,'sha256':h,'name':'WoTQuartermasterDB-2.4.2.1-r'+str(r)+'.qmpack','tag':'wot-2.4.2.1-r'+str(r)+'-'+h[:12]}
        m['url']=RELEASE+m['tag']+'/'+m['name'];return m,p
    def test_real_package_and_offline(self):
        self.db.check();self.assertEqual(self.t.downloads,1)
        self.db.check();self.assertEqual(self.t.downloads,1)
        with self.db.read() as p:
            doc=json.loads(p.native_records('vehicles','5953')[0][5])
            self.assertEqual(doc['base_buy']['credits'],41000);self.assertNotIn('base_sell',doc)
            self.assertTrue(p.reference('progression.design.a'))
            self.assertEqual(len(p.sections),73)
        offline=Database(self.root,self.t);self.t.fail=True
        with self.assertRaises(OSError):offline.check()
        self.assertEqual(offline.active,self.m)
        with offline.read() as p:self.assertEqual(len(p.sections),73)
    def test_updates_and_recovery(self):
        self.db.check();m3,p3=self.future(3);self.t.m=m3;self.t.p=p3
        self.db.check();self.assertEqual(self.db.active,self.m)
        self.db.install(m3);self.assertEqual(self.db.state()['previous'],self.m)
        m4,p4=self.future(4);self.t.m=m4;self.t.p=self.file
        with self.assertRaises(ValueError):self.db.install(m4)
        self.assertEqual(self.db.active,m3)
        self.assertFalse(list(self.db.folder.glob('*.partial')))
        self.t.p=p4;self.db.install(m4)
        self.assertEqual(self.db.state()['previous'],m3)
        self.assertFalse(self.db.path(self.m).exists())
        self.db.rollback();self.assertEqual(self.db.active,m3)
        self.assertEqual(self.db.state()['previous'],m4)
        self.db.path(m3).write_bytes(b'corrupt')
        self.assertEqual(self.db.load(),m4)
        self.t.p=p3;self.db.repair()
        self.assertEqual(self.db.active,m3)
        self.assertEqual(self.db.state()['previous'],m4)
    def test_manifest_rejection(self):
        for field,value in [('schema',2),('bytes',True),('sha256','bad'),('url','https://example.com/fake'),('name','../fake')]:
            with self.assertRaises(ValueError):manifest_entry(self.m|{field:value})
        self.db.check();self.db.path(self.m).unlink();self.assertIsNone(self.db.load())
        self.db.repair();self.assertEqual(self.db.active,self.m)
    def test_damaged_registry_repair(self):
        self.db.check();self.db.pointer.write_text('invalid registry')
        self.assertIsNone(self.db.load())
        self.db.repair()
        self.assertEqual(self.db.active,self.m)
        self.assertEqual((self.db.folder/'installed.invalid.json').read_text(),'invalid registry')
        self.assertEqual(self.t.downloads,1)
    def test_all_actual_sections(self):
        self.assertEqual(verify(self.file,self.m,deep=True),{'sections':73,'rules':233})

    def test_verified_local_names_and_reconciliation(self):
        from core.corrections import base_name,FILE
        from core.maintenance import create_backup,inspect_backup,backup_path,stage_restore,apply_restore
        self.db.check()
        with self.db.read() as p:original=base_name(p,5953)
        self.assertTrue(original)
        changed=original+' [local CI observation]'
        report=dict(state='Connected',patch=self.m['game_version'],tank={'tank_id':5953,'name':changed})
        self.db.observe_reference(report)
        self.assertEqual(self.db.vehicle_display_name(5953),changed)
        self.assertEqual(self.db.path(self.m).read_bytes(),self.file.read_bytes())
        path=self.db.folder/FILE;stamp=path.stat().st_mtime_ns
        self.db.observe_reference(report);self.assertEqual(stamp,path.stat().st_mtime_ns)
        self.assertEqual(self.db.vehicle_display_name(5953,'2.4.2.0'),original)
        create_backup(self.root);self.assertIn('database/'+FILE,inspect_backup(backup_path(self.root))[1])
        offline=Database(self.root,self.t);offline.load();self.assertEqual(offline.vehicle_display_name(5953),changed)
        m3,p3=self.future(3);self.t.m=m3;self.t.p=p3
        offline.install(m3);self.assertEqual(offline.vehicle_display_name(5953),changed)
        offline.observe_reference(report|{'tank':{'tank_id':5953,'name':original}})
        self.assertEqual(offline.vehicle_display_name(5953),original)
        stage_restore(self.root);self.assertTrue(apply_restore(self.root))
        recovered=Database(self.root,self.t);recovered.load();self.assertEqual(recovered.vehicle_display_name(5953),changed)
        recovered.observe_reference({'state':'Game updated','patch':'2.4.3.0'})
        self.assertEqual(recovered.vehicle_display_name(5953),original)
        recovered.observe_reference(report|{'tank':{'tank_id':99999999,'name':'Unknown'}})
        self.assertEqual(recovered.vehicle_display_name(5953),original)
