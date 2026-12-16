"""Lite settings and on-demand maintenance, with one short-lived worker per operation."""
from __future__ import annotations
from datetime import datetime
import os
from pathlib import Path
import queue
import threading
import time
from PySide6.QtCore import QTimer, Qt, QEvent
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QComboBox,QCheckBox,QMessageBox,QPlainTextEdit,QFileDialog,QStackedWidget,QScrollArea,QButtonGroup,QSizePolicy,QGridLayout,QLayout)
from core.foundation import DEFAULTS,CATEGORIES,VERSION,setup_logging,log_paths,prune_logs
from core.modules import compatible,parse_json,read_limited,loadable,order,version
from core.maintenance import (backup_due,create_backup,inspect_backup,backup_path,stage_restore,
    restore_marker,storage,clear_cache,clear_redundant,recent_logs,export_logs,summary)
from core.updater import can_install,prepare_previous,start_helper,previous_plan,rootpath,pending
from core.database import Database,description,version as db_version
from ui.connector import ConnectorController

CATEGORIES_UI=(('appearance','Appearance'),('updates','Updates'),('modules','Modules'),
    ('database','Database'),('connector','Connector'),('diagnostics','Diagnostics'),('logs','Logging'),('storage','Storage'),('recovery','Backup & recovery'))

