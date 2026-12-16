"""Quartermaster Lite foundation shell. No game or account services."""
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
    QHBoxLayout, QLabel, QPushButton, QStackedWidget, QFrame, QButtonGroup,
    QScrollArea, QSizePolicy, QProgressBar, QComboBox, QCheckBox, QMessageBox, QLineEdit, QFormLayout)
from core.foundation import VERSION, COPYRIGHT, bundled_assets, CATEGORIES
from ui.preferences import make_settings
from ui.garage import GaragePage

PAGES = {'Account': ('Account overview', '0.2.4'), 'Advisor': ('Activity Advisor', '0.6.x'), 'Activities': ('Activities', '0.6.0'),
         'Progression': ('Progression', '0.7.x'), 'Garage': ('Garage', '0.3.0'),
         'Tech Tree': ('Tech Tree', '0.3.3'), 'Crew': ('Crew and barracks', '0.3.2'),
         'Items': ('Items', '0.3.1'), 'History': ('Match history and session statistics', '0.4.x'),
         'Maps': ('Map assistance', '0.8.x'), 'Program Settings': ('Program Settings', '0.1.3'),
         'App Settings': ('App Settings', '0.1.3')}
STYLE = '''
QWidget { background: #14191E; color: #E3E9ED; font-family: "Segoe UI"; font-size: 14px; }
QFrame#header,QFrame#navigation { background: #20272D; }
QFrame#panel { background: #1C2329; border: 1px solid #344149; border-radius: 8px; }
QFrame#action { background: #20362e; border: 1px solid #287A58; border-radius: 7px; }
QLabel { background: transparent; } QLabel#brand { font-size: 22px; font-weight: 700; }
QLabel#heading { font-size: 22px; font-weight: 600; }
QLabel#subheading { font-size: 17px; font-weight: 600; }
QLabel#muted { color: #A7B5BD; } QLabel#warning { color: #D6A647; }
QLabel#error { color: #C65B5B; } QLabel#accent { color: #84d5ad; font-weight: 600; }
QPushButton { background: #303a42; border: 1px solid #46525b; border-radius: 4px; padding: 9px 12px; }
QPushButton:hover { background: #3c494f; } QPushButton:checked { background: #287A58; color: #ffffff; }
QPushButton:focus { border: 2px solid #84d5ad; } QScrollArea { border: none; }
QStatusBar { background: #20272D; color: #A7B5BD; }
'''

def label(text, style=None):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    if style:
        w.setObjectName(style)
    return w


def panel(title, style='panel'):
    w = QFrame(); w.setObjectName(style)
    l = QVBoxLayout(w); l.setContentsMargins(20, 18, 20, 18); l.setSpacing(14)
    if title:
        l.addWidget(label(title, 'subheading'))
    return w, l


