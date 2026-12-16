import sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.foundation import prepare,setup_logging
from core.accounts import Accounts,validate_resources
from core.maintenance import create_backup,inspect_backup,backup_path,stage_restore,apply_restore
class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=prepare(Path(self.tmp.name));self.log=setup_logging(self.root);self.addCleanup(self.close_log)
        self.a=Accounts(self.root,self.log);self.hb=time.time()
    def close_log(self):
        for h in tuple(self.log.handlers):self.log.removeHandler(h);h.close()
    def report(self,key='a',region='eu',name='Player',**kw):
        self.hb+=1
        return dict(state='Connected',account=key*24,region=region,username=name,heartbeat=self.hb,resources=dict(credits=100,gold=20,bonds=30,free_xp=40,premium=True,premium_expiry=1900000000))|kw
    def test_profiles_and_restore(self):
        self.assertTrue(self.a.apply(self.report()));self.assertEqual(self.a.profile['resources']['credits'],100)
        r=self.report(name='Renamed');r['resources']['credits']=0;self.a.apply(r)
        self.assertEqual(self.a.profile['resources']['credits'],0);self.assertEqual(len(self.a.summaries()),1)
        self.assertTrue(self.a.apply(self.report(key='b',name='Other')));self.assertEqual(len(self.a.summaries()),2)
        r=self.report(name='Renamed');r['resources']['credits']=None;self.a.apply(r)
        self.assertEqual(self.a.profile['resources']['credits'],0);self.assertNotIn('credits',self.a.fresh)
        self.a.apply({'state':'Game not running'});self.assertFalse(self.a.live)
        self.a.close();b=Accounts(self.root,self.log);self.assertEqual(b.profile['username'],'Renamed');self.assertFalse(b.live)
        create_backup(self.root);self.assertEqual(inspect_backup(backup_path(self.root))[0]['format'],'lite-profiles-v2')
        r=self.report(name='Renamed');r['resources']['credits']=500;b.apply(r);b.close()
        stage_restore(self.root);self.assertTrue(apply_restore(self.root))
        c=Accounts(self.root,self.log);self.assertEqual(c.profile['resources']['credits'],0);self.assertEqual(len(c.summaries()),2)
    def test_regions_missing_stale_corrupt(self):
        old=self.report();self.a.apply(old);self.a.apply(self.report(region='na'))
        self.assertEqual(len(self.a.summaries()),2);self.assertFalse(self.a.apply(old));self.assertTrue(self.a.profile['key'].startswith('na-'))
        p=self.a.path(self.a.profile['key']+'.json');p.write_text('bad json')
        b=Accounts(self.root,self.log);self.assertTrue(b.warning);self.assertFalse(b.apply(self.report()));self.assertEqual(p.read_text(),'bad json')
    def test_legacy_and_validation(self):
        self.a.apply(self.report(resources=None));self.assertTrue(self.a.live);self.assertIsNone(self.a.profile['resources']['credits'])
        with self.assertRaises(ValueError):validate_resources({'credits':True})
        r=self.report()['resources'];r['gold']=-1
        with self.assertRaises(ValueError):validate_resources(r)
        r=self.report()['resources'];r['premium']=False
        with self.assertRaises(ValueError):validate_resources(r)

    def test_offline_edits_switch_remove_reconnect(self):
        self.a.apply(self.report());self.a.apply(self.report(key='b',name='Other'))
        with self.assertRaises(ValueError):self.a.select('eu-'+'a'*24)
        with self.assertRaises(ValueError):self.a.edit('eu-'+'b'*24,{'credits':1})
        with self.assertRaises(ValueError):self.a.remove('eu-'+'b'*24)
        self.a.apply({'state':'Game not running'})
        key='eu-'+'a'*24;other='eu-'+'b'*24
        self.a.select(key)
        self.a.edit(key,{'credits':123,'premium':False})
        self.assertEqual(self.a.profile['resources']['credits'],100)
        self.assertEqual(self.a.view()[0]['resources']['credits'],123)
        self.assertIsNone(self.a.view()[0]['resources']['premium_expiry'])
        for invalid in ({'gold':-1},{'credits':True},{'free_xp':1.5},{'username':'wrong'},{'premium_expiry':999999999999999}):
            with self.assertRaises(ValueError):self.a.edit(key,invalid)
        self.a.select(other);self.assertEqual(self.a.view()[0]['resources']['credits'],100)
        self.a.edit(other,{'gold':9})
        self.a.select(key);self.a.close()
        b=Accounts(self.root,self.log)
        self.assertEqual(b.profile['key'],key);self.assertEqual(b.view()[0]['resources']['credits'],123)
        self.assertIn('credits',b.manual())
        create_backup(self.root)
        b.reset(key);self.assertEqual(b.view()[0]['resources']['credits'],100)
        stage_restore(self.root);self.assertTrue(apply_restore(self.root))
        b=Accounts(self.root,self.log);self.assertEqual(b.view()[0]['resources']['credits'],123)
        r=self.report();r['resources']['credits']=None;b.apply(r)
        self.assertEqual(b.view()[0]['resources']['credits'],123);self.assertIn('credits',b.manual())
        self.assertNotIn('premium',b.manual())
        b.apply(self.report());self.assertEqual(b.view()[0]['resources']['credits'],100);self.assertFalse(b.manual())
        b.apply({'state':'Game not running'});b.select(other)
        self.assertEqual(b.view()[0]['resources']['gold'],9)
        b.remove(other);self.assertEqual(b.profile['key'],key);self.assertEqual(len(b.summaries()),1)
        b.apply(self.report(key='b',name='Other'));self.assertEqual(b.profile['resources']['gold'],20);self.assertFalse(b.manual())
        b.apply({'state':'Game not running'});b.remove(key);b.remove(other)
        self.assertIsNone(b.profile);self.assertEqual(Accounts(self.root,self.log).summaries(),{})
