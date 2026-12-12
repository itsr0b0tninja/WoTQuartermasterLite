"""Portable, official-only updater. Transaction/helper/health design adapted from Full.
A verified staged bundle is approved for next startup. No permanent helper.
"""
from __future__ import annotations
import hashlib
import logging
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from .foundation import VERSION, unsafe
from .modules import (API, Store, asset, checked_path, fingerprint, module_entry, order,
    parse_json, read_limited, save_json, unpack, version, MAX_PACKAGE, MAX_MANIFEST)

EXE='WoTQuartermasterLite.exe'
MAX_EXE=200*1024**2
TOKEN=re.compile(r'[a-f0-9]{32}\Z')
INTERVAL=86400

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def rootpath(root,*parts):
    return checked_path(Path(root),'updates',*parts)

def load(path):
    return parse_json(read_limited(path,MAX_MANIFEST))

def phase(tx,value=None):
    path=checked_path(tx,'state.json')
    if value is not None:
        save_json(path,{'phase':value})
        return value
    return load(path)['phase']

def txpath(root,token):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):
        raise ValueError('Invalid transaction ID')
    return rootpath(root,'tx-'+token)

def pending(root):
    p=rootpath(root,'pending.json')
    if not p.exists(): return None
    obj=load(p)
    if not isinstance(obj,dict) or not TOKEN.fullmatch(obj.get('token','')) or not re.fullmatch(r'[a-f0-9]{64}',obj.get('digest','')):
        raise ValueError('Invalid pending update')
    return obj

def read_plan(root,token):
    pointer=pending(root)
    if not pointer or pointer['token']!=token:
        raise ValueError('No matching pending transaction')
    tx=txpath(root,token)
    obj=load(checked_path(tx,'plan.json'))
    if digest(obj)!=pointer['digest'] or obj.get('token')!=token:
        raise ValueError('Staged update metadata changed')
    version(obj['old_app']); version(obj['new_app'])
    app=obj['app']
    if app:
        asset(app,EXE,MAX_EXE)
        if app['version']!=obj['new_app'] or version(obj['new_app'])<=version(obj['old_app']):
            raise ValueError('Invalid app update')
    elif obj['old_app']!=obj['new_app']:
        raise ValueError('Missing app payload')
    for field in ('old','new','changes'):
        entries=obj[field]
        if not isinstance(entries,dict) or len(entries)>64:
            raise ValueError('Invalid module transaction')
        for mid,e in entries.items():
            module_entry(e)
            if mid!=e['id']:
                raise ValueError('Module identity mismatch')
    for mid,e in obj['changes'].items():
        if obj['new'].get(mid)!=e or (mid in obj['old'] and version(e['version'])<=version(obj['old'][mid]['version'])):
            raise ValueError('Invalid module change')
    if obj['old']|obj['changes']!=obj['new']:
        raise ValueError('Invalid coordinated module set')
    order(obj['new'])
    if not all(compatible_with(e,obj['new_app']) for e in obj['new'].values()):
        raise ValueError('Incompatible staged components')
    if not app and not obj['changes']:
        raise ValueError('Empty update')
    expected=obj['runner']
    if type(expected.get('size')) is not int or not 0<expected['size']<=MAX_EXE or not re.fullmatch(r'[a-f0-9]{64}',expected.get('sha256','')):
        raise ValueError('Invalid recovery executable fingerprint')
    return obj

def compatible_with(e,app):
    return e['module_api']==API and version(e['min_app_version'])<=version(app)

