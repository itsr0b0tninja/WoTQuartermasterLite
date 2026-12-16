"""UI adapter: bounded local poll worker and shared maintenance operations."""
from datetime import datetime
import hashlib,json,queue,threading,time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog,QMessageBox
from core.connector import Connector,detect_game,version,entry,MOD,INI,config_bytes
from core.modules import Transport
from core.accounts import Accounts,FIELDS
from core.garage import Catalogue

class ConnectorController:
    def __init__(self,w,maintenance,smoke):
        self.w=w;self.m=maintenance;self.smoke=smoke
        self.core=Connector(maintenance.root,maintenance.store.log)
        self.accounts=Accounts(maintenance.root,maintenance.store.log);w.accounts=self.accounts;self.catalogue=Catalogue()
        self.worker=None;self.results=queue.Queue()
        self.timer=QTimer(w);self.timer.setInterval(5000);self.timer.timeout.connect(self.poll)
        self.delivery=QTimer(w);self.delivery.setInterval(100);self.delivery.timeout.connect(self.deliver)
        self.region_loaded=False
        for n,fn in [('connector_select',self.choose),('connector_detect',self.detect),('connector_check',self.check),
                     ('connector_install',self.install),('connector_verify',self.verify),('connector_repair',self.repair),
                     ('connector_remove',self.remove),('connector_previous',self.previous)]:
            getattr(w,n).clicked.connect(fn)
        self.refresh()
    def start(self):
        self.smoke=False;self.timer.start();QTimer.singleShot(100,self.poll)
    def close(self):
        self.timer.stop();self.delivery.stop()
        if self.worker:self.worker.join(timeout=9)
        self.accounts.close()
    def poll(self):
        if self.smoke or self.worker or self.m.busy or self.m.updates.busy or self.m.updates.health:return
        def work():
            result=self.core.poll()
            self.m.database.observe_reference(result)
            self.results.put(self.catalogue.enrich(result,self.m.database))
        self.worker=threading.Thread(target=work,daemon=True,name='Lite Connector heartbeat');self.worker.start();self.delivery.start()
    def deliver(self):
        try:r=self.results.get_nowait()
        except queue.Empty:return
        self.worker.join();self.worker=None;self.delivery.stop();self.refresh(r)
    def set_available(self,e):
        try:self.core.set_available(e)
        except Exception:self.m.store.log.warning('CONNECTOR_MANIFEST_REJECTED')
        self.refresh();self.poll()
    def refresh(self,r=None):
        w=self.w;i=r or self.core.info; installed=i.get('installed'); avail=self.core.available
        if not self.region_loaded and i.get('region') in ('eu','na','asia'):
            w.connector_region.setCurrentIndex(w.connector_region.findData(i['region']));self.region_loaded=True
        game=i.get('game');patch=i.get('patch')
        w.connector_location.setText('Game folder: '+(game or 'Not detected')+'\nGame version: '+(patch or '—'))
        w.connector_region.setEnabled(not installed and not self.m.busy)
        status=i.get('state','Not installed')
        upgrade=bool(installed and avail and version(avail['version'])>version(installed))
        lines=['Connection: '+status,'Installed Connector: '+(installed or 'Not installed'),
               'Available Connector: '+(avail['version'] if avail else 'Not yet checked')]
        if avail and patch and patch not in avail['game_versions']:lines.append('Available Connector not verified for this game version')
        elif upgrade:lines.append('Connector update available — close game before installing')
        lines+=['Account: '+(i.get('username') or ('Username unavailable — update Connector' if i.get('account') and installed and version(installed)<version('0.1.2') else 'Username unavailable' if i.get('account') else '—')),'Selected tank: '+((i['tank']['name']+' ('+str(i['tank']['tank_id'])+')') if i.get('tank') else '—'),
                'Last successful communication: '+(datetime.fromtimestamp(i['heartbeat']).strftime('%d/%m/%Y %H:%M:%S') if i.get('heartbeat') else '—')]
        w.connector_details.setText('\n'.join(lines))
        short=('connected' if status=='Connected' else 'not installed' if not installed else
               'game closed' if status=='Game not running' else 'repair needed' if 'repair required' in status else
               'game updated' if 'Game updated' in status else 'connection lost' if 'Disconnected' in status else
               'error' if status in ('Invalid or unavailable Connector data','Game collection failed') else
               'outside garage' if status=='Outside garage' else 'waiting')
        w.connector_header.setText('Connector: '+short)
        w.connector_indicator.setText('Connector: '+('update available' if upgrade else short))
        if not self.m.busy and not self.m.updates.health:
            if self.accounts.apply(i):w.statusBar().showMessage('New account profile saved',5000)
        w.render_account(self.accounts,i)
        idle=not self.m.busy and not self.m.updates.busy and not self.m.updates.health
        w.connector_install.setEnabled(idle and bool(game))
        w.connector_install.setText('Install Connector' if not installed else 'Install update' if upgrade else 'Reinstall Connector')
        for b in (w.connector_verify,w.connector_remove,w.connector_repair):b.setEnabled(idle and bool(installed))
        w.connector_previous.setEnabled(idle and bool(i.get('previous')))
        w.connector_check.setEnabled(idle)
        w.connector_select.setEnabled(idle and not installed);w.connector_detect.setEnabled(idle and not installed)
    def op(self,label,fn):
        def done(result):self.refresh(result);self.w.module_status(result['state']);self.poll()
        return self.m.start(label,fn,done)
    def choose(self):
        path=QFileDialog.getExistingDirectory(self.w,'Select World of Tanks installation',self.core.info.get('game') or '')
        if path:
            region=self.w.connector_region.currentData()
            self.op('Selecting game folder',lambda:self.core.select(path,region))
    def detect(self):
        region=self.w.connector_region.currentData()
        def job():
            p=detect_game()
            if p is None:return self.core.report('Game folder not found')
            return self.core.select(p,region)
        self.op('Detecting game installation',job)
    def check(self):self.op('Checking Connector updates',self.core.check)
    def install(self):
        game=self.core.info.get('game');region=self.w.connector_region.currentData()
        if not game:return
        if not self.m.confirm('Install Connector Lite','Close World of Tanks before continuing. Install the official compatible Lite Connector in the selected game folder?'):return
        def job():
            self.core.select(game,region)
            # Use the software manifest and verified local payload; an installed
            # same-version Connector can be repaired offline.
            if self.core.available is None:
                try:self.core.check()
                except Exception:
                    if self.core.state()['current'] is None:raise
            return self.core.install(progress=self.m.connector_progress)
        self.op('Installing Connector Lite',job)
    def verify(self):
        def done(result):
            self.refresh(result)
            self.w.module_status('Connector verified successfully')
            self.m.store.log.info('CONNECTOR_VERIFY_OK')
            QMessageBox.information(self.w,'Connector Lite','Connector verified successfully. The installed mod and configuration are intact.')
            self.poll()
        if not self.m.start('Verifying Connector Lite',self.core.verify,done):
            QMessageBox.information(self.w,'Connector Lite','Another maintenance operation is running. Verify again when it completes.')
    def repair(self):
        if self.m.confirm('Repair Connector Lite','Close World of Tanks. Verify or replace only Lite-owned files?'):
            self.op('Repairing Connector Lite',lambda:self.core.repair(self.m.connector_progress))
    def remove(self):
        if self.m.confirm('Uninstall Connector Lite','Close World of Tanks. Remove only the Lite Connector and its configuration? Full and Master Collector will remain untouched.'):
            self.op('Removing Connector Lite',self.core.uninstall)
    def previous(self):
        if self.m.confirm('Restore previous Connector','Close World of Tanks. Restore the previous verified compatible Lite Connector?'):
            self.op('Restoring Connector Lite',lambda:self.core.rollback(self.m.connector_progress))

