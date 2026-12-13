"""Official Lite modules: versioned ZIP packages, verified local store and runtime.
Trusted in-process extensions, NOT a security sandbox. No Full runtime dependency.
Version/JSON/path/atomic-write and download validation patterns adapted from Full.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import shutil
import stat
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import zipfile

from .foundation import VERSION, atomic_text, unsafe

REPO = 'itsr0b0tninja/WoTQuartermasterLite'
MANIFEST = 'https://raw.githubusercontent.com/' + REPO + '/main/components.json'
RELEASE = 'https://github.com/' + REPO + '/releases/download/'
API = 1
MAX_MANIFEST = 512 * 1024
MAX_PACKAGE = 32 * 1024**2
MAX_EXPANDED = 64 * 1024**2
MAX_FILES = 512
MAX_MODULES = 64
ID = re.compile(r'[a-z][a-z0-9_]{0,39}\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
VERSION_RE = re.compile(r'(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\Z')
ASSET_RE = re.compile(r'v[0-9]+\.[0-9]+\.[0-9]+/[A-Za-z0-9_.-]+\Z')
SEGMENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_. -]{0,119}\Z')
RESERVED = {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}

def version(value):
    if not isinstance(value,str) or not VERSION_RE.fullmatch(value):
        raise ValueError('Invalid three-part version')
    return tuple(map(int,value.split('.')))

def valid_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise ValueError('Invalid module ID')
    return value

def unique_object(pairs):
    obj={}
    for key,value in pairs:
        if key in obj:
            raise ValueError('Duplicate JSON field')
        obj[key]=value
    return obj

def parse_json(raw):
    return json.loads(raw, object_pairs_hook=unique_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid JSON constant')))

def save_json(path,obj):
    atomic_text(path,json.dumps(obj,sort_keys=True,indent=2,allow_nan=False)+'\n')

def checked_path(root,*parts):
    p=Path(root)
    if unsafe(p):
        raise ValueError('Unsafe root')
    for part in parts:
        p=p/part
        if unsafe(p):
            raise ValueError('Unsafe path: '+str(p.name))
    return p

def read_limited(path,limit=MAX_MANIFEST):
    if unsafe(path) or not path.is_file() or path.stat().st_size>limit:
        raise ValueError('Invalid or oversized file: '+path.name)
    with path.open('rb') as stream:
        data=stream.read(limit+1)
    if len(data)>limit:
        raise ValueError('File too large')
    return data

def fingerprint(path,limit=MAX_EXPANDED):
    if unsafe(path) or not path.is_file():
        raise ValueError('Invalid file')
    h=hashlib.sha256(); size=0
    with path.open('rb') as f:
        for block in iter(lambda:f.read(65536),b''):
            size+=len(block)
            if size>limit:
                raise ValueError('File too large')
            h.update(block)
    return size,h.hexdigest()

def asset(entry,filename,limit):
    if not isinstance(entry,dict):
        raise ValueError('Invalid asset')
    url=entry.get('url')
    if not isinstance(url,str) or not url.startswith(RELEASE):
        raise ValueError('Unofficial release URL')
    tail=url[len(RELEASE):]
    if not ASSET_RE.fullmatch(tail) or tail.rsplit('/',1)[1]!=filename:
        raise ValueError('Invalid release asset URL')
    if type(entry.get('size')) is not int or not 0<entry['size']<=limit:
        raise ValueError('Invalid asset size')
    if not isinstance(entry.get('sha256'),str) or not DIGEST.fullmatch(entry['sha256']):
        raise ValueError('Invalid SHA-256')

def module_entry(e):
    if not isinstance(e,dict):
        raise ValueError('Invalid module entry')
    mid=valid_id(e.get('id')); ver=e.get('version'); version(ver)
    version(e.get('min_app_version'))
    if type(e.get('module_api')) is not int or e['module_api']<1:
        raise ValueError('Invalid module API')
    for field in ('name','description'):
        if not isinstance(e.get(field),str) or not 0<len(e[field])<=512:
            raise ValueError('Invalid module '+field)
    if type(e.get('required')) is not bool:
        raise ValueError('Invalid required flag')
    deps=e.get('dependencies')
    if not isinstance(deps,list) or len(deps)>MAX_MODULES:
        raise ValueError('Invalid dependencies')
    seen=set()
    for dep in deps:
        if not isinstance(dep,dict):
            raise ValueError('Invalid dependency')
        d=valid_id(dep.get('id')); version(dep.get('min_version'))
        if d==mid or d in seen:
            raise ValueError('Duplicate or self dependency')
        seen.add(d)
    asset(e,mid+'-'+ver+'.qmodule',MAX_PACKAGE)
    return e

def order(entries):
    """Dependency-first order, rejecting unknown or cyclic dependencies."""
    pending=set(); done=set(); result=[]
    def visit(mid):
        if mid in pending:
            raise ValueError('Circular module dependency')
        if mid in done:
            return
        if mid not in entries:
            raise ValueError('Unknown module dependency: '+mid)
        pending.add(mid)
        for dep in entries[mid]['dependencies']:
            visit(dep['id'])
            if version(entries[dep['id']]['version'])<version(dep['min_version']):
                raise ValueError('Incompatible dependency: '+dep['id'])
        pending.remove(mid); done.add(mid); result.append(mid)
    for mid in entries:
        visit(mid)
    return result

def compatible(e):
    return e['module_api']==API and version(e['min_app_version'])<=version(VERSION)

def parse_manifest(raw):
    if len(raw)>MAX_MANIFEST:
        raise ValueError('Manifest too large')
    obj=parse_json(raw)
    if not isinstance(obj,dict) or type(obj.get('schema')) is not int or obj['schema']!=1:
        raise ValueError('Unsupported manifest schema')
    app=obj.get('app')
    if not isinstance(app,dict):
        raise ValueError('Missing application component')
    version(app.get('version'))
    asset(app,'WoTQuartermasterLite.exe',200*1024**2)
    modules=obj.get('modules')
    if not isinstance(modules,list) or len(modules)>MAX_MODULES:
        raise ValueError('Invalid module list')
    entries={}
    for e in modules:
        module_entry(e)
        if e['id'] in entries:
            raise ValueError('Duplicate module ID')
        entries[e['id']]=e
    order(entries)
    return entries

class Redirects(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        if u.scheme!='https' or u.username or u.password or u.port not in (None,443) or u.hostname not in (
            'github.com','raw.githubusercontent.com','release-assets.githubusercontent.com','objects.githubusercontent.com','github-releases.githubusercontent.com'):
            raise ValueError('Unofficial download redirect')
        if u.hostname=='github.com' and not newurl.startswith(RELEASE):
            raise ValueError('Unofficial GitHub release redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class Transport:
    """Production origin is fixed. Test transport is explicitly supplied by compiled smoke test."""
    def open(self,url):
        if url!=MANIFEST and not url.startswith(RELEASE):
            raise ValueError('Unofficial download origin')
        return build_opener(Redirects()).open(Request(url,headers={
            'User-Agent':'WoTQuartermasterLite/'+VERSION,'Accept-Encoding':'identity'}),timeout=6)

    def manifest(self):
        with self.open(MANIFEST) as response:
            raw=response.read(MAX_MANIFEST+1)
        entries=parse_manifest(raw)
        parsed=parse_json(raw); self.last_app=parsed['app']; self.last_connector=parsed.get('connector')
        return entries

    def download(self,entry,path,cancel,progress):
        h=hashlib.sha256(); size=0
        with self.open(entry['url']) as response, path.open('xb') as out:
            for block in iter(lambda:response.read(65536),b''):
                if cancel.is_set():
                    raise InterruptedError('Cancelled')
                size+=len(block)
                if size>entry['size']:
                    raise ValueError('Download exceeds declared size')
                out.write(block); h.update(block); progress(size,entry['size'])
            out.flush(); os.fsync(out.fileno())
        if size!=entry['size'] or h.hexdigest()!=entry['sha256']:
            raise ValueError('Module download checksum or size mismatch')

class SmokeTransport(Transport):
    """Explicit loopback smoke fixture; manifest SHA supplied by test runner.
    Never selected during normal application startup. No redirects.
    """
    def __init__(self,base,manifest_sha):
        u=urlsplit(base)
        if u.scheme!='http' or u.hostname!='127.0.0.1' or not u.port or u.path not in ('','/') or u.query or u.fragment or u.username or u.password:
            raise ValueError('Smoke fixture must be local loopback')
        if not DIGEST.fullmatch(manifest_sha or ''):
            raise ValueError('Missing trusted smoke manifest SHA')
        self.base=base.rstrip('/'); self.manifest_sha=manifest_sha

    def open(self,url):
        name='components.json' if url==MANIFEST else url.rsplit('/',1)[1]
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',name):
            raise ValueError('Invalid fixture name')
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):
                raise ValueError('Smoke fixture redirects prohibited')
        return build_opener(NoRedirect()).open(self.base+'/'+name,timeout=2)

    def manifest(self):
        with self.open(MANIFEST) as response:
            raw=response.read(MAX_MANIFEST+1)
        if hashlib.sha256(raw).hexdigest()!=self.manifest_sha:
            raise ValueError('Untrusted smoke manifest')
        entries=parse_manifest(raw)
        parsed=parse_json(raw); self.last_app=parsed['app']; self.last_connector=parsed.get('connector')
        return entries

def safe_name(name):
    if not isinstance(name,str) or '\\' in name or name.startswith('/') or len(name)>240:
        raise ValueError('Unsafe ZIP path')
    parts=name.split('/')
    if any(not SEGMENT.fullmatch(x) or x in ('.','..') or x.endswith(('.', ' ')) or x.split('.',1)[0].upper() in RESERVED for x in parts):
        raise ValueError('Unsafe ZIP path')
    return parts

def metadata_matches(meta,entry):
    if not isinstance(meta,dict):
        raise ValueError('Invalid module metadata')
    for k in ('id','name','version','min_app_version','module_api','dependencies'):
        if meta.get(k)!=entry[k] or (k=='module_api' and type(meta.get(k)) is not int):
            raise ValueError('Module metadata mismatch: '+k)
    if meta.get('entry_point')!='main.py:register':
        raise ValueError('Unsupported entry point')

def unpack(package,dest,entry,cancel):
    if fingerprint(package,MAX_PACKAGE)!=(entry['size'],entry['sha256']):
        raise ValueError('Package integrity mismatch')
    hashes={}; names=set(); total=0
    with zipfile.ZipFile(package) as z:
        infos=z.infolist()
        if not infos or len(infos)>MAX_FILES:
            raise ValueError('Invalid ZIP file count')
        for info in infos:
            if cancel.is_set():
                raise InterruptedError('Cancelled')
            # Directory entries are unnecessary; official packages use explicit files only.
            parts=safe_name(info.filename)
            folded=info.filename.casefold()
            if folded in names or info.is_dir() or info.flag_bits&1:
                raise ValueError('Duplicate, directory or encrypted ZIP member')
            names.add(folded)
            if stat.S_IFMT(info.external_attr>>16) not in (0,stat.S_IFREG):
                raise ValueError('Non-regular ZIP member')
            total+=info.file_size
            if total>MAX_EXPANDED or info.file_size<0:
                raise ValueError('Expanded package exceeds limit')
            target=checked_path(dest,*parts)
            target.parent.mkdir(parents=True,exist_ok=True)
            h=hashlib.sha256(); size=0
            with z.open(info) as src,target.open('xb') as out:
                for block in iter(lambda:src.read(65536),b''):
                    if cancel.is_set():
                        raise InterruptedError('Cancelled')
                    size+=len(block)
                    if size>info.file_size or size>MAX_EXPANDED:
                        raise ValueError('Invalid expanded size')
                    out.write(block); h.update(block)
            if size!=info.file_size:
                raise ValueError('Incomplete ZIP member')
            hashes[info.filename]={'size':size,'sha256':h.hexdigest()}
    if not {'main.py','module.json'}<=hashes.keys():
        raise ValueError('Missing required module files')
    metadata_matches(parse_json(read_limited(dest/'module.json')),entry)
    return hashes

class Store:
    def __init__(self,root,logger):
        self.root=Path(root); self.log=logger
        self.modules=checked_path(self.root,'modules')
        self.trust=checked_path(self.modules,'trust')
        self.trust.mkdir(exist_ok=True)
        self.registry=checked_path(self.modules,'registry.json')
        self.cache=checked_path(self.root,'cache')
        self.preferences=checked_path(self.root,'components','module_preferences')
        self.preferences.mkdir(exist_ok=True)

    def location(self,e):
        return checked_path(self.modules,valid_id(e['id']),e['version'])

    def trust_path(self,e):
        return checked_path(self.trust,e['id']+'-'+e['version']+'.json')

    def verify(self,record):
        if not isinstance(record,dict):
            raise ValueError('Invalid trust record')
        e=module_entry(record.get('entry'))
        if not compatible(e):
            raise ValueError('Incompatible local module')
        hashes=record.get('files')
        if not isinstance(hashes,dict) or not {'main.py','module.json'}<=hashes.keys() or len(hashes)>MAX_FILES:
            raise ValueError('Invalid trusted file list')
        root=self.location(e)
        if not root.is_dir():
            raise ValueError('Missing module files')
        found=set()
        for folder,dirs,files in os.walk(root,followlinks=False):
            p=Path(folder)
            for name in dirs+files:
                if unsafe(p/name):
                    raise ValueError('Unsafe local module file')
            for name in files:
                found.add((p/name).relative_to(root).as_posix())
                if len(found)>MAX_FILES:
                    raise ValueError('Unexpected module files')
        if found!=set(hashes):
            raise ValueError('Missing or unexpected module files')
        total=0
        for name,expected in hashes.items():
            parts=safe_name(name)
            if not isinstance(expected,dict) or type(expected.get('size')) is not int or not isinstance(expected.get('sha256'),str) or not DIGEST.fullmatch(expected['sha256']):
                raise ValueError('Invalid trusted file hash')
            total+=expected['size']
            if total>MAX_EXPANDED or expected['size']<0:
                raise ValueError('Invalid trusted size')
            if fingerprint(checked_path(root,*parts))!=(expected['size'],expected['sha256']):
                raise ValueError('Installed module integrity mismatch')
        metadata_matches(parse_json(read_limited(root/'module.json')),e)
        return e

    def installed(self):
        selected={}
        try:
            previous=parse_json(read_limited(self.registry)).get('modules',{})
            if not isinstance(previous,dict):
                previous={}
        except Exception:
            previous={}
        for p in sorted(self.trust.glob('*.json'))[:MAX_MODULES*4]:
            try:
                record=parse_json(read_limited(p))
                e=self.verify(record)
                if p!=self.trust_path(e):
                    raise ValueError('Trust record filename mismatch')
                mid=e['id']; old=selected.get(mid)
                pref=previous.get(mid,{})
                preferred=pref.get('version') if isinstance(pref,dict) else None
                if not old or e['version']==preferred or (old['version']!=preferred and version(e['version'])>version(old['version'])):
                    selected[mid]=e
            except Exception as exc:
                self.log.warning('MODULE_LOCAL_REJECTED %s: %s',p.name,exc)
        self.write_registry(selected)
        return selected

    def write_registry(self,entries):
        save_json(self.registry,{'schema':1,'modules':{mid:{'version':e['version'],'status':'verified'} for mid,e in entries.items()}})

    def install(self,e,transport,cancel,status):
        if not compatible(e):
            raise ValueError('Module incompatible with this app')
        # A per-attempt scratch directory ensures no partial package is ever loaded.
        with tempfile.TemporaryDirectory(prefix='module-',dir=self.cache) as scratch:
            stage=Path(scratch); package=stage/'download.part'; extracted=stage/'extracted'
            extracted.mkdir()
            transport.download(e,package,cancel,lambda n,t:status('Downloading '+e['name'],n,t))
            status('Verifying '+e['name'],0,0)
            hashes=unpack(package,extracted,e,cancel)
            if cancel.is_set():
                raise InterruptedError('Cancelled')
            target=self.location(e); target.parent.mkdir(exist_ok=True)
            status('Installing '+e['name'],0,0)
            backup=stage/'replaced'
            # Only a missing/corrupt version is repaired here, never an installed update.
            if target.exists():
                if not target.is_dir():
                    raise ValueError('Conflicting module installation path')
                os.replace(target,backup)
            try:
                os.replace(extracted,target)
                save_json(self.trust_path(e),{'entry':e,'files':hashes})
            except BaseException:
                if target.exists():
                    shutil.rmtree(target)
                if backup.exists():
                    os.replace(backup,target)
                raise
            self.verify({'entry':e,'files':hashes})
            self.log.info('MODULE_INSTALLED %s %s',e['id'],e['version'])

    def pref(self,mid):
        p=checked_path(self.preferences,valid_id(mid)+'.json')
        if not p.exists():
            return {}
        try:
            data=parse_json(read_limited(p))
            return data if isinstance(data,dict) else {}
        except Exception as exc:
            self.log.warning('MODULE_PREFERENCES unreadable %s: %s',mid,exc)
            return {}

    def set_pref(self,mid,key,value):
        if not isinstance(key,str) or not ID.fullmatch(key):
            raise ValueError('Invalid preference key')
        p=checked_path(self.preferences,valid_id(mid)+'.json')
        data=self.pref(mid); data[key]=value
        if len(json.dumps(data,allow_nan=False).encode())>MAX_MANIFEST:
            raise ValueError('Module preferences too large')
        save_json(p,data)

def loadable(entries,logger):
    """Preserve unrelated valid modules when a dependency cannot be loaded."""
    ready={}; visiting=set(); failed=set()
    def visit(mid):
        if mid in ready:
            return True
        if mid in failed or mid in visiting or mid not in entries:
            return False
        visiting.add(mid); e=entries[mid]
        ok=True
        for dep in e['dependencies']:
            d=entries.get(dep['id'])
            if not d or version(d['version'])<version(dep['min_version']) or not visit(dep['id']):
                ok=False; break
        visiting.remove(mid)
        if ok:
            ready[mid]=e
        else:
            failed.add(mid); logger.warning('MODULE_DEPENDENCY_UNAVAILABLE %s',mid)
        return ok
    for mid in entries:
        visit(mid)
    return ready

class Manager:
    """Network/disk worker; no Qt calls outside the UI thread."""
    def __init__(self,store,transport=None,local_only=False):
        self.store=store; self.transport=transport or Transport(); self.local_only=local_only
        self.cancel=threading.Event(); self.events=queue.Queue(); self.thread=None
    def status(self,msg,n=0,total=0):
        self.events.put(('status',msg,n,total))
    def start(self):
        if self.thread is not None:
            raise RuntimeError('Module manager already started')
        self.thread=threading.Thread(target=self.work,name='Lite module worker',daemon=True)
        self.thread.start()
    def work(self):
        try:
            entries=self.store.installed()
            self.events.put(('ready',loadable(entries,self.store.log)))
            if self.cancel.is_set() or self.local_only:
                return
            try:
                remote=self.transport.manifest()
            except Exception as exc:
                self.store.log.warning('MODULE_MANIFEST_UNAVAILABLE %s',exc)
                self.status('Modules: offline — verified local functionality available' if entries else 'Module unavailable — offline')
                return
            required=set()
            def need(mid):
                if mid not in required:
                    required.add(mid)
                    for dep in remote[mid]['dependencies']:
                        need(dep['id'])
            for mid,e in remote.items():
                if e['required']:
                    need(mid)
            for mid in order(remote):
                if self.cancel.is_set():
                    return
                if mid not in required:
                    continue
                e=remote[mid]
                if mid in entries:
                    continue  # Installed-component updates belong to v0.1.2.
                if not compatible(e):
                    self.status('Module incompatible — update required')
                    self.store.log.warning('MODULE_INCOMPATIBLE %s',mid)
                    continue
                if any(d['id'] not in entries or version(entries[d['id']]['version'])<version(d['min_version']) for d in e['dependencies']):
                    self.status('Module unavailable — missing compatible dependency')
                    continue
                for attempt in range(2):
                    if self.cancel.is_set():
                        return
                    try:
                        self.store.install(e,self.transport,self.cancel,self.status)
                        entries[mid]=e
                        self.store.write_registry(entries)
                        self.events.put(('ready',loadable(entries,self.store.log)))
                        break
                    except Exception as exc:
                        self.store.log.warning('MODULE_INSTALL_FAILED %s attempt %s: %s',mid,attempt+1,exc)
                        if self.cancel.is_set():
                            return
                        self.status('Module download or repair failed — '+('retrying' if attempt==0 else 'unavailable'))
                else:
                    continue
            self.events.put(('checked',getattr(self.transport,'last_app',None),remote,entries.copy()))
            if required<=set(loadable(entries,self.store.log)):
                self.status('Modules ready')
            else:
                self.status('Some modules unavailable — see local log')
        except Exception as exc:
            self.store.log.exception('MODULE_WORKER_FAILED')
            self.status('Module system unavailable — application remains open')
        finally:
            self.events.put(('finished',))
    def stop(self):
        self.cancel.set()
        if self.thread:
            self.thread.join(timeout=8)
            if self.thread.is_alive():
                self.store.log.warning('Module worker still stopping; incomplete scratch files are never trusted')

class Context:
    def __init__(self,runtime,entry):
        self.runtime=runtime; self.entry=entry
        self.pages={}; self.functions={}; self.shutdown=[]
    @property
    def module_id(self):
        return self.entry['id']
    def info(self):
        return {k:self.entry[k] for k in ('id','name','version','module_api','dependencies')}|{'integrity':'Verified'}
    def register_page(self,title,factory):
        if not isinstance(title,str) or not title or len(title)>60 or not callable(factory) or title in self.pages:
            raise ValueError('Invalid or duplicate page registration')
        self.pages[title]=factory
    def register_function(self,name,fn):
        valid_id(name)
        if not callable(fn) or name in self.functions:
            raise ValueError('Invalid or duplicate function registration')
        self.functions[name]=fn
    def service(self,name,*args,module=None,**kwargs):
        return self.runtime.call(module or self.module_id,name,*args,**kwargs)
    def database(self):
        """Context-managed read-only shared database snapshot; unavailable until verified."""
        return self.runtime.window.database.read()
    def preferences(self):
        return self.runtime.store.pref(self.module_id)
    def set_preference(self,key,value):
        self.runtime.store.set_pref(self.module_id,key,value)
    def log(self,message):
        self.runtime.store.log.info('MODULE %s %s',self.module_id,str(message)[:500])
    def on_shutdown(self,fn):
        if not callable(fn):
            raise ValueError('Invalid shutdown callback')
        self.shutdown.append(fn)
    def guard(self,fn):
        def guarded(*args,**kwargs):
            try:
                return fn(*args,**kwargs)
            except Exception:
                self.runtime.store.log.exception('MODULE_CALLBACK_FAILED %s',self.module_id)
                self.runtime.status('Module operation failed — see local log')
        return guarded

class Runtime:
    def __init__(self,store,window):
        self.store=store; self.window=window
        self.loaded={}; self.failed=set()
        self.contexts={}; self.functions={}
    def status(self,message):
        self.window.module_status(message)
    def call(self,mid,name,*args,**kwargs):
        return self.functions[(mid,name)](*args,**kwargs)
    def activate(self,entries):
        for mid,e in entries.items():
            if mid in self.loaded or mid in self.failed:
                continue
            if any(d['id'] not in self.loaded for d in e['dependencies']):
                self.failed.add(mid)
                self.store.log.warning('MODULE_LOAD_DEPENDENCY_FAILED %s',mid)
                continue
            try:
                self.register(e)
            except Exception:
                self.failed.add(mid)
                self.store.log.exception('MODULE_REGISTRATION_FAILED %s',mid)
                self.status('Module failed to load — '+e['name'])
    def register(self,e):
        mid=e['id']; root=self.store.location(e)
        # Recheck every file immediately before executing trusted code.
        self.store.verify(parse_json(read_limited(self.store.trust_path(e))))
        name='_qmlite_'+mid+'_'+e['version'].replace('.','_')
        spec=importlib.util.spec_from_file_location(name,root/'main.py',submodule_search_locations=[str(root)])
        if not spec or not spec.loader:
            raise ValueError('Module import failed')
        module=importlib.util.module_from_spec(spec)
        context=Context(self,e); added=[]
        sys.modules[name]=module
        prior=sys.dont_write_bytecode; sys.dont_write_bytecode=True
        try:
            spec.loader.exec_module(module)
            register=getattr(module,'register',None)
            if not callable(register):
                raise ValueError('Missing register(context)')
            register(context)
            if any(title in self.window.buttons for title in context.pages):
                raise ValueError('Conflicting page registration')
            if any((mid,key) in self.functions for key in context.functions):
                raise ValueError('Conflicting function registration')
            for key,fn in context.functions.items():
                self.functions[mid,key]=fn
            for title,factory in context.pages.items():
                self.window.add_module_page(title,factory); added.append(title)
            self.loaded[mid]=e; self.contexts[mid]=context
            self.store.log.info('MODULE_LOADED %s %s',mid,e['version'])
        except BaseException:
            for title in added:
                self.window.remove_module_page(title)
            for key in context.functions:
                self.functions.pop((mid,key),None)
            for callback in reversed(context.shutdown):
                try:
                    callback()
                except Exception:
                    self.store.log.exception('MODULE_CLEANUP_FAILED %s',mid)
            for key in list(sys.modules):
                if key==name or key.startswith(name+'.'):
                    sys.modules.pop(key,None)
            raise
        finally:
            sys.dont_write_bytecode=prior
    def close(self):
        for mid,ctx in reversed(list(self.contexts.items())):
            for callback in reversed(ctx.shutdown):
                try:
                    callback()
                except Exception:
                    self.store.log.exception('MODULE_SHUTDOWN_FAILED %s',mid)
        self.contexts.clear(); self.loaded.clear(); self.functions.clear()
