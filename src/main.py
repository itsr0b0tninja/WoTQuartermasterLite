"""Standalone Windows entry point with official module loading and transactional updates."""
import argparse
import logging
from pathlib import Path
import sys
import time
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QSpinBox, QPushButton, QLabel
from core.foundation import default_root, validate_root, prepare, Settings, setup_logging, VERSION, PRODUCT
from core.modules import Store, Runtime, SmokeTransport
from core.updater import EXE, helper, startup_gate, confirm_health, previous_result, pending, read_plan
from ui.window import Window, PAGES
from ui.updates import Updates
from ui.preferences import Maintenance, smoke_settings
from core.maintenance import apply_restore

def test_module(window,runtime):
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

def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('--smoke-test',action='store_true')
    parser.add_argument('--root',type=Path)
    parser.add_argument('--hold-test',action='store_true')
    parser.add_argument('--module-smoke-base')
    parser.add_argument('--fixture-manifest-sha')
    parser.add_argument('--expect-module',choices=('yes','no'))
    parser.add_argument('--update-smoke',choices=('stage','now'))
    parser.add_argument('--maintenance-smoke',choices=('exercise','rollback','rollback-normal'))
    parser.add_argument('--database-smoke',action='store_true')
    parser.add_argument('--connector-smoke',type=Path)
    parser.add_argument('--update-helper')
    parser.add_argument('--update-health')
    args=parser.parse_args(argv)
    if args.connector_smoke and not (args.smoke_test and args.root and not args.update_health and not args.update_helper and not args.update_smoke and not args.database_smoke):return 2
    if args.database_smoke and not (args.smoke_test and args.root and not args.update_health and not args.update_helper and not args.update_smoke):return 2
    if args.maintenance_smoke and not (args.smoke_test and args.root and args.module_smoke_base and args.expect_module=='yes' and not args.update_smoke): return 2
    if args.update_helper:
        if not args.root or args.update_health or args.smoke_test or args.hold_test or args.module_smoke_base or args.update_smoke:
            return 2
        return helper(args.root,args.update_helper)
    if args.root and not (args.smoke_test or args.hold_test or args.update_health): return 2
    if args.update_health and (not args.root or args.smoke_test or args.hold_test or args.module_smoke_base or args.update_smoke or Path(sys.executable).resolve()!= (args.root/EXE).resolve()):
        return 2
    if (args.module_smoke_base or args.fixture_manifest_sha or args.expect_module or args.update_smoke) and not (args.smoke_test and args.root and args.module_smoke_base and args.fixture_manifest_sha and (args.expect_module or args.update_smoke)):
        return 2
    app=QApplication([]); app.setApplicationName(PRODUCT); app.setApplicationVersion(VERSION)
    root=None; lock=None; log=None; updates=None; runtime=None; failure=[]
    try:
        root=validate_root(args.root or default_root()); root.mkdir(parents=True,exist_ok=True)
        lock=QLockFile(str(root/'.instance.lock'))
        if not lock.tryLock(0):
            if not (args.smoke_test or args.hold_test or args.update_health):
                QMessageBox.information(None,PRODUCT,'This installation is already running or cannot be locked.')
            return 3
        prepare(root)
        if not startup_gate(root,args.update_health):
            return 0
        if not args.update_health: apply_restore(root)
        log=setup_logging(root); log.info('STARTUP v%s',VERSION)
        settings=Settings(root)
        if settings.warning: log.warning(settings.warning)
        window=Window(settings,log); window.show_restored()
        saved_page=settings.values['selected_page']
        if settings.values['restore_page']=='yes' and saved_page in window.pages: window.navigate(saved_page)
        try:
            transport=SmokeTransport(args.module_smoke_base,args.fixture_manifest_sha) if args.module_smoke_base else None
            store=Store(root,log); runtime=Runtime(store,window)
            updates=Updates(window,store,runtime,transport,smoke=args.smoke_test or args.hold_test,health=bool(args.update_health))
            window.maintenance=Maintenance(window,store,runtime,updates,smoke=args.smoke_test or args.hold_test or bool(args.update_health))
            if args.update_health:
                updates.check(local_only=True)
            elif not (args.smoke_test or args.hold_test) or args.module_smoke_base:
                updates.check()
            else:
                updates.done=True
        except Exception:
            log.exception('MODULE_SETUP_FAILED')
            window.module_status('Module system unavailable — see local log')
            if args.update_health or args.update_smoke: raise
        if args.update_health:
            deadline=time.monotonic()+75
            def health():
                try:
                    if updates.busy and time.monotonic()<deadline:
                        QTimer.singleShot(50,health); return
                    assert updates.done and not updates.busy
                    page=settings.values.get('selected_page','Advisor')
                    if settings.values['restore_page']=='yes' and page in window.pages: window.navigate(page)
                    plan=read_plan(root,args.update_health)
                    if plan['smoke']:
                        if 'dummy' in runtime.loaded:
                            # Exercise external module code without changing saved test count.
                            assert runtime.call('dummy','double',21)==42
                    confirm_health(root,args.update_health,runtime,window)
                    log.info('UPDATE_HEALTH_READY %s',VERSION)
                    commit_deadline=time.monotonic()+180
                    # Wait for the old helper to commit before showing success or exiting fixture.
                    def committed():
                        try:
                            r=previous_result(root)
                            if not pending(root) and r.get('token')==args.update_health and r.get('status')=='success':
                                if plan['smoke']: window.close()
                                else:
                                    updates.health=False; updates.schedule.start(); updates.notify_result(); updates.check(); window.maintenance.start_schedule()
                                return
                            if time.monotonic()>=commit_deadline:
                                raise RuntimeError('Update helper did not confirm commit')
                            QTimer.singleShot(250,committed)
                        except Exception:
                            log.exception('UPDATE_COMMIT_STATUS_FAILED'); app.exit(1)
                    QTimer.singleShot(250,committed)
                except Exception:
                    log.exception('UPDATE_HEALTH_FAILED'); failure.append(True); app.exit(1)
            QTimer.singleShot(250,health)
        if args.smoke_test or args.hold_test:
            deadline=time.monotonic()+(150 if args.database_smoke else 100)
            stage_started=False
            db_started=False
            def smoke():
                nonlocal stage_started,db_started
                if updates and updates.busy and time.monotonic()<deadline:
                    QTimer.singleShot(50,smoke); return
                if args.connector_smoke:
                    try:
                        from ui.connector import compiled_connector_smoke
                        compiled_connector_smoke(window,args.connector_smoke)
                        log.info('CONNECTOR_SMOKE_READY')
                    except Exception:
                        log.exception('CONNECTOR_SMOKE_FAILED');failure.append(True)
                    window.close()
                    return
                if args.database_smoke:
                    try:
                        if not db_started:
                            assert window.maintenance.check_db(True),'Database worker unavailable'
                            db_started=True
                            QTimer.singleShot(100,smoke);return
                        if window.maintenance.busy and time.monotonic()<deadline:
                            QTimer.singleShot(100,smoke);return
                        from ui.preferences import compiled_database_smoke
                        compiled_database_smoke(window)
                        log.info('DATABASE_SMOKE_READY')
                    except Exception:
                        log.exception('DATABASE_SMOKE_FAILED');failure.append(True)
                    window.close()
                    return
                if args.maintenance_smoke:
                    try:
                        assert updates and updates.done and not updates.busy and runtime and 'dummy' in runtime.loaded
                        from ui.preferences import compiled_maintenance_smoke
                        compiled_maintenance_smoke(window,store,runtime,updates,args.maintenance_smoke)
                        log.info('MAINTENANCE_SMOKE_READY %s',args.maintenance_smoke)
                    except Exception:
                        log.exception('MAINTENANCE_SMOKE_FAILED'); failure.append(True)
                    finally: window.close()
                    return
                if args.update_smoke:
                    try:
                        assert updates and not updates.busy and updates.done
                        if not stage_started:
                            assert updates.available, 'No update offered'
                            assert updates.download()
                            stage_started=True; QTimer.singleShot(50,smoke); return
                        assert updates.staged and pending(root), 'No verified staging'
                        log.info('UPDATE_SMOKE_STAGED')
                        if args.update_smoke=='now':
                            assert updates.restart()
                        else: window.close()
                    except Exception:
                        log.exception('UPDATE_SMOKE_FAILED'); failure.append(True); window.close()
                    return
                try:
                    assert updates is None or (updates.done and not updates.busy)
                    if updates and not args.expect_module and not args.hold_test: smoke_settings(window)
                    assert window.isVisible()
                    assert not window.header_pixmap.isNull() and not window.logo_pixmap.isNull() and not window.brand_icon.isNull()
                    for page in PAGES:
                        window.buttons[page].click(); assert window.stack.currentWidget() is window.pages[page]
                    if args.expect_module=='yes':
                        test_module(window,runtime); log.info('MODULE_SMOKE_READY')
                    elif args.expect_module=='no':
                        assert 'Module Test' not in window.buttons
                        log.info('MODULE_SMOKE_OFFLINE_EMPTY')
                    window.navigate('Advisor'); log.info('SMOKE_READY')
                except Exception:
                    log.exception('SMOKE_FAILED'); failure.append(True)
                finally:
                    if not args.hold_test: window.close()
            QTimer.singleShot(250,smoke)
            if args.hold_test: QTimer.singleShot(45000,window.close)
        code=app.exec()
        if getattr(window,'maintenance',None): window.maintenance.close()
        if updates: updates.close()
        if runtime: runtime.close()
        log.info('SHUTDOWN')
        return 1 if failure else code
    except Exception as exc:
        if log: log.exception('Startup failed')
        if not (args.smoke_test or args.hold_test or args.update_health):
            QMessageBox.critical(None,PRODUCT+' startup failed',str(exc)+'\nUse a separate writable folder, or contact support if update recovery is required.')
        return 2
    finally:
        if updates and updates.busy: updates.close()
        logging.shutdown()
        if lock is not None and lock.isLocked(): lock.unlock()

if __name__=='__main__': sys.exit(main())