def choose_updates(app,remote,installed,current=VERSION):
    """Select newer compatible components as a single coherent graph; no downgrades."""
    target=current; desktop=None
    if app is not None:
        asset(app,EXE,MAX_EXE)
        if version(app['version'])>version(current):
            desktop=app; target=app['version']
    chosen=dict(installed); changes={}
    def choose(mid,required=False):
        old=chosen.get(mid); e=remote.get(mid)
        if not e or not compatible_with(e,target):
            if required and old is None:
                raise ValueError('Compatible dependency unavailable: '+mid)
            return
        if old is None or version(e['version'])>version(old['version']):
            changes[mid]=e; chosen[mid]=e
    for mid in remote:
        if mid in installed or remote[mid]['required']:
            choose(mid)
    for _ in range(len(remote)+1):
        before=len(changes)
        for e in list(chosen.values()):
            for dep in e['dependencies']:
                mid=dep['id']
                if mid not in chosen or version(chosen[mid]['version'])<version(dep['min_version']):
                    choose(mid,True)
                    if mid not in chosen or version(chosen[mid]['version'])<version(dep['min_version']):
                        raise ValueError('Compatible dependency unavailable: '+mid)
        if len(changes)==before: break
    order(chosen)
    if not all(compatible_with(e,target) for e in chosen.values()):
        raise ValueError('Installed component incompatible with proposed update')
    return {'old_app':current,'new_app':target,'app':desktop,'old':dict(installed),'new':chosen,'changes':changes}

def bundle_key(plan):
    return digest({'app':plan['app'],'changes':plan['changes']})

def item_name(e):
    return e['url'].rsplit('/',1)[1]

def file_matches(p,e,limit=MAX_EXE):
    try:
        return fingerprint(p,limit)==(e['size'],e['sha256'])
    except (OSError,ValueError):
        return False

def fp_record(path):
    n,h=fingerprint(path,MAX_EXE)
    return {'size':n,'sha256':h}

def copy_atomic(source,dest,cancel=None):
    if unsafe(source) or unsafe(dest):
        raise ValueError('Unsafe copy path')
    fd,name=tempfile.mkstemp(prefix='.copy-',dir=dest.parent)
    temp=Path(name)
    try:
        with os.fdopen(fd,'wb') as out,source.open('rb') as inp:
            for block in iter(lambda:inp.read(1024*1024),b''):
                if cancel and cancel.is_set():
                    raise InterruptedError('Cancelled')
                out.write(block)
            out.flush(); os.fsync(out.fileno())
        deadline=time.monotonic()+25
        while True:
            try: os.replace(temp,dest); break
            except PermissionError:
                if time.monotonic()>=deadline: raise
                time.sleep(.25)
    finally:
        temp.unlink(missing_ok=True)

def can_install(root):
    return os.name=='nt' and getattr(sys,'frozen',False) and Path(sys.executable).resolve()==checked_path(Path(root),EXE).resolve()

def stage(root,plan,store,transport,cancel,status,smoke=False):
    """Keep fully verified payloads on cancellation; never alter live files."""
    root=Path(root)
    if pending(root): raise ValueError('An update is already ready')
    if store.installed()!=plan['old']:
        raise ValueError('Installed modules changed; check again')
    exe=checked_path(root,EXE)
    runner_fp=fp_record(exe)
    key=bundle_key(plan); token=key[:32]; tx=txpath(root,token)
    tx.mkdir(exist_ok=True)
    payload=checked_path(tx,'payload'); payload.mkdir(exist_ok=True)
    phase(tx,'staging')
    checked_path(tx,'healthy.json').unlink(missing_ok=True)
    checked_path(tx,'manual.json').unlink(missing_ok=True)
    checked_path(tx,'manual-runner.exe').unlink(missing_ok=True)
    items=([plan['app']] if plan['app'] else [])+list(plan['changes'].values())
    total=sum(e['size'] for e in items); done=0; last_progress=0.0
    def progress(name,n,size):
        nonlocal last_progress
        now=time.monotonic()
        if n==size or now-last_progress>=.1:
            status('Downloading '+name,done+n,total); last_progress=now
    for e in items:
        if cancel.is_set(): raise InterruptedError('Cancelled')
        name=item_name(e); dest=checked_path(payload,name)
        if not file_matches(dest,e):
            dest.unlink(missing_ok=True)
            partial=checked_path(payload,name+'.part')
            for attempt in range(2):
                partial.unlink(missing_ok=True)
                try:
                    transport.download(e,partial,cancel,lambda n,t:progress(name,n,t))
                    if not file_matches(partial,e): raise ValueError('Checksum mismatch')
                    os.replace(partial,dest); break
                except Exception:
                    partial.unlink(missing_ok=True)
                    if cancel.is_set() or attempt==1: raise
                    status('Download failed — retrying',done,total)
        done+=e['size']; status('Verifying '+name,done,total)
        if name==EXE:
            with dest.open('rb') as inp:
                if inp.read(2)!=b'MZ': raise ValueError('Invalid Windows executable')
        else:
            with tempfile.TemporaryDirectory(prefix='verify-',dir=tx) as scratch:
                unpack(dest,Path(scratch),e,cancel)
    if cancel.is_set(): raise InterruptedError('Cancelled')
    runner=checked_path(tx,'runner.exe')
    if not file_matches(runner,runner_fp):
        copy_atomic(exe,runner,cancel)
    if not file_matches(runner,runner_fp): raise ValueError('Recovery executable copy failed')
    if cancel.is_set(): raise InterruptedError('Cancelled')
    obj=plan|{'token':token,'runner':runner_fp,'smoke':bool(smoke)}
    save_json(checked_path(tx,'plan.json'),obj)
    phase(tx,'prepared')
    save_json(rootpath(root,'pending.json'),{'token':token,'digest':digest(obj)})
    return token

