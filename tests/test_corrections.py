import sys,tempfile,unittest,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.foundation import prepare
from core.corrections import Corrections,base_name,validate
class Pack:
    def __init__(self,name='AMX 38'):self.name=name
    def native_records(self,category,key):
        if category!='vehicles' or key!='5953':return ()
        return [(None,None,None,None,None,json.dumps({'identity':{'intCD':{'status':'observed','value':5953},'userName':{'status':'observed','value':self.name}}}))]
class CorrectionTests(unittest.TestCase):
    def test_scope_and_reconciliation(self):
        with tempfile.TemporaryDirectory() as t:
            root=prepare(Path(t));m={'sha256':'a'*64,'game_version':'2.4.2.1'};p=Pack()
            c=Corrections(root)
            r={'state':'Connected','patch':'2.4.2.1','tank':{'tank_id':5953,'name':'New name'}}
            c.observe(p,m,r|{'state':'Outside garage'});self.assertFalse(c.path.exists())
            c.observe(p,m,r|{'tank':{'tank_id':9,'name':'Unknown'}});self.assertFalse(c.path.exists())
            c.observe(p,m,r);self.assertEqual(c.effective(p,m,5953),'New name')
            c=Corrections(root);self.assertEqual(c.effective(p,m,5953),'New name')
            self.assertEqual(c.effective(p,m,5953,'2.4.3.0'),'AMX 38')
            m2=m|{'sha256':'b'*64}
            self.assertEqual(c.effective(p,m2,5953),'AMX 38')
            c.reconcile(p,m2);self.assertEqual(c.effective(p,m2,5953),'New name')
            p=Pack('New name');m3=m2|{'sha256':'c'*64}
            c.reconcile(p,m3);self.assertEqual(c.data['vehicles'],{})
            c.observe(p,m3,r|{'tank':{'tank_id':5953,'name':'Newer'}})
            c.reconcile(p,m3,'2.4.3.0');self.assertEqual(c.data['vehicles'],{})
            c.path.write_text('invalid')
            bad=Corrections(root);self.assertTrue(bad.warning);bad.observe(p,m3,r);self.assertEqual(c.path.read_text(),'invalid')
