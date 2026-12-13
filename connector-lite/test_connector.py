from __future__ import print_function
import os,sys,types,tempfile,shutil,json,unittest
from contextlib import contextmanager
from collections import namedtuple
bw=types.ModuleType('BigWorld')
bw.callback=lambda delay,fn:1
bw.cancelCallback=lambda handle:None
bw.player=lambda:namedtuple('Player','databaseID')(123)
sys.modules['BigWorld']=bw
helpers=types.ModuleType('helpers')
helpers.isPlayerAccount=lambda:True
cache=types.ModuleType('cache');cache.waitForSync=False;cache.isSynced=lambda:True
helpers.dependency=namedtuple('Dependency','instance')(lambda cls:cache)
sys.modules['helpers']=helpers
for n in ('skeletons','skeletons.gui','skeletons.gui.shared'):
    sys.modules[n]=types.ModuleType(n)
sys.modules['skeletons.gui.shared'].IItemsCache=object
current=types.ModuleType('CurrentVehicle')
current.g_currentVehicle=namedtuple('Current','isPresent item')(lambda:True,namedtuple('Tank','intCD userName')(5953,u'AMX 38'))
sys.modules['CurrentVehicle']=current
import mod_wot_quartermaster_lite_connector as m

class Test(unittest.TestCase):
    def test_config_and_heartbeat(self):
        folder=tempfile.mkdtemp(); old=os.getcwd()
        try:
            game=os.path.join(folder,'game');dest=os.path.join(folder,'lite')
            os.makedirs(os.path.join(game,'mods','2.4.2.1'));os.mkdir(dest)
            open(os.path.join(game,'version.xml'),'w').write('<root><version>2.4.2.1</version></root>')
            mods=os.path.join(game,'mods','2.4.2.1')
            for other in ('connector.ini','master_connector.ini'):
                open(os.path.join(mods,other),'w').write('untouched')
            token='a'*32
            open(os.path.join(mods,'quartermaster_lite.ini'),'w').write('[Connector]\nlite_path='+dest+'\nregion=eu\ninstallation='+token+'\n')
            os.chdir(game); self.assertEqual(m.config(),(dest,'eu',token,'2.4.2.1'))
            c=m.Connector();c.start()
            p=os.path.join(dest,'connector.json')
            self.assertEqual(json.load(open(p))['status'],'starting')
            c.tick();s=json.load(open(p));self.assertEqual(s['status'],'garage')
            self.assertEqual(s['selected_tank']['tank_id'],5953);self.assertEqual(len(s['account']),24)
            self.assertEqual(s['revision'],2);self.assertEqual(s['installation'],token)
            helpers.isPlayerAccount=lambda:False
            c.tick();s=json.load(open(p));self.assertEqual(s['status'],'outside_garage')
            self.assertIsNone(s['account']);self.assertIsNone(s['selected_tank'])
            c.stop();self.assertEqual(json.load(open(p))['status'],'stopped')
            for other in ('connector.ini','master_connector.ini'):
                self.assertEqual(open(os.path.join(mods,other)).read(),'untouched')
            self.assertEqual(os.listdir(dest),['connector.json'])
        finally:os.chdir(old);shutil.rmtree(folder)
if __name__=='__main__':unittest.main()
