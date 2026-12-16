"""Independent verified shared database lifecycle. No game scanning or expanded database."""
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlsplit
import hashlib, json, os, re, shutil, threading, uuid
from .foundation import atomic_text, unsafe, VERSION as APP_VERSION
from .modules import checked_path, read_limited
from .qmpack import Pack, FORMAT, PackError, sha
from .corrections import Corrections, patch_ok

REPO='itsr0b0tninja/WoTQuartermasterDB'
MANIFEST='https://raw.githubusercontent.com/'+REPO+'/main/database.json'
RELEASE='https://github.com/'+REPO+'/releases/download/'
MAX_PACKAGE=256*1024*1024
LIMIT=64*1024
HEX=re.compile(r'[a-f0-9]{64}')
VERSION=re.compile(r'\d+\.\d+\.\d+\.\d+')
DATA=set('value_pool optimisation_metadata native_row_headers native_document_parts native_document_fallback symbols native_fact_values native_field_observations file_native_equivalence mobility_estimates data_actual_observations data_automatic_defaults capture_files data_config_records data_corrections data_definitions data_file_fields file_records data_file_relationships file_sources data_finding_resolution identity_links data_map_geometry map_links data_map_modes data_mechanics_links metadata minimaps module_links data_parameters data_research_edges data_research_links research_targets rule_definition_links data_rules data_source_index data_text_restorations fit_profiles fit_profile_entries fit_vehicle_profiles fit_provenance nested_chunks nested_parts nested_values research_prerequisite_index refinement_metadata'.split())
INDEX=set('configuration_module configuration_native_row correction_lookup definition_member file_field_id file_identity file_member file_source_fields file_source_records file_source_relationships file_target_relationships file_to_native finding_lookup fit_native_vehicle fit_profile_vehicles map_file_native module_vehicle native_catalogue native_fact_observations native_semantic native_to_file_equivalence observation_lookup research_prerequisite research_target rule_definitions rule_source_member symbol_lookup'.split())

def need(ok,message):
    if not ok: raise ValueError(message)

def manifest_entry(m):
    need(isinstance(m,dict) and m.get('format')==FORMAT and type(m.get('schema')) is int and m['schema']==1,'Incompatible database format or schema')
    v=m.get('game_version'); r=m.get('revision'); h=m.get('sha256')
    need(isinstance(v,str) and len(v)<=40 and VERSION.fullmatch(v) and type(r) is int and 1<=r<=2**31-1,'Invalid database version')
    need(isinstance(h,str) and HEX.fullmatch(h) and type(m.get('bytes')) is int and 0<m['bytes']<=MAX_PACKAGE,'Invalid database checksum or size')
    n='WoTQuartermasterDB-'+v+'-r'+str(r)+'.qmpack'
    tag='wot-'+v+'-r'+str(r)+'-'+h[:12]
    need(m.get('name')==n and m.get('tag')==tag and m.get('url')==RELEASE+tag+'/'+n,'Invalid official database URL')
    return {k:m[k] for k in ('format','schema','game_version','revision','sha256','bytes','name','tag','url')}

def version(m): return (*map(int,m['game_version'].split('.')),m['revision'])
def description(m): return m['game_version']+' r'+str(m['revision']) if m else 'Not installed'

def fingerprint(path):
    need(path.is_file() and not unsafe(path),'Database missing or unsafe')
    size=path.stat().st_size; need(0<size<=MAX_PACKAGE,'Database size invalid')
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return size,h.hexdigest()

