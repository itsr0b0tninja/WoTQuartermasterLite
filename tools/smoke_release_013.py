"""Test actual published baseline -> exact new release -> maintenance -> manual recovery."""
from pathlib import Path
import json
import shutil
import tempfile
from smoke_updates import Server,run,wait_result,hashfile

ROOT=Path(__file__).resolve().parents[1]
EXE='WoTQuartermasterLite.exe'
BASELINE='d3b73df4efc3ed3b97071faf802b52ac731d3dee12ede227beb52b4d6463d4c9'
DUMMY='c3153260b8583810f4a076b7bb33e5b8bec499cd2621a0c8fbd2362085c69cf1'

def main():
    old=ROOT/'accepted'; new=ROOT/'release-013'; new.mkdir()
    manifest=json.loads((ROOT/'components.json').read_text(encoding='utf-8'))
    assert manifest['app']['version']=='0.1.2' and manifest['app']['sha256']==BASELINE
    assert manifest['modules'][0]['version']=='0.1.1' and manifest['modules'][0]['sha256']==DUMMY
    assert hashfile(old/EXE)==BASELINE and hashfile(old/'dummy-0.1.1.qmodule')==DUMMY
    (old/'components.json').write_text(json.dumps(manifest),encoding='utf-8')
    shutil.copy2(ROOT/'dist'/EXE,new/EXE)
    shutil.copy2(old/'dummy-0.1.1.qmodule',new/'dummy-0.1.1.qmodule')
    newapp={'version':'0.1.3','description':'Settings, diagnostics, storage, backup and recovery.',
            'size':(new/EXE).stat().st_size,'sha256':hashfile(new/EXE),
            'url':'https://github.com/itsr0b0tninja/WoTQuartermasterLite/releases/download/v0.1.3/'+EXE}
    manifest['app']=newapp
    # Preserve exact accepted module metadata and existing installation trust record.
    (new/'components.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    (new/(EXE+'.sha256')).write_text(newapp['sha256']+'  '+EXE+'\n',encoding='ascii')
    with tempfile.TemporaryDirectory(prefix='Lite release 013 ') as t:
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
            result=wait_result(root); assert result['status']=='failed',result
            assert hashfile(exe)==BASELINE
            assert json.loads(prefs.read_text())['operations']==7
            assert sentinel.read_text()=='keep'
            assert json.loads((root/'modules/registry.json').read_text())['modules']['dummy']['version']=='0.1.1'
            assert not (root/'updates/pending.json').exists()
            print('Published baseline upgrade, exact payload, compiled maintenance, backup restore and manual previous-version recovery passed.')
        finally: server.close()
if __name__=='__main__': main()
