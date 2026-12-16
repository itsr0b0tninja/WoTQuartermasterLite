"""Bounded local settings backup, storage and diagnostics; no network or game data."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import zipfile
import platform
from .foundation import (Settings, atomic_text, parse_settings, unsafe, clean, log_paths, FOLDERS, VERSION)
from .modules import checked_path, parse_json, save_json, read_limited, ID, MAX_MANIFEST
from .accounts import validate_backup_file
from .garage import LIMIT as GARAGE_LIMIT,filename as garage_filename,validate_saved
from .corrections import FILE as CORRECTIONS_FILE,validate_backup as validate_corrections

INTERVAL=86400
MAX_TOTAL=64*1024**2
MAX_FILES=323
BACKUP='latest.qbackup'
def backup_path(root): return checked_path(Path(root),'backups',BACKUP)
GARAGE_NAME=re.compile(r'accounts/((?:eu|na|asia)-[a-f0-9]{24})\.garage\.json\Z')
def file_limit(name):return GARAGE_LIMIT if GARAGE_NAME.fullmatch(name) else MAX_MANIFEST
def allowed(name):
    return name in ('settings.ini','database/'+CORRECTIONS_FILE) or bool(re.fullmatch(r'components/module_preferences/[a-z][a-z0-9_]{0,39}\.json',name)) or name=='accounts/index.json' or bool(GARAGE_NAME.fullmatch(name)) or bool(re.fullmatch(r'accounts/(eu|na|asia)-[a-f0-9]{24}\.json',name))
def source_files(root):
    root=Path(root)
    paths=[checked_path(root,'settings.ini')]
    prefs=checked_path(root,'components','module_preferences')
    if prefs.exists(): paths.extend(sorted(prefs.glob('*.json')))
    accounts=checked_path(root,'accounts');index=checked_path(accounts,'index.json')
    if index.exists():
        meta=validate_backup_file('accounts/index.json',read_limited(index));paths.append(index)
        for key in sorted(meta['profiles']):
            p=checked_path(accounts,key+'.json')
            profile=validate_backup_file('accounts/'+key+'.json',read_limited(p));paths.append(p)
            if profile['preferences'].get('garage_saved'):
                paths.append(checked_path(accounts,garage_filename(key)))
    correction=checked_path(root,'database',CORRECTIONS_FILE)
    if correction.exists():paths.append(correction)
    if len(paths)>MAX_FILES: raise ValueError('Too many preference files')
    data={}; total=0
    for path in paths:
        name=path.relative_to(root).as_posix()
        if not allowed(name) or unsafe(path) or not path.is_file(): raise ValueError('Unsafe backup source')
        size=path.stat().st_size
        if size>file_limit(name) or total+size>MAX_TOTAL: raise ValueError('Backup size exceeded')
        raw=path.read_bytes(); total+=len(raw)
        validate(name,raw); data[name]=raw
    validate_accounts(data)
    return data
def validate(name,data):
    if not allowed(name) or len(data)>file_limit(name): raise ValueError('Invalid backup file')
    if name=='settings.ini': parse_settings(data.decode('utf-8'))
    elif GARAGE_NAME.fullmatch(name):validate_saved(parse_json(data),GARAGE_NAME.fullmatch(name).group(1))
    elif name.startswith('accounts/'):validate_backup_file(name,data)
    elif name=='database/'+CORRECTIONS_FILE:validate_corrections(data)
    elif not isinstance(parse_json(data),dict): raise ValueError('Invalid preferences')
def validate_accounts(data):
    if 'accounts/index.json' not in data:
        if any(n.startswith('accounts/') for n in data):raise ValueError('Missing account index')
        return
    index=validate_backup_file('accounts/index.json',data['accounts/index.json'])
    expected={'accounts/index.json'}
    for key in index['profiles']:
        name='accounts/'+key+'.json';expected.add(name)
        if name not in data:raise ValueError('Incomplete account backup')
        p=validate_backup_file(name,data[name])
        if p['preferences'].get('garage_saved'):
            gn='accounts/'+garage_filename(key);expected.add(gn)
            if gn not in data:raise ValueError('Incomplete garage backup')
            validate_saved(parse_json(data[gn]),key,p['created'])
    if {n for n in data if n.startswith('accounts/')}!=expected:raise ValueError('Incomplete or unrelated account backup')
def inspect_backup(path):
    if unsafe(path) or not path.is_file() or path.stat().st_size>MAX_TOTAL+MAX_MANIFEST: raise ValueError('Invalid backup')
    with zipfile.ZipFile(path) as z:
        infos=z.infolist(); names=[i.filename for i in infos]
        if len(infos)>MAX_FILES+1 or len(names)!=len(set(names)) or 'manifest.json' not in names: raise ValueError('Invalid backup entries')
        if sum(i.file_size for i in infos)>MAX_TOTAL+MAX_MANIFEST or any(i.file_size>file_limit(i.filename) for i in infos): raise ValueError('Backup size limit')
        meta=parse_json(z.read('manifest.json'))
        if meta.get('format') not in ('lite-preferences-v1','lite-profiles-v2','lite-local-v3','lite-garage-v4') or not isinstance(meta.get('created'),(int,float)): raise ValueError('Unsupported backup')
        files=meta['files']
        if set(names)!=(set(files)|{'manifest.json'}) or 'settings.ini' not in files: raise ValueError('Invalid manifest')
        data={}
        for name,e in files.items():
            if not allowed(name): raise ValueError('Unsafe backup path')
            raw=z.read(name)
            if e!={'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}: raise ValueError('Backup checksum mismatch')
            validate(name,raw); data[name]=raw
        validate_accounts(data)
        return meta,data
def backup_due(root,now=None):
    try: meta,_=inspect_backup(backup_path(root)); created=meta['created']
    except Exception: return True
    now=time.time() if now is None else now
    return now-created>=INTERVAL or created>now+60
def create_backup(root,now=None):
    data=source_files(root); path=backup_path(root)
    meta={'format':'lite-garage-v4' if any(GARAGE_NAME.fullmatch(k) for k in data) else 'lite-local-v3' if 'database/'+CORRECTIONS_FILE in data else 'lite-profiles-v2' if 'accounts/index.json' in data else 'lite-preferences-v1','created':time.time() if now is None else now,
          'files':{k:{'size':len(v),'sha256':hashlib.sha256(v).hexdigest()} for k,v in data.items()}}
    fd,name=tempfile.mkstemp(prefix='.backup-',dir=path.parent); os.close(fd); temp=Path(name)
    try:
        with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('manifest.json',json.dumps(meta,allow_nan=False))
            for k,v in data.items(): z.writestr(k,v)
        assert inspect_backup(temp)[0]==meta
        os.replace(temp,path)
        return meta
    finally: temp.unlink(missing_ok=True)
def restore_marker(root): return checked_path(Path(root),'backups','restore.json')
def stage_restore(root):
    path=backup_path(root); inspect_backup(path)
    save_json(restore_marker(root),{'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
def apply_restore(root):
    marker=restore_marker(root)
    if not marker.exists(): return False
    path=backup_path(root); meta,data=inspect_backup(path)
    if parse_json(read_limited(marker))!={'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}: raise ValueError('Backup changed since approval')
    # Snapshot current settings/preferences only, in bounded memory; validate before touching live data.
    root=Path(root); dest={k:checked_path(root,*k.split('/')) for k in data}
    before={k:(p.read_bytes() if p.exists() and p.is_file() and p.stat().st_size<=file_limit(k) else None) for k,p in dest.items()}
    if any(p.exists() and before[k] is None for k,p in dest.items()): raise ValueError('Invalid live restore target')
    # On interruption the marker remains; the same verified snapshot is reapplied next startup.
    try:
        for k,raw in data.items():
            p=dest[k]; p.parent.mkdir(parents=True,exist_ok=True); atomic_text(p,raw.decode('utf-8'))
        atomic_text(checked_path(root,'settings.lastgood.ini'),data['settings.ini'].decode('utf-8'))
        marker.unlink()
    except Exception:
        for k,raw in before.items():
            p=dest[k]
            if raw is None: p.unlink(missing_ok=True)
            else:
                fd,name=tempfile.mkstemp(prefix='.restore-',dir=p.parent)
                try:
                    with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
                    os.replace(name,p)
                finally: Path(name).unlink(missing_ok=True)
        raise
    return True
def storage(root):
    root=Path(root); result={}
    for name in FOLDERS:
        total=0
        for folder,dirs,files in os.walk(checked_path(root,name),followlinks=False):
            p=Path(folder); dirs[:]=[d for d in dirs if not unsafe(p/d)]
            for file in files:
                q=p/file
                if not unsafe(q) and q.is_file(): total+=q.stat().st_size
        result[name]=total
    result['application']=sum(p.stat().st_size for p in root.iterdir() if p.is_file() and not unsafe(p))
    return result
def clear_cache(root):
    # Only known scratch directories left by official module downloads; do not touch unknown future caches.
    p=checked_path(Path(root),'cache')
    for q in p.iterdir():
        if q.name.startswith('module-') and q.is_dir() and not unsafe(q): shutil.rmtree(q)
def clear_redundant(root):
    from .updater import rootpath, pending, load, phase, TOKEN
    if pending(root): raise ValueError('An approved update is pending')
    keep=set()
    for name in ('previous.json','previous-app.json'):
        p=rootpath(root,name)
        if p.exists():
            t=load(p).get('token')
            if not isinstance(t,str) or not TOKEN.fullmatch(t): raise ValueError('Invalid recovery pointer')
            keep.add(t)
    removed=0; skipped=0
    for q in rootpath(root).glob('tx-*'):
        if q.name[3:] in keep or unsafe(q) or not q.is_dir(): continue
        if not TOKEN.fullmatch(q.name[3:]): continue
        try:
            state=phase(q)
        except (OSError,ValueError,KeyError,TypeError):
            skipped+=1; continue  # Unknown transaction: do not delete or trust it.
        if state not in ('committed','rolled-back','abandoned','staging'):
            skipped+=1; continue
        try: shutil.rmtree(q); removed+=1
        except OSError: skipped+=1
    return removed,skipped
def recent_logs(root,limit=200,bytes_limit=256*1024):
    lines=[]; remaining=bytes_limit
    for p in sorted(log_paths(root),key=lambda x:x.stat().st_mtime,reverse=True):
        if remaining<=0: break
        with p.open('rb') as f:
            size=p.stat().st_size; n=min(size,remaining); f.seek(size-n)
            raw=f.read(n); remaining-=len(raw)
        batch=raw.decode('utf-8',errors='replace').splitlines()
        if n<size and batch: batch=batch[1:]
        lines=batch+lines
        if len(lines)>=limit: break
    return '\n'.join(clean(line) for line in lines[-limit:])
def export_logs(root,target):
    # Stream sanitized text, no raw credentials or paths, no full file load.
    target=Path(target)
    if unsafe(target) or target.resolve() in {p.resolve() for p in log_paths(root)}: raise ValueError('Unsafe export path')
    fd,name=tempfile.mkstemp(prefix='.export-',dir=target.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as out:
            for p in sorted(log_paths(root),key=lambda x:x.stat().st_mtime):
                with p.open('r',encoding='utf-8',errors='replace') as inp:
                    for line in inp: out.write(clean(line.rstrip('\r\n'))+'\n')
            out.flush(); os.fsync(out.fileno())
        os.replace(name,target)
    finally: Path(name).unlink(missing_ok=True)
def summary(root,loaded,failed,update,database='Not available',connector='Not available'):
    from .updater import previous_result
    return '\n'.join(['Quartermaster Lite diagnostics','Application: '+VERSION,
        'Operating system: '+platform.system()+' '+platform.release()+' '+platform.machine(),
        'Loaded modules: '+', '.join(mid+' '+e['version'] for mid,e in loaded.items()),
        'Failed modules: '+', '.join(str(x) for x in failed),
        'Update status: '+clean(update),'Last update result: '+str(previous_result(root).get('status','None')),
        'Connector: '+clean(connector),'Database: '+clean(database),
        'Recent warnings/errors:', '\n'.join(l for l in recent_logs(root,100).splitlines() if ' WARNING ' in l or ' ERROR ' in l)[-4000:]])