def verify_prepared(root,plan,store):
    tx=txpath(root,plan['token']); payload=checked_path(tx,'payload')
    if not file_matches(checked_path(tx,'runner.exe'),plan['runner']):
        raise ValueError('Recovery executable verification failed')
    if not file_matches(checked_path(root,EXE),plan['runner']):
        raise ValueError('Application changed after approval')
    if store.installed()!=plan['old']:
        raise ValueError('Installed modules changed after approval')
    for e in ([plan['app']] if plan['app'] else [])+list(plan['changes'].values()):
        if not file_matches(checked_path(payload,item_name(e)),e):
            raise ValueError('Staged update integrity failure')
    for e in plan['changes'].values():
        if store.location(e).exists() or store.trust_path(e).exists():
            raise ValueError('Target version already exists; refusing replacement')

def apply(root,plan,store):
    tx=txpath(root,plan['token']); payload=checked_path(tx,'payload')
    cancel=threading.Event()
    # New versions are separate directories; only the registry selects the active version.
    for mid in order(plan['new']):
        if mid not in plan['changes']: continue
        e=plan['changes'][mid]; dest=store.location(e)
        dest.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='apply-',dir=tx) as scratch:
            folder=Path(scratch)/'module'; folder.mkdir()
            hashes=unpack(checked_path(payload,item_name(e)),folder,e,cancel)
            os.replace(folder,dest)
            save_json(store.trust_path(e),{'entry':e,'files':hashes})
    store.write_registry(plan['new'])
    if plan['app']:
        copy_atomic(checked_path(payload,EXE),checked_path(root,EXE))
        if not file_matches(checked_path(root,EXE),plan['app']):
            raise ValueError('Installed EXE verification failed')

def restore(root,plan,store):
    tx=txpath(root,plan['token']); runner=checked_path(tx,'runner.exe')
    if not file_matches(runner,plan['runner']):
        raise ValueError('Recovery executable damaged')
    if not file_matches(checked_path(root,EXE),plan['runner']):
        copy_atomic(runner,checked_path(root,EXE))
    if not file_matches(checked_path(root,EXE),plan['runner']):
        raise ValueError('Recovery executable restore failed')
    for e in plan['old'].values():
        store.verify(load(store.trust_path(e)))
    store.write_registry(plan['old'])
    for e in plan['changes'].values():
        store.trust_path(e).unlink(missing_ok=True)
        dest=store.location(e)
        if dest.exists(): shutil.rmtree(dest)
    if store.installed()!=plan['old']:
        raise ValueError('Previous module selection could not be restored')

def result(root,plan,status,message):
    save_json(rootpath(root,'result.json'),{'token':plan['token'],'bundle':bundle_key(plan),
        'status':status,'message':str(message)[:500],'version':plan['new_app'] if status=='success' else plan['old_app'],'time':time.time()})

def previous_result(root):
    try:
        obj=load(rootpath(root,'result.json'))
        if obj.get('outcome')=='restored': obj['status']='restored'
        return obj
    except (OSError,ValueError): return {}

