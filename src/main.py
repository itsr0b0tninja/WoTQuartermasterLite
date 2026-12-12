"""Standalone Windows entry point with official module loading."""
import argparse
import logging
from pathlib import Path
import queue
import sys
import time
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QSpinBox, QPushButton, QLabel
from core.foundation import default_root, validate_root, prepare, Settings, setup_logging, VERSION, PRODUCT
from core.modules import Store, Manager, Runtime, SmokeTransport
from ui.window import Window, PAGES

def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('--smoke-test',action='store_true')
    parser.add_argument('--root',type=Path)
    parser.add_argument('--hold-test',action='store_true')
    parser.add_argument('--module-smoke-base')
    parser.add_argument('--fixture-manifest-sha')
    parser.add_argument('--expect-module',choices=('yes','no'))
    args=parser.parse_args(argv)
    if args.root and not (args.smoke_test or args.hold_test):
        return 2
    if (args.module_smoke_base or args.fixture_manifest_sha or args.expect_module) and not (args.smoke_test and args.root and args.module_smoke_base and args.fixture_manifest_sha and args.expect_module):
        return 2
    app=QApplication([]); app.setApplicationName(PRODUCT); app.setApplicationVersion(VERSION)
    root=None; lock=None; log=None; manager=None; runtime=None; timer=None; failure=[]
    try:
        root=validate_root(args.root or default_root()); root.mkdir(parents=True,exist_ok=True)
        lock=QLockFile(str(root/'.instance.lock'))
        if not lock.tryLock(0):
            if not (args.smoke_test or args.hold_test):
                QMessageBox.information(None,PRODUCT,'This installation is already running or cannot be locked.')
            return 3
        prepare(root); log=setup_logging(root); log.info('STARTUP v%s',VERSION)
        settings=Settings(root)
        if settings.warning:
            log.warning(settings.warning)
        window=Window(settings,log); window.show_restored()
        done=False
        # The shell is usable even if module store setup fails.
        try:
            transport=SmokeTransport(args.module_smoke_base,args.fixture_manifest_sha) if args.module_smoke_base else None
            store=Store(root,log); manager=Manager(store,transport); runtime=Runtime(store,window)
            timer=QTimer(window)
            def poll():
                nonlocal done
                try:
                    while True:
                        event=manager.events.get_nowait()
                        if event[0]=='ready':
                            runtime.activate(event[1])
                        elif event[0]=='status':
                            window.module_status(*event[1:])
                        elif event[0]=='finished':
                            done=True
                            if runtime.failed:
                                window.module_status('Some modules failed to load — see local log')
                            timer.stop()
                except queue.Empty:
                    pass
            timer.timeout.connect(poll); timer.start(40)
            # Old foundation-only smoke/hold checks do not contact the network.
            if not (args.smoke_test or args.hold_test) or args.module_smoke_base:
                manager.start()
            else:
                done=True
        except Exception:
            log.exception('MODULE_SETUP_FAILED')
            window.module_status('Module system unavailable — see local log')
            done=True
        if args.smoke_test or args.hold_test:
            deadline=time.monotonic()+75
            def smoke():
                if not done and time.monotonic()<deadline:
                    QTimer.singleShot(50,smoke)
                    return
                try:
                    assert done, 'Module worker timeout'
                    assert window.isVisible()
                    assert not window.header_pixmap.isNull() and not window.logo_pixmap.isNull() and not window.brand_icon.isNull()
                    for page in PAGES:
                        window.buttons[page].click(); assert window.stack.currentWidget() is window.pages[page]
                    if args.expect_module=='yes':
                        assert runtime and 'dummy' in runtime.loaded
                        assert 'Module Test' in window.buttons
                        window.buttons['Module Test'].click()
                        page=window.pages['Module Test']
                        spin=page.findChild(QSpinBox,'dummyValue')
                        button=page.findChild(QPushButton,'dummyDouble')
                        result=page.findChild(QLabel,'dummyResult')
                        count=page.findChild(QLabel,'dummyCount')
                        reset=page.findChild(QPushButton,'dummyReset')
                        assert spin and button and result and count and reset
                        initial=int(count.text())
                        spin.setValue(21); button.click()
                        assert result.text()=='42' and int(count.text())==initial+1
                        assert runtime.store.pref('dummy')['operations']==initial+1
                        reset.click(); assert result.text()=='—' and count.text()=='0'
                        assert runtime.store.pref('dummy')['operations']==0
                        log.info('MODULE_SMOKE_READY')
                    elif args.expect_module=='no':
                        assert 'Module Test' not in window.buttons
                        log.info('MODULE_SMOKE_OFFLINE_EMPTY')
                    window.navigate('Advisor'); log.info('SMOKE_READY')
                except Exception:
                    log.exception('SMOKE_FAILED'); failure.append(True)
                finally:
                    if not args.hold_test:
                        window.close()
            QTimer.singleShot(250,smoke)
            if args.hold_test:
                QTimer.singleShot(45000,window.close)
        code=app.exec()
        if timer: timer.stop()
        if manager: manager.stop()
        if runtime: runtime.close()
        log.info('SHUTDOWN')
        return 1 if failure else code
    except Exception as exc:
        if log: log.exception('Startup failed')
        if not (args.smoke_test or args.hold_test):
            QMessageBox.critical(None,PRODUCT+' startup failed',str(exc)+'\nUse a separate writable folder.')
        return 2
    finally:
        if manager and manager.thread and manager.thread.is_alive(): manager.stop()
        if lock is not None and lock.isLocked(): lock.unlock()
        logging.shutdown()

if __name__=='__main__': sys.exit(main())
