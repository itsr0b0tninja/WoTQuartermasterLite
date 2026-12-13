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

    def test_settings_categories_and_responsive_panels(self):
        with tempfile.TemporaryDirectory() as d:
            root=prepare(Path(d)); logger=setup_logging(root)
            try:
                w=Window(Settings(root),logger); w.showNormal(); self.app.processEvents()
                from ui.preferences import CATEGORIES_UI
                w.navigate('App Settings')
                for key,title in CATEGORIES_UI:
                    w.settings_nav[key].click()
                    self.app.processEvents()
                    self.assertEqual(w.settings_category,key)
                    self.assertIs(w.settings_stack.currentWidget(),w.settings_pages[key][0])
                    self.assertTrue(w.settings_nav[key].isChecked())
                    panels=w.settings_pages[key][1]
                    panels.arrange(1100); self.assertEqual(panels.columns,2)
                    panels.arrange(650); self.assertEqual(panels.columns,1)
                    panels.arrange(w.settings_pages[key][0].viewport().width())
                w.select_settings('diagnostics')
                self.assertTrue(w.diagnostic_details.isVisible())
                self.assertTrue(w.copy_diag.isVisible())
                self.assertTrue(w.refresh_diag.isVisible())
                self.assertFalse(w.log_view.isVisible())
                # Exercise long asynchronous data and real geometry, not visibility flags alone.
                for width in (1450,1000):
                    w.resize(width,700)
                    for key,labels in [('diagnostics',(w.diagnostic_details,w.diagnostic_errors)),('storage',(w.storage_details,))]:
                        w.select_settings(key)
                        for item in labels:item.setText(('Long diagnostic line with detailed information '*3+'\n')*18)
                        for _ in range(6):self.app.processEvents()
                        for item in labels:
                            self.assertGreaterEqual(item.height(),item.heightForWidth(item.width())-2)
                            self.assertTrue(item.parentWidget().rect().contains(item.geometry()))
                        scroll=w.settings_pages[key][0]
                        self.assertGreater(scroll.verticalScrollBar().maximum(),0)
                w.select_settings('appearance')
                control=w.controls['advisor_side']; control.setCurrentIndex(control.findData('right'))
                self.assertEqual(Settings(root).values['advisor_side'],'right')
                self.assertIs(w.advisor_row.itemAt(0).widget(),w.stats_panel)
                w.reset_appearance.click()
                self.assertEqual(Settings(root).values['advisor_side'],'left')
                w.resize(1920,1080); self.app.processEvents()
                w.resize(1000,600); self.app.processEvents()
                w.close()
            finally:
                for h in tuple(logger.handlers): logger.removeHandler(h); h.close()
