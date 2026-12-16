from __future__ import print_function
import os,sys,types,tempfile,shutil,json,unittest
from contextlib import contextmanager
from collections import namedtuple
bw=types.ModuleType('BigWorld')
bw.callback=lambda delay,fn:1
bw.cancelCallback=lambda handle:None
bw.player=lambda:namedtuple('Player','databaseID name')(123,u'Test_Player')
sys.modules['BigWorld']=bw
helpers=types.ModuleType('helpers')
helpers.isPlayerAccount=lambda:True
cache=types.ModuleType('cache');cache.waitForSync=False;cache.isSynced=lambda:True
stats=namedtuple('Stats','credits gold crystal freeXP isPremium activePremiumExpiryTime')(1450000,250,3200,12450,True,1900000000)
cache.items=namedtuple('Items','stats')(stats)
helpers.dependency=namedtuple('Dependency','instance')(lambda cls:cache)
sys.modules['helpers']=helpers
for n in ('skeletons','skeletons.gui','skeletons.gui.shared'):
    sys.modules[n]=types.ModuleType(n)
sys.modules['skeletons.gui.shared'].IItemsCache=object
current=types.ModuleType('CurrentVehicle')
current.g_currentVehicle=namedtuple('Current','isPresent item')(lambda:True,namedtuple('Tank','intCD userName')(5953,u'AMX 38'))
sys.modules['CurrentVehicle']=current
# Exercise the exact compiled archive when supplied, not just the source.
if len(sys.argv)>1 and sys.argv[1].endswith('.wotmod'):
    import imp,zipfile
    archive=sys.argv.pop(1);temp=tempfile.mkdtemp()
    try:
        with zipfile.ZipFile(archive) as z:
            member='res/scripts/client/gui/mods/mod_wot_quartermaster_lite_connector.pyc'
            assert z.namelist()==[member] and z.testzip() is None
            info=z.getinfo(member)
            assert info.compress_type==zipfile.ZIP_STORED and info.compress_size==info.file_size
            p=os.path.join(temp,'connector.pyc')
            with open(p,'wb') as f:f.write(z.read(member))
        m=imp.load_compiled('mod_wot_quartermaster_lite_connector',p)
    finally:shutil.rmtree(temp)
else:
    import mod_wot_quartermaster_lite_connector as m

class Test(unittest.TestCase):
    def test_config_and_heartbeat(self):
        folder=tempfile.mkdtemp(); old=os.getcwd()
        try:
            game=os.path.join(folder,'game');dest=os.path.join(folder,'lite')
            os.makedirs(os.path.join(game,'mods','2.4.2.1'));os.mkdir(dest)
            open(os.path.join(game,'version.xml'),'w').write('<root><version>2.4.2.1</version></root>')
            mods=os.path.join(game,'mods','2.4.2.1')
            for other in ('connector.ini','wot_master_connector.wotmod'):
                open(os.path.join(mods,other),'w').write('untouched')
            token='a'*32
            open(os.path.join(mods,'quartermaster_lite.ini'),'w').write('[Connector]\nlite_path='+dest+'\nregion=eu\ninstallation='+token+'\n')
            os.chdir(game); self.assertEqual(m.config(),(dest,'eu',token,'2.4.2.1'))
            c=m.Connector();c.start()
            p=os.path.join(dest,'connector.json')
            self.assertEqual(json.load(open(p))['status'],'starting')
            c.tick();s=json.load(open(p));self.assertEqual(s['status'],'garage')
            self.assertEqual(s['selected_tank']['tank_id'],5953);self.assertEqual(len(s['account']),24)
            self.assertEqual(s['revision'],2);self.assertEqual(s['installation'],token);self.assertEqual(s['connector_version'],m.VERSION)
            self.assertEqual(s['username'],u'Test_Player');self.assertEqual(s['account'],m.account_key(bw.player()))
            self.assertEqual(s['resources'],dict(credits=1450000,gold=250,bonds=3200,free_xp=12450,premium=True,premium_expiry=1900000000))
            cache.items=namedtuple('Items','stats')(stats._replace(credits=0,gold=True,isPremium=False))
            values=m.account_resources(cache);self.assertEqual(values['credits'],0);self.assertIsNone(values['gold']);self.assertFalse(values['premium']);self.assertIsNone(values['premium_expiry'])
            cache.items=namedtuple('Items','stats')(object());self.assertTrue(all(v is None for v in m.account_resources(cache).values()))
            cache.items=namedtuple('Items','stats')(stats)
            old_key=s['account'];bw.player=lambda:namedtuple('Player','databaseID name')(123,u'Renamed_Player')
            c.tick();s=json.load(open(p));self.assertEqual(s['username'],u'Renamed_Player');self.assertEqual(s['account'],old_key)
            bw.player=lambda:namedtuple('Player','databaseID')(123)
            c.tick();s=json.load(open(p));self.assertIsNone(s['username']);self.assertEqual(s['status'],'garage');self.assertEqual(s['account'],old_key)
            helpers.isPlayerAccount=lambda:False
            c.tick();s=json.load(open(p));self.assertEqual(s['status'],'outside_garage')
            self.assertIsNone(s['account']);self.assertIsNone(s['username']);self.assertIsNone(s['selected_tank']);self.assertIsNone(s['resources'])
            c.stop();self.assertEqual(json.load(open(p))['status'],'stopped')
            for other in ('connector.ini','wot_master_connector.wotmod'):
                self.assertEqual(open(os.path.join(mods,other)).read(),'untouched')
            self.assertEqual(os.listdir(dest),['connector.json'])
        finally:os.chdir(old);shutil.rmtree(folder)
if __name__=='__main__':unittest.main()
