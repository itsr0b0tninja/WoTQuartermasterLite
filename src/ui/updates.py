"""Minimal updater controls; all network/staging work runs outside the UI thread."""
from __future__ import annotations
from datetime import datetime
import queue
import threading
import time
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMessageBox
from core.foundation import VERSION
from core.modules import Manager, Transport, save_json
from core.updater import (bundle_key, can_install, choose_updates, due, pending,
    previous_result, read_plan, rootpath, stage, start_helper, load)

class Updates:
    def __init__(self,window,store,runtime,transport=None,smoke=False,health=False):
        self.window=window; self.store=store; self.runtime=runtime
        self.root=store.root; self.transport=transport or Transport()
        self.smoke=smoke; self.health=health
        self.manager=None; self.worker=None; self.cancel=None
        self.queue=queue.Queue(); self.busy=False; self.done=False
        self.available=None; self.staged=None; self.notified=set()
        self.last_attempt=time.time(); self.manual=False; self.dialog=None; self.remote={}; self.entries={}; self.restore_page_pending=True
        self.last_checked=None; self.check_result=None; self.error=None
        self.result_seen=None
        self.poller=QTimer(window); self.poller.setInterval(50); self.poller.timeout.connect(self.poll)
        self.schedule=QTimer(window); self.schedule.setInterval(60000); self.schedule.timeout.connect(self.tick)
        window.update_check.clicked.connect(lambda:self.check(True))
        window.update_indicator.clicked.connect(lambda:(window.navigate('App Settings'),window.select_settings('updates')))
        window.update_action.clicked.connect(self.action)
        window.update_cancel.clicked.connect(self.cancel_stage)
        try:
            self.last_checked=load(rootpath(self.root,'check.json')).get('time')
        except Exception: pass
        self.render('Ready')
        if not smoke and not health:
            self.schedule.start()
            self.notify_result()
    def notify_result(self):
        result=previous_result(self.root)
        if not result: return
        notice_id=str(result.get('token'))+':'+str(result.get('status'))+':'+str(result.get('time'))
        if notice_id==self.result_seen: return
        try:
            seen=load(rootpath(self.root,'notice.json')).get('notice')
        except Exception: seen=None
        token=result.get('token')
        if not token or notice_id==seen: return
        self.result_seen=notice_id
        try: save_json(rootpath(self.root,'notice.json'),{'notice':notice_id})
        except Exception: self.store.log.exception('UPDATE_NOTICE_SAVE_FAILED')
        status=result.get('status')
        if status=='success' and self.window.settings.values['notify_success']=='yes':
            self.message('Update successful','Quartermaster Lite '+result.get('version',VERSION)+' and its updated components are ready.')
        elif status=='restored':
            self.message('Previous version restored','Quartermaster Lite '+result.get('version',VERSION)+' was restored at your request.')
        elif status=='failed':
            self.message('Update not installed','The previous working installation was retained or restored. See the local log for details.')
        elif status=='recovery-blocked':
            self.message('Update recovery requires attention','Recovery files were retained. Please contact support with the local logs.')
    def tick(self):
        if self.window.settings.values['auto_updates']=='yes' and not self.busy and not self.staged and time.time()-self.last_attempt>=int(self.window.settings.values['update_interval'])*3600:
            self.check(False)
        self.notify_result()
    def render(self,status=None):
        w=self.window
        if status is not None:
            w.update_status.setText(status)
        w.update_modules.setText('Installed modules: '+str(len(self.runtime.loaded)))
        stamp='Not yet checked'
        try:
            if self.last_checked is not None: stamp=datetime.fromtimestamp(self.last_checked).strftime('%d/%m/%Y %H:%M:%S')
        except (ValueError,TypeError,OSError,OverflowError): pass
        w.update_checked.setText('Last checked: '+stamp)
        maintenance_busy=getattr(getattr(w,'maintenance',None),'busy',False)
        w.update_check.setEnabled(not self.busy and not self.health and not self.staged and not maintenance_busy)
        w.update_cancel.setVisible(self.worker is not None and self.worker.is_alive())
        plan=self.staged or self.available
        w.update_action.setVisible(bool(plan) and not self.health)
        w.update_action.setEnabled(not self.busy and not self.health and not maintenance_busy)
        w.update_action.setText('Restart and install' if self.staged else 'Download updates')
        w.update_details.setText(self.describe(plan) if plan else '')
        w.update_indicator.setText('Update ready' if self.staged else 'Updates available' if self.available else 'Updating…' if self.busy else 'Updates')
    def describe(self,plan):
        if not plan: return ''
        parts=[]
        if plan['app']:
            parts.append('Quartermaster Lite '+plan['old_app']+' → '+plan['new_app']+'\n'+plan['app'].get('description','Application update'))
        for mid,e in plan['changes'].items():
            old=plan['old'].get(mid,{}).get('version','Not installed')
            parts.append(e['name']+' '+old+' → '+e['version']+'\n'+e['description'])
        total=sum(e['size'] for e in plan['changes'].values())+(plan['app']['size'] if plan['app'] else 0)
        return '\n\n'.join(parts)+f'\n\nTotal: {total/1024**2:.2f} MiB'
    def message(self,title,text,button=None,callback=None):
        if self.smoke or self.health: return
        if self.dialog is not None: return
        box=QMessageBox(self.window); box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText); box.setText(text)
        if button:
            action=box.addButton(button,QMessageBox.ButtonRole.AcceptRole)
            box.addButton('Later',QMessageBox.ButtonRole.RejectRole)
        else:
            action=None; box.addButton(QMessageBox.StandardButton.Ok)
        self.dialog=box
        def finish(_):
            clicked=box.clickedButton()
            self.dialog=None; box.deleteLater()
            if action is not None and clicked is action and callback: callback()
        box.finished.connect(finish); box.open()
    def check(self,manual=False,local_only=False):
        if self.busy or self.staged or getattr(getattr(self.window,'maintenance',None),'busy',False): return False
        self.last_attempt=time.time(); self.manual=manual
        self.store.log.debug('UPDATE_CHECK manual=%s local_only=%s',manual,local_only)
        self.check_result=None; self.done=False; self.busy=True; self.error=None
        self.manager=Manager(self.store,self.transport,local_only=local_only)
        self.manager.start(); self.poller.start()
        self.render('Checking software components…' if not local_only else 'Loading installed components…')
        return True
    def poll(self):
        if self.manager:
            try:
                while True:
                    event=self.manager.events.get_nowait()
                    if event[0]=='ready':
                        self.runtime.activate(event[1])
                        page=self.window.settings.values['selected_page']
                        if self.restore_page_pending and self.window.settings.values['restore_page']=='yes' and self.window.current_page=='Advisor' and page in self.window.pages:
                            self.window.navigate(page); self.restore_page_pending=False
                    elif event[0]=='status': self.window.module_status(*event[1:])
                    elif event[0]=='checked': self.check_result=event[1:]
                    elif event[0]=='finished':
                        self.manager=None; self.busy=False; self.done=True
                        self.checked()
                        break
            except queue.Empty: pass
        try:
            while True:
                event=self.queue.get_nowait()
                if event[0]=='progress':
                    self.window.module_status(*event[1:]); self.render(event[1])
                elif event[0]=='staged':
                    self.busy=False; self.worker=None; self.done=True
                    self.staged=read_plan(self.root,event[1]); self.available=None
                    self.window.module_status('Updates ready — restart to install')
                    self.render('Updates verified. Install now or on next startup.')
                    self.message('Updates ready',self.describe(self.staged)+'\n\nInstall now and reopen Lite, or continue using Lite. The approved update will install automatically on next startup.','Restart and install',self.restart)
                elif event[0]=='error':
                    self.worker=None; self.busy=False; self.done=True; self.error=event[1]
                    self.window.module_status(event[1]); self.render(event[1])
        except queue.Empty: pass
        if not self.busy:
            self.poller.stop()
            if getattr(self.window,'maintenance',None):
                m=self.window.maintenance; m.refresh_modules()
                if not self.smoke and not self.health:
                    if self.window.current_page=='App Settings': m.opened()
                    QTimer.singleShot(0,m.tick)
    def checked(self):
        if self.health:
            self.render('Verifying updated installation')
            return
        if self.check_result is None:
            self.render('Update check unavailable — local functionality remains available')
            return
        app,remote,entries=self.check_result
        self.remote=remote; self.entries=entries
        if getattr(self.window,'maintenance',None):self.window.maintenance.connector.set_available(getattr(self.transport,'last_connector',None))
        if getattr(self.window,'maintenance',None): self.window.maintenance.refresh_modules()
        self.last_checked=time.time()
        try: save_json(rootpath(self.root,'check.json'),{'time':self.last_checked})
        except Exception: self.store.log.exception('UPDATE_CHECK_TIME_SAVE_FAILED')
        self.available=None
        if not self.manual and not self.smoke and self.window.settings.values['auto_updates']=='no':
            self.render('Automatic update checks disabled; required modules maintained')
            return
        try:
            plan=choose_updates(app,remote,entries)
            if plan['app'] or plan['changes']:
                key=bundle_key(plan)
                last=previous_result(self.root)
                failed=(last.get('bundle')==key or last.get('token')==key[:32]) and last.get('status') in ('failed','recovery-blocked','restored')
                self.available=plan
                self.window.module_status('Update held — manual retry available' if failed else 'Updates available')
                self.render('Previous version retained; manual retry available' if failed else 'Software updates available')
                if self.manual or (key not in self.notified and not failed):
                    self.notified.add(key)
                    if not self.smoke and not failed and self.window.settings.values['download_mode']=='auto': self.download()
                    else: self.offer()
                return
            self.render('All components are up to date')
            if self.manual: self.window.module_status('All components are up to date')
        except Exception as exc:
            self.store.log.warning('UPDATE_COMPATIBILITY_BLOCKED %s',exc)
            self.render('Compatible update unavailable — existing versions retained')
    def offer(self):
        if self.available:
            self.message('Software updates available',self.describe(self.available)+'\n\nDownload and verify now? Approved updates install automatically on the next normal startup, or you can restart when ready.','Download updates',self.download)
    def action(self):
        if self.staged: self.restart()
        elif self.available: self.offer()
    def download(self):
        if self.busy or not self.available or getattr(getattr(self.window,'maintenance',None),'busy',False): return False
        if not can_install(self.root):
            self.render('Updater requires the original portable Windows EXE filename')
            return False
        self.busy=True; self.done=False; self.error=None
        self.cancel=threading.Event(); plan=self.available
        def work():
            try:
                token=stage(self.root,plan,self.store,self.transport,self.cancel,
                    lambda msg,n,total:self.queue.put(('progress',msg,n,total)),smoke=self.smoke)
                self.queue.put(('staged',token))
            except Exception as exc:
                self.store.log.warning('UPDATE_STAGE_FAILED %s',exc)
                self.queue.put(('error','Download cancelled' if self.cancel.is_set() else 'Update download or staging failed — retry available'))
        self.worker=threading.Thread(target=work,name='Lite update staging',daemon=True)
        self.worker.start(); self.poller.start(); self.render('Downloading updates')
        return True
    def cancel_stage(self):
        if self.cancel:
            self.cancel.set()
    def restart(self):
        if self.busy or not self.staged or getattr(getattr(self.window,'maintenance',None),'busy',False): return False
        try:
            start_helper(self.root,self.staged['token'])
            self.window.close()
            return True
        except Exception as exc:
            self.store.log.exception('UPDATE_HELPER_START_FAILED')
            self.render('Unable to start installation — retry available')
            return False
    def close(self):
        self.schedule.stop(); self.poller.stop()
        if self.manager: self.manager.stop()
        if self.cancel: self.cancel.set()
        if self.worker: self.worker.join(timeout=8)