class Window(QMainWindow):
    def __init__(self, settings, logger):
        super().__init__()
        self.settings, self.logger = settings, logger
        self.current_page='Advisor'
        self.setWindowTitle('Quartermaster Lite — v' + VERSION)
        self.setMinimumSize(1000, 600)
        self.resize(1440, 860)
        self.setStyleSheet(STYLE)
        assets = bundled_assets()
        self.header_pixmap = QPixmap(str(assets / 'quartermaster_lite_header.png'))
        self.logo_pixmap = QPixmap(str(assets / 'quartermaster_lite_logo.png'))
        self.brand_icon = QIcon(str(assets / 'quartermaster_lite.ico'))
        if self.header_pixmap.isNull() or self.logo_pixmap.isNull() or self.brand_icon.isNull():
            raise ValueError('Bundled branding missing or unreadable.')
        self.setWindowIcon(self.brand_icon)
        QApplication.instance().setWindowIcon(self.brand_icon)
        root = QWidget(); self.setCentralWidget(root)
        l = QVBoxLayout(root); l.setContentsMargins(0,0,0,0); l.setSpacing(0)
        header = QFrame(); header.setObjectName('header')
        h = QHBoxLayout(header); h.setContentsMargins(16,10,16,10)
        logo = QLabel(); logo.setPixmap(self.header_pixmap.scaled(60,60,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)); h.addWidget(logo)
        brand = QVBoxLayout(); brand.setSpacing(0)
        brand.addWidget(label('QUARTERMASTER', 'brand')); brand.addWidget(label('LITE', 'accent')); h.addLayout(brand)
        h.addStretch(); self.connector_header=label('Connector: not installed','muted');h.addWidget(self.connector_header)
        self.buttons = {}; self.group = QButtonGroup(self); self.group.setExclusive(True)
        for n in ('Program Settings','App Settings'):
            h.addWidget(self.nav_button(n))
        self.account_status=label('Account\nNot connected','muted');self.account_status.setTextFormat(Qt.TextFormat.PlainText);h.addWidget(self.account_status); l.addWidget(header)
        self.resource_bar=label('Credits —   |   Gold —   |   Bonds —   |   Free XP —','muted');self.resource_bar.setContentsMargins(16,4,16,4);l.addWidget(self.resource_bar)
        nav = QFrame(); nav.setObjectName('navigation'); row=QHBoxLayout(nav); row.setContentsMargins(12,6,12,6)
        for n in list(PAGES)[:-2]: row.addWidget(self.nav_button(n))
        self.nav_layout=row; self.module_factories={}
        row.addStretch(); scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(nav)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); scroll.setFixedHeight(65); l.addWidget(scroll)
        self.stack=QStackedWidget(); self.pages={}; l.addWidget(self.stack,1)
        for n,(title,version) in PAGES.items():
            page=self.account_page() if n=='Account' else self.garage_view() if n=='Garage' else self.advisor() if n=='Advisor' else make_settings(self,label,panel) if n=='App Settings' else self.placeholder(title,'Gameplay settings will be added with their features' if n=='Program Settings' else version)
            if n in ('App Settings','Garage'): area=page
            else:
                area=QScrollArea(); area.setWidgetResizable(True); area.setWidget(page)
            self.pages[n]=area; self.stack.addWidget(area)
        self.navigate('Advisor')
        self.statusBar().showMessage(settings.warning or 'Application ready • Development foundation')
        self.module_progress=QProgressBar(); self.module_progress.setMaximumWidth(150); self.module_progress.hide(); self.statusBar().addPermanentWidget(self.module_progress)
        self.connector_indicator=QPushButton('Connector'); self.connector_indicator.setStyleSheet('padding: 2px 8px;'); self.statusBar().addPermanentWidget(self.connector_indicator)
        self.connector_indicator.clicked.connect(lambda:(self.navigate('App Settings'),self.select_settings('connector')))
        self.update_indicator=QPushButton('Updates'); self.update_indicator.setStyleSheet('padding: 2px 8px;'); self.statusBar().addPermanentWidget(self.update_indicator)
        self.statusBar().addPermanentWidget(label('v'+VERSION+'  |  © '+COPYRIGHT,'muted'))

    def garage_view(self):
        self.garage_page=GaragePage(self);return self.garage_page

    def account_page(self):
        page=QWidget(); l=QVBoxLayout(page);l.setContentsMargins(16,16,16,16)
        w,b=panel('Active account');self.account_title=label('No account','heading');b.addWidget(self.account_title)
        self.account_sync=label('Waiting for connection','muted');b.addWidget(self.account_sync)
        self.account_balances={}
        for key,title in (('credits','Credits'),('gold','Gold'),('bonds','Bonds'),('free_xp','Free XP'),('premium','Premium account'),('premium_expiry','Premium expiry')):
            row=QHBoxLayout();row.addWidget(label(title,'muted'));row.addStretch()
            item=label('—');self.account_balances[key]=item;row.addWidget(item);b.addLayout(row)
        self.account_edit=QPushButton('Edit');self.account_reset=QPushButton('Reset to cached values')
        actions=QHBoxLayout();actions.addWidget(self.account_edit);actions.addWidget(self.account_reset);actions.addStretch();b.addLayout(actions)
        self.account_edit.clicked.connect(self.begin_account_edit);self.account_reset.clicked.connect(lambda:self.account_action('reset'))
        self.account_editor=QWidget();form=QFormLayout(self.account_editor);self.account_fields={};self.edit_key=None;self.edit_initial={}
        for key,title in (('credits','Credits'),('gold','Gold'),('bonds','Bonds'),('free_xp','Free XP'),('premium','Premium account'),('premium_expiry','Premium expiry (local YYYY-MM-DD HH:MM:SS)')):
            if key=='premium':
                field=QComboBox()
                for text,data in (('Unavailable',None),('Active',True),('Inactive',False)):field.addItem(text,data)
            else:field=QLineEdit();field.setPlaceholderText('Unavailable')
            self.account_fields[key]=field;form.addRow(title,field)
        self.account_save=QPushButton('Save');self.account_cancel=QPushButton('Cancel')
        actions=QHBoxLayout();actions.addWidget(self.account_save);actions.addWidget(self.account_cancel);actions.addStretch();form.addRow(actions)
        self.account_save.clicked.connect(self.save_account_edit);self.account_cancel.clicked.connect(self.cancel_account_edit)
        self.account_editor.hide();b.addWidget(self.account_editor);l.addWidget(w)
        w,b=panel('Recognised accounts');self.account_list=label('No accounts detected','muted');b.addWidget(self.account_list)
        self.account_select=QComboBox();self.account_switch=QPushButton('Use account');self.account_remove=QPushButton('Remove local account')
        row=QHBoxLayout();row.addWidget(self.account_select,1);row.addWidget(self.account_switch);row.addWidget(self.account_remove);b.addLayout(row)
        self.account_switch.clicked.connect(lambda:self.account_action('select'))
        self.account_remove.clicked.connect(lambda:self.account_action('remove'))
        self.account_select.currentIndexChanged.connect(lambda:self.account_controls())
        self.account_switch.setEnabled(False);self.account_remove.setEnabled(False);self.account_edit.setEnabled(False);self.account_reset.setEnabled(False)
        b.addWidget(label('Accounts are automatically recognised when you log into World of Tanks. Offline changes affect only Lite.','muted'));l.addWidget(w);l.addStretch()
        return page

    def account_available(self):
        m=getattr(self,'maintenance',None);a=getattr(self,'accounts',None)
        return bool(a and not a.live and not a.connected and not a.warning and not (m and (m.busy or m.updates.busy or m.updates.health)))
    def account_controls(self):
        a=getattr(self,'accounts',None);offline=self.account_available()
        key=self.account_select.currentData();active=a.profile['key'] if a and a.profile else None
        editing=self.edit_key is not None
        self.account_select.setEnabled(offline and not editing and bool(self.account_select.count()))
        self.account_switch.setEnabled(offline and not editing and bool(key) and key!=active)
        self.account_remove.setEnabled(offline and not editing and bool(key))
        self.account_edit.setEnabled(offline and not editing and bool(active))
        self.account_reset.setEnabled(offline and not editing and bool(active) and bool(a.manual()))
        self.account_save.setEnabled(offline and editing)
    def cancel_account_edit(self):
        self.edit_key=None;self.account_editor.hide();self.account_controls()
    def begin_account_edit(self):
        from datetime import datetime
        if not self.account_available() or not self.accounts.profile:return
        p,_,_,_=self.accounts.view();self.edit_key=p['key'];self.edit_initial=p['resources'].copy()
        for key,value in self.edit_initial.items():
            field=self.account_fields[key]
            if key=='premium':field.setCurrentIndex(field.findData(value))
            elif value is None:field.clear()
            elif key=='premium_expiry':
                try:field.setText(datetime.fromtimestamp(value).strftime('%Y-%m-%d %H:%M:%S'))
                except (ValueError,OverflowError,OSError):field.clear()
            else:field.setText(str(value))
        self.account_editor.show();self.account_controls()
    def save_account_edit(self):
        from datetime import datetime
        if not self.account_available() or self.edit_key is None:return
        try:
            values={}
            for key,field in self.account_fields.items():
                if key=='premium':v=field.currentData()
                else:
                    text=field.text().strip()
                    if not text:v=None
                    elif key=='premium_expiry':v=int(datetime.strptime(text,'%Y-%m-%d %H:%M:%S').timestamp())
                    else:
                        if not text.isascii() or not text.isdecimal() or len(text)>16:raise ValueError('Use non-negative whole numbers')
                        v=int(text)
                if v!=self.edit_initial[key]:values[key]=v
            if values.get('premium') is False:values['premium_expiry']=None
            if values:self.accounts.edit(self.edit_key,values)
        except (ValueError,OSError,OverflowError) as e:
            QMessageBox.warning(self,'Account',str(e));return
        self.cancel_account_edit();self.render_account(self.accounts,{})
    def account_action(self,action):
        if not self.account_available() or self.edit_key is not None:return
        a=self.accounts;key=self.account_select.currentData() if action!='reset' else a.profile['key'] if a.profile else None
        if not key:return
        if action=='remove':
            if QMessageBox.question(self,'Remove local account','Delete this saved local profile and its local account data? This does not change the World of Tanks account.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            if not self.account_available():return
        try:getattr(a,action)(key)
        except (ValueError,OSError) as e:QMessageBox.warning(self,'Account',str(e));return
        self.render_account(a,{})
    def render_account(self,accounts,report):
        from datetime import datetime
        p,live,fresh,warning=accounts.view()
        def stamp(t):
            try:return datetime.fromtimestamp(t).strftime('%d/%m/%Y %H:%M:%S')
            except (OSError,ValueError,OverflowError):return 'Unavailable'
        manual=accounts.manual()
        state=('Connected · Live' if live else 'Offline · Manual' if manual else 'Offline · Cached') if p else 'Waiting for connection'
        if self.edit_key is not None and (accounts.connected or accounts.warning or not p or p['key']!=self.edit_key):
            self.cancel_account_edit()
        name=(p['username'] or 'Username unavailable') if p else 'No account'
        title=name+(' · '+p['key'].split('-')[0].upper() if p else '')
        self.account_status.setText(title+'\n'+state)
        self.account_title.setText(title)
        self.account_sync.setText(warning or (state+' · Last synchronised: '+stamp(p['last_sync']) if p else state))
        def value(key):
            v=p['resources'][key] if p else None
            if key=='premium_expiry' and p and p['resources']['premium'] is False:return 'Not applicable'
            if v is None:return 'Unavailable'+(' (manual)' if key in manual else '')
            text=('Active' if v else 'Inactive') if key=='premium' else stamp(v) if key=='premium_expiry' else f'{v:,}'
            return text+(' (manual)' if key in manual else ' (cached)' if not live or key not in fresh else '')
        for key,item in self.account_balances.items():item.setText(value(key))
        self.resource_bar.setText('   |   '.join(title+' '+value(key) for key,title in (('credits','Credits'),('gold','Gold'),('bonds','Bonds'),('free_xp','Free XP'))))
        rows=accounts.summaries()
        active=p['key'] if p else None
        self.account_list.setText('\n'.join(('Active · ' if key==active else '')+(row['username'] or 'Username unavailable')+' · '+key.split('-')[0].upper()+' · '+stamp(row['last_sync']) for key,row in sorted(rows.items())) or 'No accounts detected')
        entries=tuple((key,(row['username'] or 'Username unavailable')+' · '+key.split('-')[0].upper()) for key,row in sorted(rows.items()))
        if entries!=getattr(self,'account_entries',None):
            selected=self.account_select.currentData()
            self.account_select.blockSignals(True);self.account_select.clear()
            for key,title in entries:self.account_select.addItem(title,key)
            self.account_select.setCurrentIndex(max(0,self.account_select.findData(selected if selected in rows else active)))
            self.account_select.blockSignals(False);self.account_entries=entries
        self.account_controls()
        if self.current_page=='Garage':self.garage_page.sync(accounts)

    def software_settings(self):
        page=QWidget(); layout=QVBoxLayout(page); layout.setContentsMargins(16,16,16,16)
        w,b=panel('Software updates')
        b.addWidget(label('Application version: '+VERSION))
        self.update_modules=label('Installed modules: —','muted'); b.addWidget(self.update_modules)
        b.addWidget(label('Automatic checks: Enabled · Every 24 hours','muted'))
        self.update_checked=label('Last checked: Not yet checked','muted'); b.addWidget(self.update_checked)
        self.update_status=label('Ready','muted'); b.addWidget(self.update_status)
        self.update_details=label('','muted'); b.addWidget(self.update_details)
        self.update_check=QPushButton('Check for updates'); b.addWidget(self.update_check)
        self.update_action=QPushButton('Download updates'); self.update_action.hide(); b.addWidget(self.update_action)
        self.update_cancel=QPushButton('Cancel download'); self.update_cancel.hide(); b.addWidget(self.update_cancel)
        b.addStretch(); layout.addWidget(w); layout.addStretch()
        return page

    def nav_button(self, n):
        b=QPushButton(n); b.setCheckable(True); self.group.addButton(b); self.buttons[n]=b
        b.clicked.connect(lambda checked=False, name=n:self.navigate(name)); return b

    def add_module_page(self,title,factory):
        if title in self.buttons:
            raise ValueError('Page already registered')
        area=QScrollArea(); area.setWidgetResizable(True)
        self.pages[title]=area; self.stack.addWidget(area)
        self.module_factories[title]=factory
        self.nav_layout.insertWidget(self.nav_layout.count()-1,self.nav_button(title))

    def remove_module_page(self,title):
        self.module_factories.pop(title,None)
        if title in self.pages:
            area=self.pages.pop(title); self.stack.removeWidget(area); area.deleteLater()
        if title in self.buttons:
            button=self.buttons.pop(title); self.group.removeButton(button)
            self.nav_layout.removeWidget(button); button.deleteLater()
        self.navigate('Advisor')

    def module_status(self,message,n=0,total=0):
        self.statusBar().showMessage(message)
        if total:
            self.module_progress.setRange(0,100)
            self.module_progress.setValue(min(100,int(n*100/total))); self.module_progress.show()
        else:
            self.module_progress.hide()

    def navigate(self,n):
        self.current_page=n
        if n in self.module_factories:
            factory=self.module_factories.pop(n)
            try:
                page=factory()
                if not isinstance(page,QWidget):
                    raise TypeError('Module page must be a QWidget')
            except Exception:
                self.logger.exception('MODULE_PAGE_FAILED %s',n)
                page=self.placeholder(n,'Module error — see local log')
                self.module_status('Module page unavailable')
            self.pages[n].setWidget(page)
        self.stack.setCurrentWidget(self.pages[n]); self.buttons[n].setChecked(True)
        if n=='App Settings' and getattr(self,'maintenance',None): self.maintenance.opened()
        if n=='Garage':self.garage_page.sync(getattr(self,'accounts',None))

    def advisor(self):
        page=QWidget(); row=QHBoxLayout(page); row.setContentsMargins(16,16,16,16); row.setSpacing(14)
        left,l=panel('Activity Advisor'); l.addWidget(label('CURRENT OBJECTIVE','muted')); l.addWidget(label('No active objective','heading'))
        action,a=panel('NEXT ACTION','action'); a.addWidget(label('Welcome to Quartermaster Lite','heading')); a.addWidget(label('Application foundation build. Activity guidance will arrive in 0.6.x.','muted')); l.addWidget(action)
        l.addWidget(label('Upcoming steps','subheading')); l.addWidget(label('No activity selected.','muted')); l.addStretch()
        right=QVBoxLayout(); right.setSpacing(14); session,s=panel('Current session')
        for n in ('Battles','Win rate','Survival','Net credits'):
            line=QHBoxLayout(); line.addWidget(label(n,'muted')); line.addStretch(); line.addWidget(label('—')); s.addLayout(line)
        s.addStretch(); match,m=panel('Last match'); m.addWidget(label('No match recorded','muted')); m.addStretch(); right.addWidget(session,1); right.addWidget(match,1)
        stats=QWidget(); stats.setLayout(right)
        self.advisor_row=row; self.advisor_panel=left; self.stats_panel=stats
        self.apply_advisor_layout()
        return page

    def apply_advisor_layout(self):
        row=self.advisor_row
        row.removeWidget(self.advisor_panel); row.removeWidget(self.stats_panel)
        if self.settings.values['advisor_side']=='left':
            row.addWidget(self.advisor_panel,65); row.addWidget(self.stats_panel,35)
        else:
            row.addWidget(self.stats_panel,35); row.addWidget(self.advisor_panel,65)

    def placeholder(self,title,version):
        page=QWidget(); l=QVBoxLayout(page); l.setContentsMargins(16,16,16,16); w,b=panel(title); b.addWidget(label('Not available in this build','heading')); b.addWidget(label('Planned milestone: '+version,'muted')); b.addStretch(); l.addWidget(w); return page

    def show_restored(self):
        v=self.settings.values; app=QApplication.instance(); primary=app.primaryScreen(); screens=app.screens()
        screen=next((s for s in screens if s.name()==v['monitor'] and str(s.geometry().x())==v['monitor_x'] and str(s.geometry().y())==v['monitor_y']),None)
        screen=screen or next((s for s in screens if s.name()==v['monitor']),None) or primary
        restored=False
        if v['restore_position']=='no': screen=primary
        if v['geometry'] and (v['restore_position']=='yes' or v['restore_size']=='yes'):
            try: restored=self.restoreGeometry(QByteArray.fromBase64(v['geometry'].encode('ascii')))
            except UnicodeError: pass
        self.setWindowState(Qt.WindowState.WindowNoState)
        if screen:
            area=screen.availableGeometry(); rect=self.geometry()
            # Use saved screen when available; clamp normal window to usable bounds.
            width=min(max(self.minimumWidth(),rect.width() if v['restore_size']=='yes' else 1440),area.width()); height=min(max(self.minimumHeight(),rect.height() if v['restore_size']=='yes' else 860),area.height())
            self.setMinimumSize(min(1000,area.width()),min(600,area.height()))
            self.resize(width,height)
            if restored and v['restore_position']=='yes':
                self.move(max(area.left(),min(rect.x(),area.right()-width+1)),max(area.top(),min(rect.y(),area.bottom()-height+1)))
            else: self.move(area.center()-self.rect().center())
        if v['restore_size']=='no' or v['maximized']=='yes': self.showMaximized()
        else: self.showNormal()

    def closeEvent(self,event):
        if getattr(self,'maintenance',None) and self.maintenance.busy:
            self.module_status('Maintenance is running; close after it completes.'); event.ignore(); return
        screen=self.screen()
        try:
            self.settings.save(selected_page=self.current_page,geometry=bytes(self.saveGeometry().toBase64()).decode('ascii'),maximized='yes' if self.isMaximized() else 'no',monitor=screen.name() if screen else '',monitor_x=str(screen.geometry().x()) if screen else '',monitor_y=str(screen.geometry().y()) if screen else '')
        except OSError:
            self.logger.exception('Window state save failed')
        super().closeEvent(event)
