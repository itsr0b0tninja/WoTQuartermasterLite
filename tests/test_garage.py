import copy,json,sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.foundation import prepare,setup_logging,Settings
from core.accounts import Accounts,FIELDS as RESOURCE_FIELDS
from core.garage import (FIELDS,DEFAULT_FILTERS,validate_snapshot,select_rows,vehicle_type,
                         validate_saved,filename,Catalogue)
from core.maintenance import create_backup,inspect_backup,backup_path,stage_restore,apply_restore

def vehicle(inv=1,cd=5953,**kw):
    return dict.fromkeys(FIELDS)|dict(inventory_id=inv,tank_id=cd,name='AMX 38',tier=3,nation_id=4,
        vehicle_class='lightTank',elite=False,premium=False,collector=False,rental=False,xp=100,
        modules={k:None for k in ('gun','turret','engine','chassis','radio','fuelTank')},
        equipment=[],ammunition=[{'id':99,'name':'Shell','count':12}],consumables=[])|kw
def snapshot(rows=None,**kw):
    rows=[vehicle()] if rows is None else rows
    return dict(patch='2.4.2.1',observed_at=time.time(),rows=rows,slots=1000,free=1000-len(rows),
                selected=rows[0]['inventory_id'] if rows else None)|kw

class GarageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=prepare(Path(self.temp.name)/'Lite');Settings(self.root).save(log_level='Normal')
        self.log=setup_logging(self.root);self.addCleanup(self.close_log)
        self.a=Accounts(self.root,self.log);self.hb=time.time()
    def close_log(self):
        for h in tuple(self.log.handlers):self.log.removeHandler(h);h.close()
    def report(self,key='a',**kw):
        self.hb+=0.1
        return dict(state='Connected',region='eu',account=key*24,username='Test_'+key,
                    heartbeat=self.hb,resources=dict.fromkeys(RESOURCE_FIELDS),garage=snapshot())|kw
    def test_complete_partial_missing_and_no_false_sales(self):
        a=self.a;original=snapshot([vehicle(),vehicle(2,99,name='KV-1',tier=5,nation_id=0,vehicle_class='heavyTank')])
        a.apply(self.report(garage=original));self.assertTrue(a.garage.live)
        self.assertEqual(len(a.garage.data['snapshot']['rows']),2)
        path=a.garage.path(a.profile['key']);raw=path.read_bytes()
        a.apply(self.report(garage=None));self.assertFalse(a.garage.live);self.assertEqual(path.read_bytes(),raw)
        # Complete ownership but missing XP/config field must retain verified value with cached marker.
        rows=copy.deepcopy(original['rows']);rows[0]['xp']=None;rows[0]['ammunition']=None
        a.apply(self.report(garage=snapshot(rows)))
        d=a.garage.data;self.assertEqual(d['snapshot']['rows'][0]['xp'],100)
        self.assertEqual(set(d['cached']['1']),{'xp','ammunition'})
        a.apply(self.report(garage=snapshot([rows[0]])));self.assertEqual(len(a.garage.data['snapshot']['rows']),1)
        a.apply(self.report(garage=snapshot([])));self.assertEqual(a.garage.data['snapshot']['rows'],[])
    def test_isolation_protection_filters_backup_and_recreation(self):
        a=self.a;a.apply(self.report());main=a.profile['key']
        a.protect_tank(main,5953);prefs=copy.deepcopy(DEFAULT_FILTERS);prefs.update(nation='France',tiers=[3],classes=['Light'])
        a.set_garage_filters(main,prefs)
        a.apply(self.report('b',garage=snapshot([vehicle(3,100,name='KV-1',nation_id=0,tier=5,vehicle_class='heavyTank')])))
        second=a.profile['key'];self.assertEqual(a.garage_preferences(),(DEFAULT_FILTERS,set()))
        self.assertEqual(a.garage.data['snapshot']['rows'][0]['tank_id'],100)
        a.apply(dict(state='Game not running'));a.select(main)
        self.assertEqual(a.garage_preferences(),(prefs,{5953}));self.assertFalse(a.garage.live)
        self.assertEqual(a.garage.data['snapshot']['rows'][0]['tank_id'],5953)
        a.close();b=Accounts(self.root,self.log)
        self.assertEqual(b.garage_preferences(),(prefs,{5953}));self.assertEqual(b.garage.data['snapshot']['rows'][0]['xp'],100)
        meta=create_backup(self.root);self.assertEqual(meta['format'],'lite-garage-v4')
        _,files=inspect_backup(backup_path(self.root))
        for key in (main,second):self.assertIn('accounts/'+filename(key),files)
        b.protect_tank(main,5953);b.set_garage_filters(main,DEFAULT_FILTERS);b.select(second)
        stage_restore(self.root);self.assertTrue(apply_restore(self.root))
        c=Accounts(self.root,self.log);self.assertEqual(c.profile['key'],main);self.assertEqual(c.garage_preferences(),(prefs,{5953}))
        c.remove(second);self.assertFalse(c.garage.path(second).exists())
        c.apply(self.report('b',garage=None));self.assertIsNone(c.garage.data);self.assertEqual(c.garage_preferences(),(DEFAULT_FILTERS,set()))
    def test_validation_and_large_selection(self):
        rows=[vehicle(i,1000+i,name='Tank '+str(i),tier=(i%11)+1) for i in range(1,801)]
        s=snapshot(rows);validate_snapshot(s)
        with self.assertRaises(ValueError):validate_snapshot(snapshot([vehicle(),vehicle()]))
        with self.assertRaises(ValueError):validate_snapshot(snapshot([vehicle(xp=-1)]))
        with self.assertRaises(ValueError):validate_snapshot(snapshot([vehicle()],selected=99))
        with self.assertRaises(ValueError):validate_snapshot(snapshot([vehicle()],slots=10,free=11))
        f=copy.deepcopy(DEFAULT_FILTERS);f.update(tiers=[3,5],classes=['Light'],nation='France',protected=True)
        found=select_rows(rows,f,{1002,1004,1001});self.assertEqual([r['tank_id'] for r in found],[1004,1002])
        self.assertEqual(vehicle_type(vehicle(collector=True)),'Collector')
        self.assertEqual(vehicle_type(vehicle(collector=None)),'Unknown')
        self.a.apply(self.report(garage=s));self.assertEqual(len(self.a.garage.data['snapshot']['rows']),800)
        self.a.close();self.assertEqual(len(Accounts(self.root,self.log).garage.data['snapshot']['rows']),800)
    def test_catalogue_uses_verified_native_identity_only(self):
        from contextlib import contextmanager
        class Pack:
            def native_records(self,kind,cd):
                assert kind=='vehicles' and cd=='5953'
                doc={'identity':{'intCD':{'status':'observed','value':5953},'userName':{'status':'observed','value':'AMX 38'},
                                 'isCollectible':{'status':'unverified','value':True},'level':{'status':'observed','value':3}}}
                return [(0,0,0,0,0,json.dumps(doc))]
        class DB:
            active={'game_version':'2.4.2.1','sha256':'a'*64}
            @contextmanager
            def read(self):yield Pack()
        r=self.report(garage=snapshot([vehicle(name=None,tier=None,collector=None)]))
        out=Catalogue().enrich(r,DB())['garage']['rows'][0]
        self.assertEqual(out['name'],'AMX 38');self.assertEqual(out['tier'],3);self.assertIsNone(out['collector'])
        self.assertIsNone(r['garage']['rows'][0]['name'])
if __name__=='__main__':unittest.main()
