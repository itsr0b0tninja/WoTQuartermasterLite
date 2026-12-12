"""Lite settings and on-demand maintenance, with one short-lived worker per operation."""
from __future__ import annotations
from datetime import datetime
import os
from pathlib import Path
import queue
import threading
import time
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QComboBox,QCheckBox,QMessageBox,QPlainTextEdit,QFileDialog)
from core.foundation import DEFAULTS,CATEGORIES,VERSION,setup_logging,log_paths,prune_logs
from core.modules import compatible,parse_json,read_limited,loadable,order,version
from core.maintenance import (backup_due,create_backup,inspect_backup,backup_path,stage_restore,
    restore_marker,storage,clear_cache,clear_redundant,recent_logs,export_logs,summary)
from core.updater import can_install,prepare_previous,start_helper,previous_plan,rootpath,pending

def make_settings(w,label,panel):
    page=QWidget(); outer=QVBoxLayout(page); outer.setContentsMargins(16,16,16,16)
    w.controls={}; w.setting_sections={}; w.maintenance_buttons=[]
    def section(title,key):
        frame,b=panel(title); outer.addWidget(frame); w.setting_sections[key]=b; return b
    def button(b,name,text):
        v=QPushButton(text); v.setObjectName(name); b.addWidget(v); setattr(w,name,v); return v
    def choice(b,key,name,opts):
        row=QHBoxLayout(); row.addWidget(label(name)); row.addStretch()
        control=QComboBox(); control.setObjectName(key)
        for title,value in opts: control.addItem(title,value)
        control.setCurrentIndex(control.findData(w.settings.values[key])); row.addWidget(control); b.addLayout(row)
        w.controls[key]=control
        control.currentIndexChanged.connect(lambda _index,k=key,c=control:save(w,k,c.currentData()))
    def flag(b,key,name):
        control=QCheckBox(name); control.setObjectName(key); control.setChecked(w.settings.values[key]=='yes')
        b.addWidget(control); w.controls[key]=control
        control.toggled.connect(lambda on,k=key:save(w,k,'yes' if on else 'no'))
    def reset(b,key):
        button(b,'reset_'+key,'Restore '+key+' defaults').clicked.connect(lambda:reset_category(w,key))
    b=section('Appearance and layout','appearance')
    choice(b,'advisor_side','Activity Advisor position',[('Left','left'),('Right','right')])
    flag(b,'restore_position','Restore window position'); flag(b,'restore_size','Restore window size'); flag(b,'restore_page','Restore last selected page'); reset(b,'appearance')
    b=section('Software updates','updates')
    b.addWidget(label('Application version: '+VERSION))
    flag(b,'auto_updates','Automatically check for updates')
    choice(b,'update_interval','Check interval',[(str(n)+' hours' if n!=168 else '7 days',str(n)) for n in (12,24,48,168)])
    choice(b,'download_mode','Download behaviour',[('Ask before downloading','ask'),('Download automatically','auto')])
    flag(b,'notify_success','Notify when updates install successfully')
    w.update_modules=label('Installed modules: —','muted'); b.addWidget(w.update_modules)
    w.update_checked=label('Last checked: Not yet checked','muted'); b.addWidget(w.update_checked)
    w.update_status=label('Ready','muted'); b.addWidget(w.update_status)
    w.update_details=label('','muted'); b.addWidget(w.update_details)
    button(b,'update_check','Check for updates')
    button(b,'update_action','Download updates').hide(); button(b,'update_cancel','Cancel download').hide(); reset(b,'updates')
    w.controls['update_interval'].setEnabled(w.settings.values['auto_updates']=='yes')
    b=section('Installed modules','modules')
    w.module_details=label('Module information not yet available','muted'); b.addWidget(w.module_details)
    w.module_select=QComboBox(); b.addWidget(w.module_select)
    for name,title in [('verify_module','Verify selected module'),('verify_all','Verify all modules'),('repair_module','Repair selected module'),('repair_all','Repair affected modules')]:
        w.maintenance_buttons.append(button(b,name,title))
    b=section('Diagnostics and logs','logs')
    choice(b,'log_level','Logging level',[(n,n) for n in ('Minimal','Normal','Debug')])
    choice(b,'log_days','Log retention',[(str(n)+' days',str(n)) for n in (3,7,14,30)])
    choice(b,'log_limit','Maximum combined log storage',[(str(n)+' MB',str(n)) for n in (5,10,25,50)])
    reset(b,'logs')
    for name,title in [('view_logs','View recent logs'),('open_logs','Open logs folder'),('copy_diag','Copy diagnostics'),('export_logs','Export logs (TXT)'),('clear_logs','Clear historical logs')]:
        w.maintenance_buttons.append(button(b,name,title))
    w.diagnostic_details=label('Refresh diagnostics to measure this installation','muted'); b.addWidget(w.diagnostic_details)
    w.maintenance_buttons.append(button(b,'refresh_diag','Refresh diagnostics'))
    w.log_view=QPlainTextEdit(); w.log_view.setReadOnly(True); w.log_view.setMaximumBlockCount(250); w.log_view.setMinimumHeight(160); w.log_view.hide(); b.addWidget(w.log_view)
    b=section('Local storage and recovery','storage')
    w.storage_details=label('Refresh to calculate disk usage','muted'); b.addWidget(w.storage_details)
    w.backup_details=label('Latest verified backup: checking…','muted'); b.addWidget(w.backup_details)
    b.addWidget(label('One verified settings/preferences backup every 24 hours. No historical backup collection.','muted'))
    for name,title in [('open_root','Open installation folder'),('refresh_storage','Refresh storage information'),('clean_cache','Clear temporary cache'),('clean_updates','Remove redundant update files'),('backup_now','Replace rolling backup now'),('restore_backup','Restore latest backup'),('rollback_previous','Restore previous software version')]:
        w.maintenance_buttons.append(button(b,name,title))
    outer.addStretch()
    return page

