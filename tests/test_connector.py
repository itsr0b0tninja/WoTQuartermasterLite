import hashlib,json,sys,tempfile,unittest,zipfile,shutil,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core.foundation import prepare,setup_logging
from core.connector import Connector,MOD,INI,MEMBER,config_bytes,entry,game_patch
from core.modules import RELEASE
class Local:
    def __init__(self):self.raw={};self.downloads=0
    def download(self,e,p,cancel,progress):
        self.downloads+=1;p.write_bytes(self.raw[e['version']]);progress(e['size'],e['size'])
class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.root=prepare(self.base/'Lite');self.game=self.base/'Game';self.mods=self.game/'mods'/'2.4.2.1';self.mods.mkdir(parents=True)
        (self.game/'WorldOfTanks.exe').touch();(self.game/'version.xml').write_text('<root><version>2.4.2.1</version></root>')
        self.other={self.mods/n:b'untouched' for n in ('connector.ini','wot_companion_connector.wotmod','wot_master_connector.wotmod')}
        for p,b in self.other.items():p.write_bytes(b)
        self.log=setup_logging(self.root);self.addCleanup(self.close_log);self.t=Local();self.is_closed=True
        self.c=Connector(self.root,self.log,self.t,lambda:self.is_closed)
        self.c.select(self.game,'eu')
        self.real_version=json.loads((ROOT/'connector-lite/component.json').read_text())['version']
        self.e=self.make(self.real_version,real=True);self.c.set_available(self.e)
    def close_log(self):
        for h in tuple(self.log.handlers):self.log.removeHandler(h);h.close()
    def make(self,v,real=False):
        if real:raw=(ROOT/'connector-dist'/('wot_quartermaster_lite_connector-'+v+'.wotmod')).read_bytes()
        else:
            import io
            f=io.BytesIO()
            with zipfile.ZipFile(f,'w') as z:z.writestr(MEMBER,b'\x03\xf3\r\n'+v.encode()+b'quartermaster_lite.ini')
            raw=f.getvalue()
        self.t.raw[v]=raw
        return {'version':v,'min_app_version':'0.2.1','protocol':1,'game_versions':['2.4.2.1'],'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'url':RELEASE+'v0.2.1/wot_quartermaster_lite_connector-'+v+'.wotmod'}
    def snapshot(self,rev=1,sid='b'*32,**kw):
        now=time.time()
        s=dict(schema=1,connector_version=self.c.state()['current']['version'],installation=self.c.owner,region='eu',game_version='2.4.2.1',session=sid,revision=rev,heartbeat_at=now,status='garage',account='a'*24,selected_tank={'tank_id':5953,'name':'AMX 38'},error=None)|kw
        if tuple(map(int,s['connector_version'].split('.')))>=(0,1,2):s['username']='Test_Player' if s['status']=='garage' else None
        if tuple(map(int,s['connector_version'].split('.')))>=(0,1,3):s['resources']=dict(credits=1450000,gold=250,bonds=3200,free_xp=12450,premium=True,premium_expiry=1900000000) if s['status']=='garage' else None
        if tuple(map(int,s['connector_version'].split('.')))>=(0,1,4):s['garage']=None
        s.update(kw)
        (self.c.folder/'connector.json').write_text(json.dumps(s))
        return now
    def others(self):
        for p,b in self.other.items():self.assertEqual(p.read_bytes(),b)
    def test_lifecycle(self):
        self.is_closed=False
        with self.assertRaises(ValueError):self.c.install()
        self.assertFalse((self.mods/MOD).exists())
        self.is_closed=True;self.c.install();self.c.verify();self.assertEqual(self.t.downloads,1)
        self.assertEqual((self.mods/INI).read_bytes(),config_bytes(self.c.folder,'eu',self.c.owner));self.others()
        first=self.c.poll(self.snapshot());self.assertEqual(first['tank']['name'],'AMX 38')
        if tuple(map(int,self.real_version.split('.')))>=(0,1,2):self.assertEqual(first['username'],'Test_Player');self.assertEqual(first['account'],'a'*24)
        self.assertEqual(self.c.poll(self.snapshot(2,selected_tank={'tank_id':99,'name':'Other'}))['tank']['tank_id'],99)
        self.assertEqual(self.c.poll(self.snapshot(3,status='outside_garage',account=None,selected_tank=None))['state'],'Outside garage')
        self.assertEqual(self.c.poll(self.snapshot(1,sid='c'*32))['state'],'Connected')
        self.assertEqual(self.c.poll(self.snapshot(2,sid='b'*32))['state'],'Invalid or unavailable Connector data')
        self.assertEqual(self.c.poll(self.snapshot(2,sid='c'*32,installation='f'*32))['state'],'Waiting for current Connector session')
        self.assertEqual(self.c.poll(self.snapshot(3,sid='c'*32)+30)['account'],None)
        self.assertEqual(list((self.root/'accounts').iterdir()),[])
        (self.mods/MOD).write_bytes(b'garbage');self.assertIn('damaged',self.c.poll()['state'])
        self.c.repair();self.c.verify();self.assertEqual(self.t.downloads,1)
        self.c.uninstall();self.assertFalse((self.mods/MOD).exists());self.assertFalse((self.mods/INI).exists());self.others()
    def test_updates_rollback_patch_and_foreign(self):
        self.c.install();a,b,c=map(int,self.real_version.split('.'));new=self.make('%d.%d.%d'%(a,b,c+1));self.c.set_available(new);self.c.install()
        self.assertEqual(self.c.state()['previous'],self.e)
        self.c.rollback();self.assertEqual(self.c.state()['current'],self.e);self.assertEqual(self.c.state()['previous'],new)
        (self.mods/INI).write_bytes(config_bytes(self.c.folder,'eu','f'*32))
        with self.assertRaises(ValueError):self.c.uninstall()
        with self.assertRaises(ValueError):self.c.install(self.e)
        self.assertEqual((self.mods/INI).read_bytes(),config_bytes(self.c.folder,'eu','f'*32))
        (self.mods/INI).write_bytes(config_bytes(self.c.folder,'eu',self.c.owner))
        (self.game/'version.xml').write_text('<root><version>2.4.2.2</version></root>')
        self.assertIn('Game updated',self.c.poll()['state'])
        with self.assertRaises(ValueError):self.c.install()
        self.others()
    def test_username_and_legacy_compatibility(self):
        self.c.install()
        if tuple(map(int,self.real_version.split('.')))>=(0,1,2):
            self.assertEqual(self.c.poll(self.snapshot())['username'],'Test_Player')
            renamed=self.c.poll(self.snapshot(2,username='Renamed_Player'))
            self.assertEqual(renamed['username'],'Renamed_Player');self.assertEqual(renamed['account'],'a'*24)
            self.assertEqual(self.c.poll(self.snapshot(3,username=None))['state'],'Connected')
            self.assertIsNone(self.c.poll(self.snapshot(4,username='bad\nname'))['account'])
            self.assertIsNone(self.c.poll(self.snapshot(5,status='outside_garage',account=None,selected_tank=None,username='Stale'))['username'])
        self.c.uninstall()
        old=self.make('0.1.1');self.c.set_available(old);self.c.install()
        r=self.c.poll(self.snapshot());self.assertEqual(r['state'],'Connected');self.assertEqual(r['account'],'a'*24);self.assertIsNone(r['username'])
        self.c.uninstall()
        old=self.make('0.1.2');self.c.set_available(old);self.c.install()
        r=self.c.poll(self.snapshot());self.assertEqual(r['state'],'Connected');self.assertEqual(r['username'],'Test_Player');self.assertIsNone(r['resources'])
        self.c.uninstall();self.others()
    def test_garage_snapshot_validation_and_older_connector(self):
        from test_garage import snapshot,vehicle
        self.c.install()
        r=self.c.poll(self.snapshot(garage=snapshot()))
        self.assertEqual(r['state'],'Connected');self.assertEqual(r['garage']['rows'][0]['tank_id'],5953)
        r=self.c.poll(self.snapshot(2,garage=snapshot([vehicle(),vehicle()])))
        self.assertEqual(r['state'],'Connected');self.assertIsNone(r['garage'])
        self.assertEqual(self.c.poll(self.snapshot(3,garage=None))['state'],'Connected')
        self.c.uninstall()
        old=self.make('0.1.3');self.c.set_available(old);self.c.install()
        r=self.c.poll(self.snapshot());self.assertEqual(r['state'],'Connected');self.assertIsNone(r['garage'])
    def test_duplicate_lite_mod_guard(self):
        other=self.mods/'another-lite.wotmod'
        with zipfile.ZipFile(other,'w') as z:z.writestr(MEMBER,b'old')
        with self.assertRaisesRegex(ValueError,'Another copy'):self.c.install()
        self.assertFalse((self.mods/MOD).exists());self.others()
    def test_destination_repair_and_invalid_input(self):
        self.c.install()
        (self.mods/INI).write_bytes(config_bytes(self.base/'moved','eu',self.c.owner))
        self.is_closed=False;self.assertIn('close game',self.c.poll()['state'])
        self.is_closed=True;self.c.poll();self.assertEqual((self.mods/INI).read_bytes(),config_bytes(self.c.folder,'eu',self.c.owner))
        for bad in ({'protocol':2},{'url':'https://example.com/fake'},{'version':'../bad'},{'game_versions':['bad']}):
            with self.assertRaises(ValueError):entry(self.e|bad)
        self.c.poll(self.snapshot());(self.c.folder/'connector.json').write_text('bad json')
        self.assertIsNone(self.c.poll()['account'])
