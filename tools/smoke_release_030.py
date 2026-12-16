"""Test actual published baseline -> exact new release -> maintenance -> manual recovery."""
from pathlib import Path
import json
import shutil
import tempfile
import time
import subprocess
import ctypes
from smoke_updates import Server,run,wait_result,hashfile

ROOT=Path(__file__).resolve().parents[1]
EXE='WoTQuartermasterLite.exe'
BASELINE='be491776fc72eb0c1b701fe8778cd2ec1325f45d9f73602b0dc0f917dbb0124e'
DUMMY='c3153260b8583810f4a076b7bb33e5b8bec499cd2621a0c8fbd2362085c69cf1'

def main():
    old=ROOT/'accepted'; new=ROOT/'release-030'; new.mkdir()
    manifest=json.loads((ROOT/'components.json').read_text(encoding='utf-8'))
    assert manifest['app']['version']=='0.2.4' and manifest['app']['sha256']==BASELINE
    assert manifest['modules'][0]['version']=='0.1.1' and manifest['modules'][0]['sha256']==DUMMY
    assert hashfile(old/EXE)==BASELINE and hashfile(old/'dummy-0.1.1.qmodule')==DUMMY
    (old/'components.json').write_text(json.dumps(manifest),encoding='utf-8')
    shutil.copy2(ROOT/'dist'/EXE,new/EXE)
    shutil.copy2(old/'dummy-0.1.1.qmodule',new/'dummy-0.1.1.qmodule')
    newapp={'version':'0.3.0','description':'Interactive Garage, account-local configuration, filters and tank protection.',
            'size':(new/EXE).stat().st_size,'sha256':hashfile(new/EXE),
            'url':'https://github.com/itsr0b0tninja/WoTQuartermasterLite/releases/download/v0.3.0/'+EXE}
    manifest['app']=newapp
    from connector_manifest import descriptor
    c=descriptor(ROOT/'connector-dist',tag='v0.3.0')
    previous=manifest['connector']
    assert previous['version']=='0.1.3' and previous['sha256']=='336c8b2f75595d555ee24e08dd8d7a2e47d142a459ab5dfaf22d85c7d98c5d64'
    assert c['version']=='0.1.4' and c['min_app_version']=='0.3.0' and c['sha256']!=previous['sha256']
    previous_name=previous['url'].rsplit('/',1)[1]
    assert hashfile(old/previous_name)==previous['sha256']
    shutil.copy2(old/previous_name,ROOT/'connector-dist'/previous_name)
    (ROOT/'connector-dist'/'previous-connector.json').write_text(json.dumps(previous),encoding='utf-8')
    manifest['connector']=c
    filename=c['url'].rsplit('/',1)[1];shutil.copy2(ROOT/'connector-dist'/filename,new/filename)
    # Preserve exact accepted module metadata and existing installation trust record.
    (new/'components.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    (new/(EXE+'.sha256')).write_text(newapp['sha256']+'  '+EXE+'\n',encoding='ascii')
    with tempfile.TemporaryDirectory(prefix='Lite release 014 ') as t:
        root=Path(t)/'app'; root.mkdir(); exe=root/EXE; shutil.copy2(old/EXE,exe)
        server=Server(old)
        try: run(exe,'--smoke-test','--root',str(root),*server.args,'--expect-module','yes')
        finally: server.close()
        prefs=root/'components/module_preferences/dummy.json'; prefs.write_text('{"operations":7}',encoding='utf-8')
        sentinel=root/'accounts/sentinel.txt'; sentinel.write_text('keep',encoding='utf-8')
        server=Server(new)
        try:
            run(exe,'--smoke-test','--root',str(root),*server.args,'--update-smoke','stage')
            assert hashfile(exe)==BASELINE
            assert (root/'updates/pending.json').exists()
            run(exe,'--smoke-test')
            result=wait_result(root); assert result['status']=='success',result
            assert hashfile(exe)==newapp['sha256']
            # Exercise actual compiled account service in this upgraded installation.
            run(exe,'--smoke-test','--root',str(root),'--connector-smoke',str(ROOT/'connector-dist'/'connector-fixture.json'))
            profile=root/'accounts'/('eu-'+'a'*24+'.json')
            profile_bytes=profile.read_bytes()
            garage=root/'accounts'/('eu-'+'a'*24+'.garage.json');garage_bytes=garage.read_bytes()
            assert json.loads(garage_bytes)['snapshot']['rows'][0]['tank_id']==5953
            assert json.loads(profile_bytes)['preferences']['garage_protected']==[5953]
            assert json.loads(profile_bytes)['resources']['credits']==1450000
            assert json.loads(prefs.read_text())['operations']==7
            assert json.loads((root/'modules/registry.json').read_text())['modules']['dummy']['version']=='0.1.1'
            run(exe,'--smoke-test','--root',str(root),*server.args,'--expect-module','yes','--maintenance-smoke','exercise')
            assert (root/'backups/latest.qbackup').exists() and (root/'backups/restore.json').exists()
            assert json.loads(prefs.read_text())['operations']==99
            run(exe,'--smoke-test')
            assert not (root/'backups/restore.json').exists()
            assert json.loads(prefs.read_text())['operations']==7
            assert 'advisor_side = right' in (root/'settings.ini').read_text(encoding='utf-8')
            run(exe,'--smoke-test','--root',str(root),*server.args,'--expect-module','yes','--maintenance-smoke','rollback')
            result=wait_result(root); assert result['outcome']=='restored',result
            assert hashfile(exe)==BASELINE
            assert profile.read_bytes()==profile_bytes
            assert garage.read_bytes()==garage_bytes
            assert json.loads(prefs.read_text())['operations']==7
            assert sentinel.read_text()=='keep'
            assert json.loads((root/'modules/registry.json').read_text())['modules']['dummy']['version']=='0.1.1'
            assert not (root/'updates/pending.json').exists()
            # Repeat the upgrade, then request real normal-mode relaunch of the published v0.2.4.
            run(exe,'--smoke-test','--root',str(root),*server.args,'--update-smoke','now')
            assert wait_result(root)['status']=='success'
            log=root/'logs/quartermaster.log'
            old_log=log.read_text(encoding='utf-8',errors='replace'); baseline_starts=old_log.count('STARTUP v0.2.4')
            run(exe,'--smoke-test','--root',str(root),*server.args,'--expect-module','yes','--maintenance-smoke','rollback-normal')
            deadline=time.monotonic()+150; pid=None
            while time.monotonic()<deadline:
                lock=root/'.instance.lock'
                if lock.exists() and hashfile(exe)==BASELINE and not (root/'updates/pending.json').exists():
                    try:
                        text=log.read_text(encoding='utf-8',errors='replace')
                        if 'UPDATE_MANUAL_RESTORED 0.2.4' in text and text.count('STARTUP v0.2.4')>baseline_starts:
                            pid=int(lock.read_text(encoding='utf-8').splitlines()[0]); break
                    except (OSError,ValueError,IndexError): pass
                time.sleep(.25)
            assert pid, 'Normal rollback relaunch did not acquire application lock'
            # Close the disposable restored GUI through WM_CLOSE; only CI's test root is involved.
            user32=ctypes.windll.user32
            callback_type=ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)
            @callback_type
            def close_windows(hwnd,_):
                owner=ctypes.c_ulong()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd),ctypes.byref(owner))
                if owner.value==pid: user32.PostMessageW(ctypes.c_void_p(hwnd),0x0010,0,0)
                return True
            user32.EnumWindows(close_windows,0)
            end=time.monotonic()+20
            while (root/'.instance.lock').exists() and time.monotonic()<end: time.sleep(.25)
            if (root/'.instance.lock').exists():
                # Qt offscreen has no normal window handle; stop only the isolated fixture process.
                subprocess.run(['taskkill','/PID',str(pid),'/T','/F'],capture_output=True,timeout=20)
                (root/'.instance.lock').unlink(missing_ok=True)
            result=wait_result(root)
            assert result['outcome']=='restored',result
            assert json.loads(prefs.read_text())['operations']==7
            assert sentinel.read_text()=='keep'
            assert profile.read_bytes()==profile_bytes
            assert garage.read_bytes()==garage_bytes
            print('Published baseline upgrade, exact payload, compiled maintenance, backup restore, intentional recovery and real normal-mode relaunch passed.')
        finally: server.close()
if __name__=='__main__': main()