def launch(root,exe,*args):
    env=os.environ.copy(); env['PYINSTALLER_RESET_ENVIRONMENT']='1'
    command=[str(exe),*(['--root',str(root),*args] if args else [])]
    return subprocess.Popen(command,cwd=str(root),env=env,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

def manual_marker(root,plan):
    tx=txpath(root,plan['token']); marker=checked_path(tx,'manual.json')
    if not marker.exists(): return None
    obj=load(marker)
    if obj!={'schema':1,'digest':digest(plan),'normal':obj.get('normal')} or type(obj.get('normal')) is not bool:
        raise ValueError('Invalid manual recovery request')
    if not file_matches(checked_path(tx,'manual-runner.exe'),plan['app'] or plan['runner']):
        raise ValueError('Manual recovery helper verification failed')
    return obj

def start_helper(root,token):
    if not can_install(root): raise ValueError('Run the portable Windows EXE with its original filename')
    p=read_plan(root,token); manual=manual_marker(root,p)
    runner=checked_path(txpath(root,token),'manual-runner.exe' if manual else 'runner.exe')
    if not file_matches(runner,(p['app'] or p['runner']) if manual else p['runner']): raise ValueError('Recovery executable damaged')
    return launch(root,runner,'--update-helper',token)

def stop_child(proc):
    if proc and proc.poll() is None:
        subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        proc.wait(timeout=20)

def prune(root,plan,store):
    """Retain active + immediately preceding version; cleanup is best effort."""
    tx=txpath(root,plan['token'])
    old_pointer=rootpath(root,'previous.json')
    app_pointer=rootpath(root,'previous-app.json')
    save_json(old_pointer,{'token':plan['token']})
    if plan['app']:
        save_json(app_pointer,{'token':plan['token']})
    keep_tx={plan['token']}
    try:
        t=load(app_pointer).get('token')
        if isinstance(t,str) and TOKEN.fullmatch(t): keep_tx.add(t)
    except (OSError,ValueError,AttributeError): pass
    for folder in rootpath(root).glob('tx-*'):
        t=folder.name[3:]
        if not TOKEN.fullmatch(t) or t in keep_tx or unsafe(folder) or not folder.is_dir(): continue
        try:
            if phase(folder) in ('committed','rolled-back','abandoned','staging'):
                shutil.rmtree(folder,ignore_errors=True)
        except (OSError,ValueError,KeyError): pass
    shutil.rmtree(checked_path(tx,'payload'),ignore_errors=True)
    for mid,e in plan['changes'].items():
        keep={e['version']}
        if mid in plan['old']: keep.add(plan['old'][mid]['version'])
        parent=store.location(e).parent
        for p in parent.iterdir():
            try: version(p.name)
            except ValueError: continue
            if p.name in keep or unsafe(p) or not p.is_dir(): continue
            trust=checked_path(store.trust,mid+'-'+p.name+'.json')
            trust.unlink(missing_ok=True); shutil.rmtree(p,ignore_errors=True)

def helper(root,token):
    """Runs from staged runner.exe; owns recovery until the new process confirms health."""
    from PySide6.QtCore import QLockFile
    from .foundation import validate_root,setup_logging
    root=validate_root(root); tx=txpath(root,token)
    if Path(sys.executable).resolve() not in (checked_path(tx,'runner.exe').resolve(),checked_path(tx,'manual-runner.exe').resolve()):
        return 2
    guard=QLockFile(str(rootpath(root,'.update.lock')))
    if not guard.tryLock(0): return 3
    instance=QLockFile(str(root/'.instance.lock')); locked=False; proc=None; mutated=False; plan=None; log=None
    try:
        plan=read_plan(root,token)
        manual=manual_marker(root,plan)
        expected_runner=checked_path(tx,'manual-runner.exe' if manual else 'runner.exe')
        if Path(sys.executable).resolve()!=expected_runner.resolve(): raise ValueError('Unexpected recovery helper')
        if not file_matches(checked_path(tx,'runner.exe'),plan['runner']):
            raise ValueError('Runner verification failed')
        if not instance.tryLock(45000): raise ValueError('Application did not release lock')
        locked=True; log=setup_logging(root); store=Store(root,log)
        state=phase(tx)
        if manual:
            if state!='applying': raise ValueError('Unexpected manual recovery state')
            mutated=True
            restore(root,plan,store)
            phase(tx,'rolled-back')
            # Older EXEs understand failed as a hold on the identical bundle. Keep that
            # legacy wire value only when restoring a pre-0.1.4 version; outcome records success.
            # Mark its obsolete failure notice seen so deliberate recovery is not announced as failure.
            legacy=version(plan['old_app'])<(0,1,4)
            status='failed' if legacy else 'restored'
            outcome={'token':token,'bundle':bundle_key(plan),'status':status,'outcome':'restored',
                'message':'Previous working version restored at user request.','version':plan['old_app'],'time':time.time()}
            save_json(rootpath(root,'result.json'),outcome)
            if legacy: save_json(rootpath(root,'notice.json'),{'notice':str(token)+':'+status+':'+str(outcome['time'])})
            rootpath(root,'pending.json').unlink(missing_ok=True)
            checked_path(tx,'manual.json').unlink(missing_ok=True)
            log.info('UPDATE_MANUAL_RESTORED %s',plan['old_app'])
            logging.shutdown(); instance.unlock(); locked=False
            if manual['normal']:
                launch(root,checked_path(root,EXE))
            else:
                restored=launch(root,checked_path(root,EXE),'--smoke-test')
                if restored.wait(timeout=120)!=0: raise RuntimeError('Restored application smoke failed')
            return 0
        if state in ('applying','health'):
            mutated=True
            raise ValueError('Interrupted installation — restoring previous software')
        if state!='prepared': raise ValueError('Unexpected update state')
        verify_prepared(root,plan,store)
        phase(tx,'applying'); mutated=True
        apply(root,plan,store)
        phase(tx,'health')
        instance.unlock(); locked=False
        proc=launch(root,checked_path(root,EXE),'--update-health',token)
        deadline=time.monotonic()+150
        while time.monotonic()<deadline:
            ack=checked_path(tx,'healthy.json')
            if ack.exists() and proc.poll() is None and load(ack)=={'token':token,'version':plan['new_app']}:
                phase(tx,'committed')
                result(root,plan,'success','Update installed successfully')
                rootpath(root,'pending.json').unlink(missing_ok=True)
                log.info('UPDATE_SUCCESS %s',plan['new_app'])
                try: prune(root,plan,store)
                except Exception: log.exception('UPDATE_CLEANUP_FAILED')
                return 0
            if proc.poll() is not None: break
            time.sleep(.25)
        raise ValueError('Updated application did not confirm healthy startup')
    except Exception as exc:
        try:
            if log: log.exception('UPDATE_MANUAL_RECOVERY_FAILED' if locals().get('manual') else 'UPDATE_FAILED')
            if plan is None: raise
            # A live application's lock is never bypassed.
            if mutated:
                stop_child(proc)
                if not locked:
                    if not instance.tryLock(45000): raise ValueError('Cannot acquire rollback lock')
                    locked=True
                store=Store(root,log or setup_logging(root))
                restore(root,plan,store)
            elif not locked:
                return 2
            phase(tx,'rolled-back' if mutated else 'abandoned')
            result(root,plan,'failed',exc)
            rootpath(root,'pending.json').unlink(missing_ok=True)
            logging.shutdown()
            if locked: instance.unlock(); locked=False
            if plan['smoke']:
                restored=launch(root,checked_path(root,EXE),'--smoke-test')
                if restored.wait(timeout=120)!=0:
                    raise RuntimeError('Restored application smoke test failed')
            else:
                launch(root,checked_path(root,EXE))
            return 1
        except Exception as recovery:
            if log: log.exception('UPDATE_RECOVERY_BLOCKED')
            if plan is not None:
                try: result(root,plan,'recovery-blocked',recovery)
                except Exception: pass
            return 4
    finally:
        logging.shutdown()
        if locked: instance.unlock()
        guard.unlock()

def startup_gate(root,health_token=None):
    p=pending(root)
    if not p:
        if health_token: raise ValueError('No pending health transaction')
        return True
    tx=txpath(root,p['token'])
    state=phase(tx)
    try:
        plan=read_plan(root,p['token'])
    except Exception as exc:
        if health_token or state!='prepared': raise
        # No live mutation has started. Keep the suspect files for diagnosis.
        save_json(rootpath(root,'result.json'),{'token':p['token'],'bundle':None,
            'status':'failed','message':str(exc)[:500],'version':VERSION,'time':time.time()})
        phase(tx,'abandoned'); rootpath(root,'pending.json').unlink(missing_ok=True)
        return True
    if health_token:
        if health_token!=p['token'] or phase(tx)!='health' or VERSION!=plan['new_app']:
            raise ValueError('Unexpected update health request')
        return True
    state=phase(tx)
    if state in ('committed','rolled-back','abandoned'):
        rootpath(root,'pending.json').unlink(missing_ok=True)
        return True
    from PySide6.QtCore import QLockFile
    guard=QLockFile(str(rootpath(root,'.update.lock')))
    if not guard.tryLock(0): return False
    guard.unlock()
    try:
        start_helper(root,p['token'])
    except Exception as exc:
        if state!='prepared': raise
        result(root,plan,'failed',exc)
        phase(tx,'abandoned'); rootpath(root,'pending.json').unlink(missing_ok=True)
        return True
    return False

def confirm_health(root,token,runtime,window):
    plan=read_plan(root,token)
    if phase(txpath(root,token))!='health' or VERSION!=plan['new_app'] or not window.isVisible():
        raise ValueError('Invalid health state')
    if runtime.failed or any(mid not in runtime.loaded or runtime.loaded[mid]['version']!=e['version'] for mid,e in plan['new'].items()):
        raise ValueError('Updated module registration failed')
    save_json(checked_path(txpath(root,token),'healthy.json'),{'token':token,'version':VERSION})
    return plan

def due(last_attempt,now=None):
    return (time.time() if now is None else now)-last_attempt>=INTERVAL


def previous_plan(root,store):
    """Only the last successful compatible transaction is eligible for manual recovery."""
    if pending(root): raise ValueError('An approved update is already pending')
    pointer=load(rootpath(root,'previous.json'))
    token=pointer['token']; tx=txpath(root,token)
    if phase(tx)!='committed': raise ValueError('No previous working update available')
    plan=load(checked_path(tx,'plan.json'))
    if plan.get('token')!=token or bundle_key(plan)[:32]!=token or plan['new_app']!=VERSION:
        raise ValueError('Previous update does not match this version')
    if store.installed()!=plan['new']: raise ValueError('Installed modules changed since update')
    if not file_matches(checked_path(tx,'runner.exe'),plan['runner']): raise ValueError('Previous executable not verified')
    if not file_matches(checked_path(root,EXE),plan['app'] or plan['runner']): raise ValueError('Current executable changed')
    order(plan['old'])
    for e in plan['old'].values():
        if not compatible_with(e,plan['old_app']): raise ValueError('Previous component incompatible')
        store.verify(load(store.trust_path(e)))
    return plan

def prepare_previous(root,store,normal=True):
    """Use the current verified EXE as the temporary manual recovery helper."""
    plan=previous_plan(root,store)
    tx=txpath(root,plan['token'])
    runner=checked_path(tx,'manual-runner.exe')
    copy_atomic(checked_path(root,EXE),runner)
    if not file_matches(runner,plan['app'] or plan['runner']): raise ValueError('Manual recovery helper integrity failure')
    try:
        save_json(checked_path(tx,'manual.json'),{'schema':1,'digest':digest(plan),'normal':bool(normal)})
        phase(tx,'applying')
        save_json(rootpath(root,'pending.json'),{'token':plan['token'],'digest':digest(plan)})
        read_plan(root,plan['token'])
    except Exception:
        rootpath(root,'pending.json').unlink(missing_ok=True)
        phase(tx,'committed')
        checked_path(tx,'manual.json').unlink(missing_ok=True)
        runner.unlink(missing_ok=True)
        raise
    return plan