def save(w,key,value):
    try:
        if not w.settings.save(**{key:value}): raise ValueError('Settings unavailable')
        apply(w,key)
    except Exception:
        w.logger.exception('SETTINGS_SAVE_FAILED')
        sync(w)
        QMessageBox.warning(w,'Settings','Unable to save settings. See the local log.')
def apply(w,key):
    if key=='advisor_side': w.apply_advisor_layout()
    if key=='auto_updates': w.controls['update_interval'].setEnabled(w.settings.values[key]=='yes')
    if key in CATEGORIES['logs']: setup_logging(w.settings.path.parent)
def sync(w):
    for k,c in w.controls.items():
        c.blockSignals(True)
        if isinstance(c,QCheckBox): c.setChecked(w.settings.values[k]=='yes')
        else: c.setCurrentIndex(c.findData(w.settings.values[k]))
        c.blockSignals(False)
    w.controls['update_interval'].setEnabled(w.settings.values['auto_updates']=='yes')
def reset_category(w,category):
    try:
        if not w.settings.reset(category): raise ValueError('Settings unavailable')
        sync(w)
        for k in CATEGORIES[category]: apply(w,k)
    except Exception:
        w.logger.exception('SETTINGS_RESET_FAILED')
        QMessageBox.warning(w,'Settings','Unable to restore category defaults.')

def metrics():
    # On-demand sample of the application process, excluding unrelated system processes.
    import ctypes
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
    ram='Unavailable'
    if os.name=='nt':
        try:
            k=ctypes.WinDLL('kernel32'); k.GetCurrentProcess.restype=wintypes.HANDLE
            p=ctypes.WinDLL('psapi'); p.GetProcessMemoryInfo.argtypes=(wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD); p.GetProcessMemoryInfo.restype=wintypes.BOOL
            c=Counters(); c.cb=ctypes.sizeof(c)
            if p.GetProcessMemoryInfo(k.GetCurrentProcess(),ctypes.byref(c),c.cb): ram=f'{c.WorkingSetSize/1024**2:.1f} MiB'
        except Exception: pass
    wall=time.monotonic(); cpu=time.process_time(); time.sleep(.15)
    percent=(time.process_time()-cpu)/(time.monotonic()-wall)*100/max(1,os.cpu_count() or 1)
    return f'Application RAM: {ram}\nApplication CPU (sample): {percent:.1f}%'

