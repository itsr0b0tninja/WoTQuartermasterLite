import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QLockFile
from core.foundation import prepare, Settings, setup_logging
from ui.window import Window, PAGES

class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
    def test_lock(self):
        with tempfile.TemporaryDirectory() as d:
            a=QLockFile(str(Path(d)/'.instance.lock')); b=QLockFile(str(Path(d)/'.instance.lock'))
            self.assertTrue(a.tryLock(0))
            try: self.assertFalse(b.tryLock(0))
            finally: a.unlock()
            self.assertTrue(b.tryLock(0)); b.unlock()
    def test_navigation_branding_restore(self):
        with tempfile.TemporaryDirectory() as d:
            root=prepare(Path(d)); logger=setup_logging(root)
            try:
                w=Window(Settings(root),logger); w.show_restored(); self.app.processEvents(); self.assertTrue(w.isMaximized())
                for n in PAGES:
                    w.buttons[n].click(); self.assertIs(w.stack.currentWidget(),w.pages[n]); self.assertTrue(w.buttons[n].isChecked())
                self.assertFalse(w.header_pixmap.isNull()); self.assertFalse(w.logo_pixmap.isNull()); self.assertFalse(w.brand_icon.isNull())
                w.showNormal(); self.app.processEvents(); w.close(); self.app.processEvents(); self.assertTrue(Settings(root).values['geometry']); self.assertEqual(Settings(root).values['maximized'],'no')
                w2=Window(Settings(root),logger); w2.show_restored(); self.app.processEvents(); self.assertTrue(w2.isVisible()); self.assertFalse(w2.isMaximized()); w2.close()
            finally:
                for h in tuple(logger.handlers): logger.removeHandler(h); h.close()