def verify(path,m,deep=False):
    m=manifest_entry(m)
    need(fingerprint(path)==(m['bytes'],m['sha256']),'Database checksum or size mismatch')
    with Pack(path,cache_bytes=0) as p:
        c=p._c
        need(c.execute('PRAGMA quick_check').fetchone()==('ok',),'Database integrity check failed')
        identity=p.manifest.get('collector_identity',{})
        need(identity.get('game_version')==m['game_version'] and identity.get('revision')==m['revision'],'Database identity mismatch')
        need(all(isinstance(identity.get(k),str) and HEX.fullmatch(identity[k]) for k in ('version_sha256','file_inventory_sha256','native_capture_sha256')),'Missing database source identity')
        need({n for ns,n in p.sections if ns=='data'}==DATA and {n for ns,n in p.sections if ns=='index'}==INDEX,'Incomplete database directory')
        keys=list(c.execute('SELECT rule_key FROM qm_reference_rules ORDER BY rule_key'))
        need(len(keys)==p.reference_manifest['rule_count'] and len(keys)>0,'Missing reference rules')
        records={}
        for (k,) in keys:
            x=p.reference(k); records[k]=(x['category'],x['status'],x['value'],x['source'],x['scope'])
        need(sha(json.dumps(records,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode())==p.reference_manifest['records_digest'],'Reference rule digest mismatch')
        if deep:
            for ns,n in p.sections: p.integrity(ns,n)
        return {'sections':len(p.sections),'rules':len(keys)}

class Redirects(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        need(u.scheme=='https' and not u.username and not u.password and u.port in (None,443) and u.hostname in ('github.com','raw.githubusercontent.com','release-assets.githubusercontent.com','objects.githubusercontent.com','github-releases.githubusercontent.com'),'Unofficial database redirect')
        need(u.hostname!='github.com' or newurl.startswith(RELEASE),'Unofficial release redirect')
        need(u.hostname!='raw.githubusercontent.com' or newurl==MANIFEST,'Unofficial manifest redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class Transport:
    def open(self,url):
        need(url==MANIFEST or url.startswith(RELEASE),'Unofficial database origin')
        return build_opener(Redirects()).open(Request(url,headers={'User-Agent':'WoTQuartermasterLite/'+APP_VERSION,'Accept-Encoding':'identity','Cache-Control':'no-cache'}),timeout=15)
    def manifest(self):
        with self.open(MANIFEST) as f: raw=f.read(LIMIT+1)
        need(len(raw)<=LIMIT,'Manifest too large')
        return manifest_entry(json.loads(raw))
    def download(self,m,path,progress):
        h=hashlib.sha256(); size=0
        with self.open(m['url']) as src,path.open('xb') as out:
            for block in iter(lambda:src.read(128*1024),b''):
                size+=len(block);need(size<=m['bytes'],'Download exceeds declared size')
                h.update(block);out.write(block);progress(size,m['bytes'])
            out.flush();os.fsync(out.fileno())
        need(size==m['bytes'] and h.hexdigest()==m['sha256'],'Download checksum or size mismatch')

class Database:
    """One atomic pointer controls current and previous packages; reads take a bounded snapshot."""
    def __init__(self,root,transport=None):
        self.folder=checked_path(root,'database')
        self.pointer=checked_path(self.folder,'installed.json')
        self.transport=transport or Transport()
        self.lock=threading.RLock()
        self.active=None;self.active_stamp=None;self.info=None;self.remote=None
        self.note='Not yet checked';self.checked=None
        self.corrections=Corrections(root);self.correction_error=False
    def path(self,m): return checked_path(self.folder,manifest_entry(m)['name'])
    def state(self):
        if not self.pointer.exists(): return {'current':None,'previous':None}
        raw=json.loads(read_limited(self.pointer,LIMIT))
        need(isinstance(raw,dict) and set(raw)=={'current','previous'},'Invalid database registry')
        result={k:manifest_entry(v) if v is not None else None for k,v in raw.items()}
        need(not(result['current'] and result['previous'] and result['current']['name']==result['previous']['name']),'Duplicate registry entries')
        return result
    def stamp(self,m):
        p=self.path(m);s=p.stat()
        return (s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_ino)
    def save(self,current,previous):
        need(not unsafe(self.pointer),'Unsafe database registry')
        atomic_text(self.pointer,json.dumps({'current':current,'previous':previous},sort_keys=True,indent=2)+'\n')
    def load(self):
        with self.lock:
            self.active=None;self.active_stamp=None;self.info=None
            try: state=self.state()
            except Exception:
                self.note='Database registry damaged; official repair required';return None
            for role in ('current','previous'):
                m=state[role]
                if not m: continue
                try:
                    before=self.stamp(m);info=verify(self.path(m),m);after=self.stamp(m)
                    need(before==after,'Database changed during verification')
                    self.active=m;self.active_stamp=after;self.info=info
                    self.note='Verified locally' if role=='current' else 'Using previous verified database; repair current'
                    self.reconcile_corrections()
                    return m
                except Exception: continue
            self.note='No verified local database';return None
    def install(self,m,progress=lambda n,t:None,repair=False):
        m=manifest_entry(m)
        with self.lock:
            invalid=False
            try: state=self.state()
            except Exception:
                need(repair and self.pointer.is_file() and not unsafe(self.pointer),'Database registry damaged; use Repair database')
                state={'current':None,'previous':None};invalid=True
            old=self.active
            if state['current']:
                current=state['current']
                need(version(m)>=version(current) or (repair and old and m==old),'Refusing database downgrade')
                if version(m)==version(current):need(m==current,'Conflicting database at same revision')
            target=self.path(m);temp=checked_path(self.folder,'.download-'+uuid.uuid4().hex+'.partial')
            try:
                try: info=verify(target,m)
                except Exception:
                    need(shutil.disk_usage(self.folder).free>=m['bytes']+1024*1024,'Insufficient disk space for database')
                    self.transport.download(m,temp,progress)
                    info=verify(temp,m)
                    # Recheck destination before replacing; never write through links.
                    need(not unsafe(target),'Unsafe database destination')
                    os.replace(temp,target)
                previous=None
                # Retain a verified prior package, even if the formerly active
                # package has subsequently been corrupted.
                for prior in (old,state['current'],state['previous']):
                    if prior and prior['name']!=m['name']:
                        try:verify(self.path(prior),prior);previous=prior;break
                        except Exception:continue
                if invalid:
                    # Preserve the malformed registry once, without adopting or
                    # deleting packages whose provenance can no longer be proved.
                    backup=checked_path(self.folder,'installed.invalid.json')
                    if not backup.exists():
                        raw=read_limited(self.pointer,LIMIT)
                        with backup.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
                self.save(m,previous)
                self.active=m;self.active_stamp=self.stamp(m);self.info=info;self.note='Database verified and installed'
                keep={x['name'] for x in (m,previous) if x}
                for x in state.values():
                    if x and x['name'] not in keep:
                        p=self.path(x)
                        try:
                            if fingerprint(p)==(x['bytes'],x['sha256']):p.unlink()
                        except (OSError,ValueError):pass
                self.reconcile_corrections()
                return m
            finally:temp.unlink(missing_ok=True)
    def check(self,progress=lambda n,t:None,auto=False):
        active=self.load()
        try:
            remote=self.transport.manifest();self.remote=remote;self.checked=True
            state=self.state();current=state['current']
            if current and version(remote)==version(current):need(remote==current,'Conflicting database at same revision')
            if current and version(remote)<version(current):
                self.note='Published database older than local registry; downgrade refused'
            elif active is None or (current and active!=current) or auto and version(remote)>version(active):
                self.install(remote,progress)
            elif version(remote)>version(active):self.note='Database update available'
            else:self.note='Database already up to date'
        except Exception:
            self.remote=None;self.checked=False
            if self.active:self.note='Local database retained; online check or download failed'
            else:self.note='Database unavailable; check connection or repair'
            raise
        return self.status()
    def rollback(self):
        with self.lock:
            s=self.state();m=s['previous'];need(m is not None,'No previous database')
            info=verify(self.path(m),m)
            current=s['current']
            if current:
                try:verify(self.path(current),current)
                except Exception:current=None
            self.save(m,current);self.active=m;self.active_stamp=self.stamp(m);self.info=info;self.note='Previous verified database restored';self.reconcile_corrections()
    def repair(self,progress=lambda n,t:None):
        with self.lock:
            try:s=self.state()
            except Exception:
                # Only a fresh official manifest can recover a malformed registry.
                return self.install(self.transport.manifest(),progress,repair=True)
            m=s['current'] or self.transport.manifest()
            return self.install(m,progress,repair=True)
    def verify_current(self):
        with self.lock:
            m=self.active;need(m is not None,'No verified database')
            self.info=verify(self.path(m),m,deep=True);self.note='All database sections verified'
    @contextmanager
    def read(self):
        with self.lock:
            m=self.active;need(m is not None,'No verified database')
            need(self.active_stamp==self.stamp(m),'Database changed on disk; verify or repair')
            with Pack(self.path(m)) as p,p.snapshot():
                yield p
    def reconcile_corrections(self):
        if not self.active or not self.corrections.data:return
        try:
            with self.read() as p:self.corrections.reconcile(p,self.active)
        except Exception:self.correction_error=True
    def observe_reference(self,report):
        # Called only by the validated Connector poll worker; never on UI thread.
        with self.lock:
            if not self.active:return
            try:
                tank=report.get('tank');patch=report.get('patch')
                if not patch_ok(patch) or self.corrections.warning:return
                token=(self.active['sha256'],patch,tank.get('tank_id'),tank.get('name')) if isinstance(tank,dict) else None
                if token is not None and token==self.corrections.last:return
                if report.get('state')!='Connected' and not self.corrections.data:return
                if report.get('state')!='Connected' and patch==self.corrections.data['game_version']:return
                with self.read() as p:self.corrections.observe(p,self.active,report)
            except Exception:self.correction_error=True
    def vehicle_display_name(self,tank_id,game_version=None):
        with self.read() as p:return self.corrections.effective(p,self.active,tank_id,game_version)
    def status(self):
        # Snapshot for diagnostics/UI; never opens or expands the database on the UI thread.
        active=self.active;remote=self.remote;info=self.info or {}
        return '\n'.join(('Installed: '+description(active),'Available: '+description(remote),
            'Size: '+(f"{active['bytes']/1024**2:.2f} MiB" if active else '—'),
            'Sections: '+str(info.get('sections','—'))+' | Protected rules: '+str(info.get('rules','—')),
            'Local display corrections: '+('Unavailable — stored correction unreadable' if self.corrections.warning or self.correction_error else str(len((self.corrections.data or {}).get('vehicles',{})))),
            'Status: '+self.note))