def compiled_connector_smoke(w,fixture):
    """Explicit CI-only disposable game folder and exact compiled wotmod."""
    fixture=Path(fixture).resolve(strict=True);e=entry(json.loads(fixture.read_text(encoding='utf-8')))
    raw=(fixture.parent/e['url'].rsplit('/',1)[1]).read_bytes()
    payloads={e['sha256']:raw}
    class Local:
        def download(self,e,p,cancel,progress):p.write_bytes(payloads[e['sha256']]);progress(e['size'],e['size'])
    root=w.maintenance.root;game=root/'cache'/'connector-smoke-game';patch=e['game_versions'][0]
    mods=game/'mods'/patch;mods.mkdir(parents=True)
    (game/'WorldOfTanks.exe').touch();(game/'version.xml').write_text('<root><version>'+patch+'</version></root>')
    others={mods/n:b'untouched' for n in ('connector.ini','wot_companion_connector.wotmod','wot_master_connector.wotmod')}
    for p,b in others.items():p.write_bytes(b)
    ctrl=w.maintenance.connector;c=Connector(root,w.logger,Local(),lambda:True);ctrl.core=c
    c.select(game,'eu')
    prior=fixture.parent/'previous-connector.json'
    if prior.exists():
        previous=entry(json.loads(prior.read_text(encoding='utf-8')))
        previous_raw=(fixture.parent/previous['url'].rsplit('/',1)[1]).read_bytes()
        payloads[previous['sha256']]=previous_raw
        c.set_available(previous);c.install();c.verify()
        assert (mods/MOD).read_bytes()==previous_raw
        c.set_available(e);c.install();c.verify()
        assert c.state()['previous']==previous
        c.rollback();c.verify();assert (mods/MOD).read_bytes()==previous_raw
        c.install(e);c.verify()
    else:c.set_available(e);c.install();c.verify()
    assert (mods/MOD).read_bytes()==raw and (mods/INI).read_bytes()==config_bytes(c.folder,'eu',c.owner)
    s=dict(schema=1,connector_version=e['version'],installation=c.owner,region='eu',game_version=patch,session='b'*32,revision=1,heartbeat_at=time.time(),status='garage',account='a'*24,selected_tank={'tank_id':5953,'name':'AMX 38'},error=None)
    if version(e['version'])>=version('0.1.2'):s['username']='Test_Player'
    if version(e['version'])>=version('0.1.3'):s['resources']=dict(credits=1450000,gold=250,bonds=3200,free_xp=12450,premium=True,premium_expiry=1900000000)
    def tank_row(inv,cd,name,tier,nation,cls):
        return dict(inventory_id=inv,tank_id=cd,name=name,tier=tier,nation_id=nation,vehicle_class=cls,elite=False,premium=False,collector=False,rental=False,
                    xp=100,modules={k:None for k in ('gun','turret','engine','chassis','radio','fuelTank')},equipment=[],
                    ammunition=[{'id':77,'name':'Test shell','count':12}],consumables=[])
    def garage(rows):
        return dict(patch=patch,observed_at=time.time(),rows=rows,slots=10,free=10-len(rows),selected=rows[0]['inventory_id'] if rows else None)
    main_rows=[tank_row(1,5953,'AMX 38',3,4,'lightTank'),tank_row(2,100,'Test KV',5,0,'heavyTank')]
    second_rows=[tank_row(3,200,'Other tank',6,2,'mediumTank')]
    if version(e['version'])>=version('0.1.4'):s['garage']=garage(main_rows)
    (c.folder/'connector.json').write_text(json.dumps(s));r=c.poll();assert r['state']=='Connected'
    w.navigate('App Settings');w.select_settings('connector');ctrl.refresh(r)
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert 'AMX 38' in w.connector_details.text() and w.connector_verify.isVisible()
    if version(e['version'])>=version('0.1.4'):
        w.navigate('Garage');g=w.garage_page;QApplication.processEvents()
        assert g.cards.count()==2 and 'Owned: 2' in g.count.text() and 'Live' in g.status.text()
        g.controls['nation']['France'].click();assert g.cards.count()==1
        assert 'AMX 38' in g.detail_title.text() and 'Test shell' in g.details.text()
        g.protection.click();assert 5953 in ctrl.accounts.garage_preferences()[1]
        g.protect_filter.click();assert g.cards.count()==1
        g.reset.click();assert g.cards.count()==2
        # Save a filter per account, verify direct controls and protection isolation on switch.
        g.controls['tiers'][3].click();assert g.cards.count()==1
        assert not g.findChildren(__import__('PySide6.QtWidgets',fromlist=['QComboBox']).QComboBox)
        w.navigate('App Settings');w.select_settings('connector')
    if version(e['version'])>=version('0.1.2'):
        assert 'Account: Test_Player' in w.connector_details.text() and 'Test_Player' in w.account_status.text()
        assert 'a'*24 not in w.connector_details.text()
    if version(e['version'])>=version('0.1.3'):
        original=s['resources'].copy()
        s.update(revision=2,account='c'*24,username='Other_Player',resources=original|{'credits':42},heartbeat_at=time.time())
        if 'garage' in s:s['garage']=garage(second_rows)
        (c.folder/'connector.json').write_text(json.dumps(s));ctrl.refresh(c.poll())
        if 'garage' in s:
            w.navigate('Garage');assert w.garage_page.cards.count()==1 and 'Other tank' in w.garage_page.detail_title.text()
            assert not ctrl.accounts.garage_preferences()[1]
        assert 'Other_Player' in w.account_status.text() and w.account_balances['credits'].text()=='42'
        s.update(revision=3,account='a'*24,username='Test_Player',resources=original|{'credits':None},heartbeat_at=time.time())
        if 'garage' in s:s['garage']=None
        (c.folder/'connector.json').write_text(json.dumps(s));ctrl.refresh(c.poll())
        if 'garage' in s:
            w.navigate('Garage');assert w.garage_page.cards.count()==1 and 'AMX 38' in w.garage_page.detail_title.text()
            assert 'Cached' in w.garage_page.status.text() and ctrl.accounts.garage_preferences()[1]=={5953}
        assert w.account_balances['credits'].text()=='1,450,000 (cached)' and len(ctrl.accounts.summaries())==2
    s.update(revision=s['revision']+1,status='outside_garage',account=None,selected_tank=None,heartbeat_at=time.time())
    if 'username' in s:s['username']=None
    if 'resources' in s:s['resources']=None
    if 'garage' in s:s['garage']=None
    w.navigate('Account');assert 'Test_Player' in w.account_title.text()
    if version(e['version'])>=version('0.1.3'):assert '1,450,000' in w.account_balances['credits'].text()
    w.navigate('App Settings');w.select_settings('connector')
    (c.folder/'connector.json').write_text(json.dumps(s));outside=c.poll();assert outside['state']=='Outside garage';ctrl.refresh(outside)
    if version(e['version'])>=version('0.1.3'):
        w.navigate('Account');key='eu-'+'c'*24
        w.account_select.setCurrentIndex(w.account_select.findData(key));w.account_switch.click()
        assert 'Other_Player' in w.account_status.text()
        w.account_edit.click();assert w.edit_key==key
        w.account_fields['credits'].setText('987');w.account_save.click()
        assert w.account_balances['credits'].text()=='987 (manual)'
        assert ctrl.accounts.profile['resources']['credits']==42
        assert Accounts(root,w.logger).view()[0]['resources']['credits']==987
        from core.maintenance import create_backup,inspect_backup,backup_path
        create_backup(root);_,backup=inspect_backup(backup_path(root))
        assert json.loads(backup['accounts/'+key+'.json'])['preferences']['manual_resources']['credits']==987
        if 'garage' in s:assert 'accounts/'+key+'.garage.json' in backup and 'accounts/eu-'+'a'*24+'.garage.json' in backup
        w.account_reset.click();assert w.account_balances['credits'].text()=='42 (cached)'
        # Reconcile valid live values after an offline change in the actual UI.
        w.account_edit.click();w.account_fields['credits'].setText('999');w.account_save.click()
        assert '999 (manual)' in w.account_balances['credits'].text()
        s.update(revision=s['revision']+1,status='garage',account='c'*24,username='Other_Player',
                 selected_tank={'tank_id':5953,'name':'AMX 38'},resources=original|{'credits':42},heartbeat_at=time.time())
        (c.folder/'connector.json').write_text(json.dumps(s));ctrl.refresh(c.poll())
        assert w.account_balances['credits'].text()=='42' and not ctrl.accounts.manual() and not w.account_edit.isEnabled()
        s.update(revision=s['revision']+1,status='outside_garage',account=None,username=None,resources=None,selected_tank=None,heartbeat_at=time.time())
        (c.folder/'connector.json').write_text(json.dumps(s));ctrl.refresh(c.poll())
        # Confirm removal through the real dialog, then verify live recreation.
        w.account_select.setCurrentIndex(w.account_select.findData(key))
        removal=QTimer(w)
        def accept_removal():
            for dialog in QApplication.topLevelWidgets():
                if isinstance(dialog,QMessageBox) and dialog.isVisible() and dialog.windowTitle()=='Remove local account':
                    dialog.button(QMessageBox.StandardButton.Yes).click()
        removal.timeout.connect(accept_removal);removal.start(20)
        try:w.account_remove.click()
        finally:removal.stop()
        assert key not in ctrl.accounts.summaries()
        if 'garage' in s:assert not ctrl.accounts.garage.path(key).exists()
        s.update(revision=s['revision']+1,status='garage',account='c'*24,username='Other_Player',
                 selected_tank={'tank_id':5953,'name':'AMX 38'},resources=original|{'credits':42},heartbeat_at=time.time())
        (c.folder/'connector.json').write_text(json.dumps(s));ctrl.refresh(c.poll())
        assert key in ctrl.accounts.summaries() and not ctrl.accounts.manual()
        if 'garage' in s:assert ctrl.accounts.garage.data is None
        s.update(revision=s['revision']+1,status='outside_garage',account=None,username=None,resources=None,selected_tank=None,heartbeat_at=time.time())
        (c.folder/'connector.json').write_text(json.dumps(s));ctrl.refresh(c.poll())
        w.account_select.setCurrentIndex(w.account_select.findData('eu-'+'a'*24));w.account_switch.click()
        assert 'Test_Player' in w.account_status.text()
        w.account_edit.click();w.account_fields['credits'].setText('123');w.account_cancel.click()
        assert w.account_balances['credits'].text()=='1,450,000 (cached)'
        w.navigate('App Settings');w.select_settings('connector')
    # Actual button, maintenance worker and visible success dialog, not a direct core call.
    observed=[]
    timer=QTimer(w)
    def dismiss():
        for dialog in QApplication.topLevelWidgets():
            if isinstance(dialog,QMessageBox) and dialog.isVisible():
                observed.append(dialog.text());dialog.accept()
    timer.timeout.connect(dismiss);timer.start(20)
    try:
        w.connector_verify.click();deadline=time.monotonic()+15
        while (w.maintenance.busy or not observed) and time.monotonic()<deadline:
            QApplication.processEvents();time.sleep(.01)
        assert any('Connector verified successfully' in t for t in observed),observed
    finally:timer.stop()
    (mods/MOD).write_bytes(b'corrupt');assert 'damaged' in c.poll()['state']
    try:c.verify()
    except ValueError as exc:assert 'checksum' in str(exc)
    else:raise AssertionError('Corrupted mod passed verification')
    c.repair();c.verify()
    c.uninstall();assert not (mods/MOD).exists() and not (mods/INI).exists()
    assert all(p.read_bytes()==b for p,b in others.items())
    ctrl.refresh()
    saved=Accounts(root,w.logger);assert saved.profile['username']=='Test_Player' and not saved.live
    assert 'Offline' in w.account_status.text()
    if version(e['version'])>=version('0.1.4'):
        assert saved.garage.data['snapshot']['rows'][0]['tank_id']==5953 and saved.garage_preferences()[1]=={5953}
        w.navigate('Garage');assert w.garage_page.cards.count()==1 and 'Cached' in w.garage_page.status.text()
