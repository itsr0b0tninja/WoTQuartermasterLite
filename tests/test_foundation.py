import sys
from pathlib import Path
import tempfile
import unittest
import shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.foundation import FOLDERS, MARKER, Settings, prepare, setup_logging

class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name)/'Lite folder'
    def test_first_second_and_moved(self):
        prepare(self.root); self.assertTrue(all((self.root/n).is_dir() for n in FOLDERS)); self.assertTrue((self.root/MARKER).is_file())
        Settings(self.root).save(maximized='no'); original=(self.root/'settings.ini').read_bytes(); (self.root/'accounts'/'sentinel').write_text('keep')
        prepare(self.root); self.assertEqual((self.root/'settings.ini').read_bytes(),original)
        moved=self.root.with_name('moved'); shutil.move(self.root,moved); prepare(moved); self.assertEqual((moved/'accounts'/'sentinel').read_text(),'keep'); self.assertEqual(Settings(moved).values['maximized'],'no')
    def test_missing_folder(self):
        prepare(self.root); (self.root/'cache').rmdir(); prepare(self.root); self.assertTrue((self.root/'cache').is_dir())
    def test_full_conflict(self):
        self.root.mkdir(); (self.root/'.quartermaster-alpha').write_text('Full')
        with self.assertRaises(ValueError): prepare(self.root)
        self.assertEqual([p.name for p in self.root.iterdir()],['.quartermaster-alpha'])
    def test_unknown_conflict(self):
        self.root.mkdir(); (self.root/'settings.ini').write_text('other')
        with self.assertRaises(ValueError): prepare(self.root)
        self.assertEqual((self.root/'settings.ini').read_text(),'other')
    def test_corrupt_settings(self):
        prepare(self.root); p=self.root/'settings.ini'; (self.root/'settings.lastgood.ini').unlink(); p.write_bytes(b'\xffbad'); s=Settings(self.root)
        self.assertTrue(s.warning); self.assertFalse(s.save(maximized='no')); self.assertEqual(p.read_bytes(),b'\xffbad')
    def test_rotation(self):
        prepare(self.root); log=setup_logging(self.root,max_bytes=300,backups=2)
        try:
            for i in range(60): log.warning('test %s %s',i,'x'*50)
            self.assertTrue((self.root/'logs'/'quartermaster.log.1').is_file()); self.assertLessEqual(len(list((self.root/'logs').iterdir())),3)
        finally:
            for h in tuple(log.handlers): log.removeHandler(h); h.close()

if __name__=='__main__': unittest.main()
