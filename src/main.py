"""Standalone Windows entry point. Offline by design for v0.1.0."""
import argparse
import logging
from pathlib import Path
import sys
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from core.foundation import default_root, validate_root, prepare, Settings, setup_logging, VERSION, PRODUCT
from ui.window import Window, PAGES


def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument('--smoke-test',action='store_true'); parser.add_argument('--root',type=Path); parser.add_argument('--hold-test',action='store_true'); args=parser.parse_args(argv)
    if args.root and not (args.smoke_test or args.hold_test): return 2
    app=QApplication([]); app.setApplicationName(PRODUCT); app.setApplicationVersion(VERSION)
    root=None; lock=None; log=None; failure=[]
    try:
        root=validate_root(args.root or default_root()); root.mkdir(parents=True,exist_ok=True)
        lock=QLockFile(str(root/'.instance.lock'))
        if not lock.tryLock(0):
            if not (args.smoke_test or args.hold_test): QMessageBox.information(None,PRODUCT,'This installation is already running or cannot be locked.')
            return 3
        prepare(root); log=setup_logging(root); log.info('STARTUP v%s',VERSION)
        settings=Settings(root)
        if settings.warning: log.warning(settings.warning)
        window=Window(settings,log); window.show_restored()
        if args.smoke_test or args.hold_test:
            def smoke():
                try:
                    assert window.isVisible()
                    assert not window.header_pixmap.isNull() and not window.logo_pixmap.isNull() and not window.brand_icon.isNull()
                    for page in PAGES:
                        window.buttons[page].click(); assert window.stack.currentWidget() is window.pages[page]
                    window.navigate('Advisor'); log.info('SMOKE_READY')
                except Exception:
                    log.exception('SMOKE_FAILED'); failure.append(True)
                finally:
                    if not args.hold_test: window.close()
            QTimer.singleShot(250,smoke)
            if args.hold_test: QTimer.singleShot(45000,window.close)
        code=app.exec(); log.info('SHUTDOWN'); return 1 if failure else code
    except Exception as exc:
        if log: log.exception('Startup failed')
        if not (args.smoke_test or args.hold_test): QMessageBox.critical(None,PRODUCT+' startup failed',str(exc)+'\nUse a separate writable folder.')
        return 2
    finally:
        if lock is not None and lock.isLocked(): lock.unlock()
        logging.shutdown()

if __name__=='__main__': sys.exit(main())