class Maintenance:
    def __init__(self,w,store,runtime,updates,smoke=False):
        self.w=w; self.store=store; self.runtime=runtime; self.updates=updates; self.root=store.root
        self.busy=False; self.thread=None; self.events=queue.Queue(); self.integrity={}; self.next_backup=0
        self.poller=QTimer(w); self.poller.setInterval(100); self.poller.timeout.connect(self.poll)
        self.schedule=QTimer(w); self.schedule.setInterval(60000); self.schedule.timeout.connect(self.tick)
        self.opened_once=False; self.smoke=smoke
        for name,fn in [('verify_module',lambda:self.verify(False)),('verify_all',lambda:self.verify(True)),('repair_module',lambda:self.repair(False)),('repair_all',lambda:self.repair(True)),
            ('view_logs',self.view_logs),('open_logs',lambda:os.startfile(self.root/'logs')),('copy_diag',self.copy_diag),('refresh_diag',lambda:self.diagnostics(False)),('export_logs',self.export),('clear_logs',self.clear_logs),
            ('open_root',lambda:os.startfile(self.root)),('refresh_storage',self.refresh),('clean_cache',lambda:self.clean(False)),('clean_updates',lambda:self.clean(True)),
            ('backup_now',lambda:self.backup(True)),('restore_backup',self.restore),('rollback_previous',self.rollback)]:
            getattr(w,name).clicked.connect(fn)
        self.refresh_modules()
        if not smoke: self.start_schedule()
    def start_schedule(self):
        self.smoke=False; self.schedule.start(); QTimer.singleShot(500,self.tick)
    def tick(self):
        if self.busy or self.updates.busy or self.updates.staged or self.updates.health or restore_marker(self.root).exists(): return
        if time.time()>=self.next_backup: self.backup(False)
    def start(self,label,job,done=None,allow_staged=False):
        if self.busy or self.updates.busy or self.updates.health or (self.updates.staged and not allow_staged):
            self.w.module_status('Maintenance unavailable during another operation'); return False
        self.busy=True
        for b in self.w.maintenance_buttons: b.setEnabled(False)
        self.updates.render()
        self.w.module_status(label)
        self.store.log.debug('MAINTENANCE_START %s',label)
        def work():
            try: self.events.put((True,job(),done))
            except Exception as e:
                self.store.log.exception('MAINTENANCE_FAILED %s',label)
                self.events.put((False,str(e),None))
        self.thread=threading.Thread(target=work,daemon=True,name='Lite maintenance')
        self.thread.start(); self.poller.start(); return True
    def poll(self):
        try: ok,value,done=self.events.get_nowait()
        except queue.Empty: return
        self.thread.join(); self.thread=None; self.busy=False; self.poller.stop()
        for b in self.w.maintenance_buttons: b.setEnabled(True)
        self.updates.render()
        if not ok:
            self.w.module_status('Maintenance failed — see local log')
            self.next_backup=max(self.next_backup,time.time()+300)
            if not self.smoke: QMessageBox.warning(self.w,'Maintenance','Operation failed. Existing data retained where possible. See the local log.')
        else:
            self.w.module_status('Maintenance complete')
            if done: done(value)
        self.refresh_modules()
    def close(self):
        self.schedule.stop(); self.poller.stop()
        if self.thread: self.thread.join(timeout=8)
    def opened(self):
        self.refresh_modules()
        if not self.opened_once and not self.updates.busy and not self.busy and not self.updates.health and not self.smoke:
            self.opened_once=True
            QTimer.singleShot(0,self.refresh)
    def entries(self):
        return self.updates.remote|self.updates.entries|self.runtime.loaded
    def refresh_modules(self):
        w=self.w; entries=self.entries(); selected=w.module_select.currentData()
        w.module_select.clear()
        lines=[]
        for mid,e in sorted(entries.items()):
            active=self.runtime.loaded.get(mid); available=self.updates.remote.get(mid)
            status=self.integrity.get(mid,'Failed' if mid in self.runtime.failed else 'Loaded' if active else 'Verified locally' if mid in self.updates.entries else 'Missing')
            if not compatible(e): status='Incompatible'
            if active and available and available['version']!=active['version'] and compatible(available):
                status+=' · available '+available['version']
            deps=', '.join(d['id']+' '+d['min_version'] for d in e['dependencies']) or 'None'
            lines.append(f"{e['name']} — {status}\nInstalled: {(active or self.updates.entries.get(mid,{})).get('version','—')} | Available: {(available or {}).get('version','—')} | API {e['module_api']} | Dependencies: {deps} | "+('Required' if e['required'] else 'Official'))
            w.module_select.addItem(e['name'],mid)
        if selected is not None and w.module_select.findData(selected)>=0: w.module_select.setCurrentIndex(w.module_select.findData(selected))
        w.module_details.setText('\n\n'.join(lines) or 'No modules detected')
    def selected(self,all):
        entries=self.entries()
        return entries if all else {k:v for k,v in entries.items() if k==self.w.module_select.currentData()}
    def verify(self,all):
        entries=self.selected(all)
        def job():
            states={}
            for mid,e in entries.items():
                try: self.store.verify(parse_json(read_limited(self.store.trust_path(e)))); states[mid]='Verified'
                except Exception: states[mid]='Damaged or missing'
            return states
        self.start('Verifying modules',job,lambda states:self.integrity.update(states))
    def repair(self,all):
        entries=self.selected(all)
        if not entries: return
        if not self.confirm('Repair modules','Reinstall official compatible module files? Saved preferences are retained. Restart may be required.'): return
        def job():
            remote=self.updates.transport.manifest(); installed=self.store.installed()
            repaired=[]
            candidates=remote|installed|entries
            for mid in order(candidates):
                if mid not in entries: continue
                e=entries[mid]
                if all:
                    try:
                        self.store.verify(parse_json(read_limited(self.store.trust_path(e))))
                        if mid not in self.runtime.failed: continue
                    except Exception: pass
                target=e  # Repair the selected official version; upgrades remain updater transactions.
                if not compatible(target): raise ValueError('Incompatible repair')
                if any(d['id'] not in installed or version(installed[d['id']]['version'])<version(d['min_version']) for d in target['dependencies']): raise ValueError('Required dependency missing')
                self.store.install(target,self.updates.transport,threading.Event(),lambda *a:None)
                installed[mid]=target; repaired.append(mid)
            self.store.write_registry(installed)
            return installed,repaired
        def done(result):
            installed,repaired=result; self.updates.entries=installed
            for mid in repaired: self.integrity[mid]='Verified — restart if previously loaded'
            self.w.module_status('Module repair complete; reopen Lite to reload affected modules.')
        self.start('Repairing official modules',job,done)
    def confirm(self,title,text):
        return QMessageBox.question(self.w,title,text,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes
    def view_logs(self):
        def done(text): self.w.log_view.setPlainText(text); self.w.log_view.show()
        self.start('Reading recent logs',lambda:recent_logs(self.root),done,True)
    def copy_diag(self): self.diagnostics(True)
    def diagnostics(self,copy):
        loaded=dict(self.runtime.loaded); failed=tuple(self.runtime.failed); status=self.w.update_status.text()
        def done(text):
            self.w.diagnostic_details.setText(text)
            if copy: QApplication.clipboard().setText(text); self.w.module_status('Diagnostic summary copied')
        self.start('Preparing diagnostics',lambda:summary(self.root,loaded,failed,status)+'\n'+metrics(),done,True)
    def export(self):
        path,_=QFileDialog.getSaveFileName(self.w,'Export sanitized logs','quartermaster-logs.txt','Text files (*.txt)')
        if not path: return
        p=Path(path)
        if p.suffix.lower()!='.txt': p=p.with_suffix('.txt')
        if p.resolve().is_relative_to(self.root.resolve()):
            QMessageBox.warning(self.w,'Export logs','Choose a location outside the installation folder.'); return
        self.start('Exporting logs',lambda:export_logs(self.root,p),allow_staged=True)
    def clear_logs(self):
        if not self.confirm('Clear historical logs','Delete existing local log contents?'): return
        def job():
            for h in tuple(self.store.log.handlers): self.store.log.removeHandler(h); h.close()
            for p in log_paths(self.root): p.unlink(missing_ok=True)
            setup_logging(self.root)
        self.start('Clearing logs',job,lambda _:self.w.log_view.clear(),True)
    def refresh(self):
        loaded=dict(self.runtime.loaded); failed=tuple(self.runtime.failed); status=self.w.update_status.text()
        def job():
            try: meta,_=inspect_backup(backup_path(self.root))
            except Exception: meta=None
            return storage(self.root),meta,summary(self.root,loaded,failed,status)+'\n'+metrics()
        def done(result):
            sizes,meta,diag=result; self.w.diagnostic_details.setText(diag)
            self.w.storage_details.setText(f"Total: {sum(sizes.values())/1024**2:.2f} MiB\n"+'\n'.join(f'{k}: {v/1024**2:.2f} MiB' for k,v in sizes.items()))
            self.show_backup(meta)
        self.start('Measuring local storage',job,done,True)
    def show_backup(self,meta):
        self.w.backup_details.setText('Latest verified backup: '+datetime.fromtimestamp(meta['created']).strftime('%d/%m/%Y %H:%M') if meta else 'No verified backup available')
    def clean(self,updates):
        if not self.confirm('Storage maintenance','Remove redundant update files?' if updates else 'Remove temporary module cache?'): return
        self.start('Cleaning replaceable files',lambda:(clear_redundant if updates else clear_cache)(self.root),lambda _:self.refresh())
    def backup(self,manual):
        if manual and not self.confirm('Replace rolling backup','Replace the current backup with a verified snapshot of current settings and module preferences?'): return
        def job():
            if manual or backup_due(self.root):
                setup_logging(self.root)
                return create_backup(self.root)
            return inspect_backup(backup_path(self.root))[0]
        def done(meta):
            self.next_backup=meta['created']+86400; self.show_backup(meta)
            self.store.log.info('BACKUP_VERIFIED')
        self.start('Checking rolling backup',job,done)
    def restore(self):
        if not self.confirm('Restore backup','Restore the latest settings and module preferences on the next startup? Lite will close.'): return
        def done(_): self.w.close()
        self.start('Validating backup for restore',lambda:stage_restore(self.root),done)
    def rollback(self):
        if not can_install(self.root): return
        if not self.confirm('Previous software version','Restore the immediately previous verified compatible update group? Lite will restart. User preferences will be preserved.'): return
        def done(plan):
            try: start_helper(self.root,plan['token']); self.w.close()
            except Exception:
                self.store.log.exception('UPDATE_MANUAL_RECOVERY_START_FAILED')
                self.w.module_status('Recovery staged — reopen Lite to retry')
        self.start('Validating previous software',lambda:prepare_previous(self.root,self.store),done)

def smoke_settings(w):
    """Compiled baseline smoke exercises real preference controls and reset."""
    w.navigate('App Settings')
    original=w.settings.values.copy()
    c=w.controls['advisor_side']; c.setCurrentIndex(c.findData('right'))
    assert w.advisor_row.itemAt(0).widget() is w.stats_panel
    c.setCurrentIndex(c.findData('left'))
    assert w.advisor_row.itemAt(0).widget() is w.advisor_panel
    assert w.settings.save(**original)
    sync(w); w.apply_advisor_layout()
    w.logger.info('SETTINGS_SMOKE_READY')


def compiled_maintenance_smoke(w,store,runtime,updates,mode):
    """Exercise actual packaged settings, repair, backup and prior-version helper."""
    root=store.root
    if mode=='rollback':
        plan=prepare_previous(root,store)
        assert plan['new_app']==VERSION
        start_helper(root,plan['token'])
        return
    smoke_settings(w)
    assert w.controls['log_level'].currentData()=='Minimal'
    c=w.controls['log_level']; c.setCurrentIndex(c.findData('Normal'))
    assert w.settings.values['log_level']=='Normal'
    w.logger.info('MAINTENANCE_NORMAL_TEST')
    assert 'MAINTENANCE_NORMAL_TEST' in recent_logs(root)
    w.reset_logs.click(); assert w.settings.values['log_level']=='Minimal'
    e=runtime.loaded['dummy']
    assert runtime.call('dummy','double',21)==42
    assert store.verify(parse_json(read_limited(store.trust_path(e))))==e
    target=store.location(e)/'main.py'; target.write_text('damaged',encoding='utf-8')
    try: store.verify(parse_json(read_limited(store.trust_path(e))))
    except ValueError: pass
    else: raise AssertionError('Damaged module passed verification')
    store.install(e,updates.transport,threading.Event(),lambda *a:None)
    assert store.verify(parse_json(read_limited(store.trust_path(e))))==e
    assert store.pref('dummy')['operations']==7
    w.settings.save(advisor_side='right'); w.apply_advisor_layout()
    meta=create_backup(root); assert inspect_backup(backup_path(root))[0]==meta
    assert not backup_due(root)
    assert len(list((root/'backups').glob('*.qbackup')))==1
    w.settings.save(advisor_side='left')
    store.set_pref('dummy','operations',99)
    stage_restore(root)
    scratch=root/'cache'/'module-smoke'; scratch.mkdir(); (scratch/'scratch').write_text('tmp')
    clear_cache(root); assert not scratch.exists()
    assert storage(root)['application']>0
    out=root/'cache'/'smoke-log.txt'; export_logs(root,out); assert 'MAINTENANCE_NORMAL_TEST' in out.read_text(encoding='utf-8')
    out.unlink()
    assert 'Application RAM:' in metrics()