class ResponsivePanels(QWidget):
    def __init__(self):
        super().__init__(); self.grid=QGridLayout(self); self.grid.setContentsMargins(0,0,0,0); self.grid.setSpacing(12); self.grid.setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)
        self.panels=[]; self.columns=0; self.pending_layout=False; self.layout_width=None
        self.installEventFilter(self)
    def add(self,frame):
        self.panels.append(frame); frame.installEventFilter(self); self.arrange(); self.reflow_later()
    def arrange(self,width=None):
        columns=2 if (self.width() if width is None else width)>=850 and len(self.panels)>1 else 1
        if width is not None: self.layout_width=width
        if columns==self.columns and self.grid.count()==len(self.panels): self.reflow_later(); return
        while self.grid.count(): self.grid.takeAt(0)
        self.columns=columns
        for i,frame in enumerate(self.panels): self.grid.addWidget(frame,i//columns,i%columns,Qt.AlignmentFlag.AlignTop)
        self.grid.setColumnStretch(0,1); self.grid.setColumnStretch(1,1 if columns==2 else 0)
        self.reflow_later()
    def reflow_later(self):
        if not self.pending_layout:
            self.pending_layout=True; QTimer.singleShot(0,self.reflow)
    def reflow(self):
        self.pending_layout=False
        width=max(1,self.layout_width or self.width())
        rows={}
        for i,frame in enumerate(self.panels):
            layout=frame.layout()
            avail=max(1,(width-(self.columns-1)*self.grid.spacing())//max(1,self.columns))
            h=max(layout.minimumSize().height(),layout.totalHeightForWidth(avail),layout.sizeHint().height())
            if frame.minimumHeight()!=h: frame.setMinimumHeight(h)
            rows[i//max(1,self.columns)]=max(rows.get(i//max(1,self.columns),0),h)
        total=sum(rows.values())+max(0,len(rows)-1)*self.grid.spacing()
        if self.minimumHeight()!=total:self.setMinimumHeight(total)
    def eventFilter(self,obj,event):
        if event.type()==QEvent.Type.Resize:
            if obj not in self.panels and obj is not self: self.arrange(event.size().width())
            else:self.reflow_later()
        elif event.type() in (QEvent.Type.LayoutRequest,QEvent.Type.Show): self.reflow_later()
        return super().eventFilter(obj,event)

def make_settings(w,label,panel):
    page=QWidget(); outer=QHBoxLayout(page); outer.setContentsMargins(16,16,16,16); outer.setSpacing(14)
    w.controls={}; w.setting_sections={}; w.maintenance_buttons=[]; w.settings_pages={}; w.settings_nav={}
    sidebar=QWidget(); sidebar.setFixedWidth(190); side=QVBoxLayout(sidebar); side.setContentsMargins(0,0,0,0); side.setSpacing(6)
    side.addWidget(label('App Settings','heading')); group=QButtonGroup(page); group.setExclusive(True)
    stack=QStackedWidget(); w.settings_stack=stack; outer.addWidget(sidebar); outer.addWidget(stack,1)
    for key,title in CATEGORIES_UI:
        nav=QPushButton(title); nav.setCheckable(True); nav.setStyleSheet('text-align:left; padding:10px;')
        group.addButton(nav); side.addWidget(nav); w.settings_nav[key]=nav
        content=QWidget(); layout=QVBoxLayout(content); layout.setContentsMargins(0,0,0,0); layout.setSpacing(12)
        layout.addWidget(label(title,'heading')); panels=ResponsivePanels(); layout.addWidget(panels); layout.addStretch()
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(content); scroll.viewport().installEventFilter(panels); stack.addWidget(scroll)
        w.settings_pages[key]=(scroll,panels)
        nav.clicked.connect(lambda checked=False,k=key: w.select_settings(k))
    side.addStretch()
    def select(key):
        w.settings_category=key; stack.setCurrentWidget(w.settings_pages[key][0]); w.settings_nav[key].setChecked(True)
        if getattr(w,'maintenance',None): w.maintenance.opened()
    w.select_settings=select
    def section(title,key):
        frame,b=panel(title); frame.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Minimum)
        w.settings_pages[key][1].add(frame); w.setting_sections.setdefault(key,b); return b
    def button(b,name,text):
        v=QPushButton(text); v.setObjectName(name); v.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)
        b.addWidget(v); setattr(w,name,v); return v
    def actions(b,items,maintenance=False):
        # Compact controls in small rows; no forced full-width buttons.
        for i in range(0,len(items),2):
            row=QHBoxLayout(); row.setSpacing(8)
            for name,title in items[i:i+2]:
                v=QPushButton(title); v.setObjectName(name); row.addWidget(v); setattr(w,name,v)
                if maintenance: w.maintenance_buttons.append(v)
            row.addStretch(); b.addLayout(row)
    def choice(b,key,name,opts):
        b.addWidget(label(name,'muted'))
        control=QComboBox(); control.setObjectName(key)
        for title,value in opts: control.addItem(title,value)
        control.setCurrentIndex(control.findData(w.settings.values[key])); b.addWidget(control)
        w.controls[key]=control
        control.currentIndexChanged.connect(lambda _index,k=key,c=control:save(w,k,c.currentData()))
    def flag(b,key,name):
        control=QCheckBox(name); control.setObjectName(key); control.setChecked(w.settings.values[key]=='yes')
        b.addWidget(control); w.controls[key]=control
        control.toggled.connect(lambda on,k=key:save(w,k,'yes' if on else 'no'))
    def reset(b,key):
        actions(b,[('reset_'+key,'Restore defaults')]); getattr(w,'reset_'+key).clicked.connect(lambda:reset_category(w,key))
    b=section('Advisor layout','appearance')
    choice(b,'advisor_side','Activity Advisor position',[('Left','left'),('Right','right')])
    b.addWidget(label('The session and last-match panels occupy the opposite side.','muted'))
    b=section('Window behaviour','appearance')
    flag(b,'restore_position','Restore window position'); flag(b,'restore_size','Restore window size'); flag(b,'restore_page','Restore last selected page'); reset(b,'appearance')
    b=section('Software status','updates')
    b.addWidget(label('Application version: '+VERSION))
    w.update_modules=label('Installed modules: —','muted'); b.addWidget(w.update_modules)
    w.update_checked=label('Last checked: Not yet checked','muted'); b.addWidget(w.update_checked)
    w.update_status=label('Ready','muted'); b.addWidget(w.update_status)
    w.update_details=label('','muted'); b.addWidget(w.update_details)
    actions(b,[('update_check','Check for updates'),('update_action','Download updates'),('update_cancel','Cancel download')])
    w.update_action.hide(); w.update_cancel.hide()
    b=section('Update preferences','updates')
    flag(b,'auto_updates','Automatically check for updates')
    choice(b,'update_interval','Check interval',[(str(n)+' hours' if n!=168 else '7 days',str(n)) for n in (12,24,48,168)])
    choice(b,'download_mode','Download behaviour',[('Ask before downloading','ask'),('Download automatically','auto')])
    flag(b,'notify_success','Notify when updates install successfully'); reset(b,'updates')
    w.controls['update_interval'].setEnabled(w.settings.values['auto_updates']=='yes')
    b=section('Installed modules','modules')
    w.module_details=label('Module information not yet available','muted'); b.addWidget(w.module_details)
    b=section('Module maintenance','modules')
    w.module_select=QComboBox(); b.addWidget(w.module_select)
    actions(b,[('verify_module','Verify selected'),('repair_module','Repair selected'),('verify_all','Verify all'),('repair_all','Repair affected')],True)
    b=section('Shared game database','database')
    w.database_details=label('Database not yet checked','muted'); b.addWidget(w.database_details)
    w.database_notice=label('Lite downloads the same verified database as Full. It does not scan game files.','muted'); b.addWidget(w.database_notice)
    b=section('Database maintenance','database')
    actions(b,[('db_check','Check for updates'),('db_update','Install update'),('db_verify','Verify database'),('db_repair','Repair database'),('db_rollback','Restore previous')],True)
    b.addWidget(label('Keep the current and one previous verified package. No restart required for database updates.','muted'))
    b=section('World of Tanks installation','connector')
    w.connector_location=label('Game folder not yet detected','muted'); b.addWidget(w.connector_location)
    w.connector_region=QComboBox()
    for region in ('eu','na','asia'):w.connector_region.addItem(region.upper(),region)
    b.addWidget(label('Account region','muted'));b.addWidget(w.connector_region)
    actions(b,[('connector_select','Choose game folder'),('connector_detect','Detect game')],True)
    b.addWidget(label('Full and Master Collector use separate mods and configuration files. Only Lite-owned files are changed.','muted'))
    b=section('Connector status and maintenance','connector')
    w.connector_details=label('Not yet checked','muted');w.connector_details.setTextFormat(Qt.TextFormat.PlainText); b.addWidget(w.connector_details)
    actions(b,[('connector_check','Check for updates'),('connector_install','Install / update'),('connector_verify','Verify'),('connector_repair','Repair'),('connector_remove','Uninstall'),('connector_previous','Restore previous')],True)
    b.addWidget(label('Close World of Tanks before changing the Connector. Account and owned vehicles are read only in the garage.','muted'))
    b=section('System information','diagnostics')
    w.diagnostic_details=label('Refresh diagnostics to measure this installation','muted'); b.addWidget(w.diagnostic_details)
    actions(b,[('refresh_diag','Refresh'),('copy_diag','Copy diagnostics')],True)
    b=section('Recent warnings and errors','diagnostics')
    w.diagnostic_errors=label('No diagnostic sample yet','muted'); b.addWidget(w.diagnostic_errors)
    b=section('Log preferences','logs')
    choice(b,'log_level','Logging level',[(n,n) for n in ('Minimal','Normal','Debug')])
    choice(b,'log_days','Log retention',[(str(n)+' days',str(n)) for n in (3,7,14,30)])
    choice(b,'log_limit','Maximum combined log storage',[(str(n)+' MB',str(n)) for n in (5,10,25,50)])
    reset(b,'logs')
    b=section('Local logs','logs')
    w.log_view=QPlainTextEdit(); w.log_view.setReadOnly(True); w.log_view.setMaximumBlockCount(250); w.log_view.setMinimumHeight(180); w.log_view.hide(); b.addWidget(w.log_view)
    actions(b,[('view_logs','View / refresh'),('open_logs','Open folder'),('export_logs','Export TXT'),('clear_logs','Clear logs')],True)
    b=section('Disk usage','storage')
    w.storage_details=label('Refresh to calculate disk usage','muted'); b.addWidget(w.storage_details)
    actions(b,[('refresh_storage','Refresh'),('open_root','Open folder')],True)
    b=section('Storage maintenance','storage')
    b.addWidget(label('Only replaceable cache and verified redundant update files are removed.','muted'))
    actions(b,[('clean_cache','Clear cache'),('clean_updates','Clean updates')],True)
    b=section('User data backup','recovery')
    w.backup_details=label('Latest verified backup: checking…','muted'); b.addWidget(w.backup_details)
    b.addWidget(label('One verified settings, preferences, account profiles and saved garages backup every 24 hours. No historical backup collection.','muted'))
    actions(b,[('backup_now','Replace backup now'),('restore_backup','Restore backup')],True)
    b=section('Software recovery','recovery')
    b.addWidget(label('Restore only the immediately previous verified working software version. Your preferences are retained.','muted'))
    actions(b,[('rollback_previous','Restore previous version')],True)
    select('appearance')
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
        self.database=Database(self.root); w.database=self.database
        self.db_next=0;self.db_events=queue.Queue();self.db_offer=None
        for n,fn in [('db_check',lambda:self.check_db(True)),('db_update',self.install_db),('db_verify',self.verify_db),('db_repair',self.repair_db),('db_rollback',self.rollback_db)]:getattr(w,n).clicked.connect(fn)
        self.render_db()
        self.connector=ConnectorController(w,self,smoke)
        for name,fn in [('verify_module',lambda:self.verify(False)),('verify_all',lambda:self.verify(True)),('repair_module',lambda:self.repair(False)),('repair_all',lambda:self.repair(True)),
            ('view_logs',self.view_logs),('open_logs',lambda:os.startfile(self.root/'logs')),('copy_diag',self.copy_diag),('refresh_diag',lambda:self.diagnostics(False)),('export_logs',self.export),('clear_logs',self.clear_logs),
            ('open_root',lambda:os.startfile(self.root)),('refresh_storage',self.refresh),('clean_cache',lambda:self.clean(False)),('clean_updates',lambda:self.clean(True)),
            ('backup_now',lambda:self.backup(True)),('restore_backup',self.restore),('rollback_previous',self.rollback)]:
            getattr(w,name).clicked.connect(fn)
        self.refresh_modules()
        if not smoke: self.start_schedule()
    def start_schedule(self):
        self.smoke=False; self.schedule.start(); self.connector.start(); QTimer.singleShot(500,self.tick)
    def tick(self):
        if self.busy or self.updates.busy or self.updates.health or restore_marker(self.root).exists(): return
        if time.time()>=self.db_next and (self.db_next==0 or self.w.settings.values['auto_updates']=='yes'):
            if self.check_db(False):return
        if not self.updates.staged and time.time()>=self.next_backup:self.backup(False)
    def render_db(self):
        self.w.database_details.setText(self.database.status())
        self.w.db_update.setText('Install '+description(self.db_offer) if self.db_offer else 'Install update')
        self.w.db_update.setEnabled(bool(self.db_offer) and not self.busy)
    def db_progress(self,n,t):
        if self.db_events.empty() or n==t:self.db_events.put(('Downloading shared database',n,t))
    def connector_progress(self,n,t):
        if self.db_events.empty() or n==t:self.db_events.put(('Downloading Connector Lite',n,t))
    def db_job(self,label,job):
        def execute():
            try:return True,job()
            except Exception:
                self.store.log.exception('DATABASE_OPERATION_FAILED')
                return False,None
        def done(result):
            ok,_=result;d=self.database
            self.db_offer=d.remote if d.active and d.remote and db_version(d.remote)>db_version(d.active) else None
            self.render_db()
            self.w.module_status(d.note if ok else 'Database operation failed — previous verified data retained where available')
            if ok:self.store.log.info('DATABASE_STATUS %s',d.note)
        return self.start(label,execute,done,True)
    def check_db(self,manual):
        if not manual and self.smoke:return False
        self.db_next=time.time()+int(self.w.settings.values['update_interval'])*3600
        auto=self.w.settings.values['download_mode']=='auto'
        def job():
            # Disabling scheduled update checks still permits first installation
            # and local verification; do not contact GitHub for a valid offline copy.
            if not manual and self.w.settings.values['auto_updates']!='yes' and self.database.load():return self.database.status()
            return self.database.check(self.db_progress,auto)
        return self.db_job('Checking shared database',job)
    def install_db(self):
        if not self.db_offer:return
        target=self.db_offer
        if not self.confirm('Database update','Download and install '+description(target)+'? Current verified data will be retained for recovery.'):return
        self.db_job('Downloading shared database',lambda:self.database.install(target,self.db_progress))
    def verify_db(self):
        self.db_job('Verifying database sections',self.database.verify_current)
    def repair_db(self):
        if self.confirm('Repair database','Re-download the official database if required?'):self.db_job('Repairing shared database',lambda:self.database.repair(self.db_progress))
    def rollback_db(self):
        if self.confirm('Restore previous database','Use the previous verified database?'):self.db_job('Restoring previous database',self.database.rollback)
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
        while not self.db_events.empty():
            try:label,n,t=self.db_events.get_nowait();self.w.module_status(label,n,t)
            except queue.Empty:break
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
        self.refresh_modules();self.render_db();self.connector.refresh()
    def close(self):
        self.schedule.stop(); self.poller.stop(); self.connector.close()
        if self.thread: self.thread.join(timeout=8)
    def opened(self):
        self.refresh_modules()
        if self.updates.busy or self.busy or self.updates.health or self.smoke: return
        key=self.w.settings_category
        if key=='database':self.render_db()
        if key=='connector':self.connector.refresh();self.connector.poll()
        if key=='diagnostics': QTimer.singleShot(0,lambda:self.diagnostics(False) if self.w.settings_category=='diagnostics' else None)
        elif key in ('storage','recovery'): QTimer.singleShot(0,self.refresh)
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
            self.show_diagnostics(text)
            if copy: QApplication.clipboard().setText(text); self.w.module_status('Diagnostic summary copied')
        self.start('Preparing diagnostics',lambda:summary(self.root,loaded,failed,status,self.database.status(),self.connector.core.diagnostic())+'\n'+metrics(),done,True)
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
            return storage(self.root),meta,summary(self.root,loaded,failed,status,self.database.status(),self.connector.core.diagnostic())+'\n'+metrics()
        def done(result):
            sizes,meta,diag=result; self.show_diagnostics(diag)
            self.w.storage_details.setText(f"Total: {sum(sizes.values())/1024**2:.2f} MiB\n"+'\n'.join(f'{k}: {v/1024**2:.2f} MiB' for k,v in sizes.items()))
            self.show_backup(meta)
        self.start('Measuring local storage',job,done,True)
    def show_diagnostics(self,text):
        head,_,errors=text.partition('Recent warnings/errors:')
        # Resource samples belong to system information, not the error panel.
        if 'Application RAM:' in errors:
            errors,sep,metrics=errors.partition('Application RAM:')
            head=head.rstrip()+'\n'+sep+metrics
        self.w.diagnostic_details.setText(head.strip())
        self.w.diagnostic_errors.setText(errors.strip() or 'No recent warnings or errors')
    def show_backup(self,meta):
        self.w.backup_details.setText('Latest verified backup: '+datetime.fromtimestamp(meta['created']).strftime('%d/%m/%Y %H:%M') if meta else 'No verified backup available')
    def clean(self,updates):
        if not self.confirm('Storage maintenance','Remove redundant update files?' if updates else 'Remove temporary module cache?'): return
        def done(value):
            if updates:
                removed,skipped=value
                if skipped: self.store.log.warning('UPDATE_CLEANUP_SKIPPED %s unverified transaction(s)',skipped)
                self.w.module_status(f'Cleanup complete: {removed} removed, {skipped} unverified retained')
            else: self.w.module_status('Cache cleanup complete')
        self.start('Cleaning replaceable files',lambda:(clear_redundant if updates else clear_cache)(self.root),done)
    def backup(self,manual):
        if manual and not self.confirm('Replace rolling backup','Replace the current backup with a verified snapshot of current settings, module preferences, account profiles and saved garages?'): return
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
        if not self.confirm('Restore backup','Restore the latest settings, module preferences, account profiles and saved garages on the next startup? Lite will close.'): return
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
    for key,title in CATEGORIES_UI:
        w.settings_nav[key].click(); assert w.settings_stack.currentWidget() is w.settings_pages[key][0]
    w.select_settings('appearance')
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
    if mode in ('rollback','rollback-normal'):
        plan=prepare_previous(root,store,normal=(mode=='rollback-normal'))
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

def compiled_database_smoke(w):
    # Actual official r2 downloaded by the CI harness; normal transport must
    # independently check the published manifest and install its bytes.
    d=w.maintenance.database
    assert not w.maintenance.busy
    assert d.active and d.active['game_version']=='2.4.2.1' and d.active['revision']==2
    assert d.active['sha256']=='f470e8bcbb4e9f508df512c343f79f851ceaf1952ab94318d5ce6d8f41c901c1'
    with d.read() as p:
        import json
        doc=json.loads(p.native_records('vehicles','5953')[0][5])
        assert doc['base_buy']['credits']==41000 and 'base_sell' not in doc
        assert p.reference('progression.design.a')
    w.navigate('App Settings');w.select_settings('database');w.maintenance.render_db()
    QApplication.processEvents()
    assert '2.4.2.1 r2' in w.database_details.text() and w.db_check.isVisible()
    assert d.load()==d.active
    original=d.vehicle_display_name(5953);assert original
    changed=original+' [CI observation]'
    d.observe_reference(dict(state='Connected',patch=d.active['game_version'],tank={'tank_id':5953,'name':changed}))
    assert d.vehicle_display_name(5953)==changed
    from core.database import Database
    restored=Database(w.maintenance.root);restored.load();assert restored.vehicle_display_name(5953)==changed
    d.observe_reference(dict(state='Connected',patch=d.active['game_version'],tank={'tank_id':5953,'name':original}))
    assert d.vehicle_display_name(5953)==original
