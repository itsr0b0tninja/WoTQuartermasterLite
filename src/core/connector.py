"""Independent Lite connector lifecycle and local read-only heartbeat.
Adapted from Full's INI routing, ownership, bounded snapshot and atomic install.
No game data collection by desktop, no commands into the game.
"""
from __future__ import annotations
import configparser,csv,hashlib,io,math,os,re,subprocess,tempfile,threading,time,zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from .foundation import unsafe,VERSION as APP_VERSION,MARKER
from .accounts import validate_resources
from .garage import validate_snapshot,LIMIT as GARAGE_LIMIT
from .modules import checked_path,read_limited,parse_json,save_json,asset,version,Transport,MANIFEST,MAX_MANIFEST,RELEASE,DIGEST

MOD='wot_quartermaster_lite_connector.wotmod'
INI='quartermaster_lite.ini'
MEMBER='res/scripts/client/gui/mods/mod_wot_quartermaster_lite_connector.pyc'
REGIONS=('eu','na','asia')
PATCH=re.compile(r'\d+\.\d+\.\d+\.\d+\Z')
HEX32=re.compile(r'[a-f0-9]{32}\Z')
HEX24=re.compile(r'[a-f0-9]{24}\Z')
LIMIT=1024*1024
SNAP_LIMIT=GARAGE_LIMIT
SCHEMA=1
def need(ok,msg):
    if not ok:raise ValueError(msg)
def game_candidate(path):
    try:
        p=Path(path).expanduser().resolve(strict=True)
        return p if (p/'version.xml').is_file() and any((p/n).is_file() for n in ('WorldOfTanks.exe','win64/WorldOfTanks.exe','win32/WorldOfTanks.exe')) else None
    except (OSError,ValueError,TypeError):return None
def detect_game():
    candidates=[Path(r'C:\Games')/n for n in ('World_of_Tanks_EU','World_of_Tanks','World_of_Tanks_NA','World_of_Tanks_ASIA')]
    for d in ('ProgramFiles','ProgramFiles(x86)'):
        if os.environ.get(d):candidates.append(Path(os.environ[d])/'World_of_Tanks')
    return next((p for c in candidates if (p:=game_candidate(c))),None)
def game_patch(game):
    root=ET.fromstring(read_limited(checked_path(game,'version.xml'),65536))
    for el in root.iter():
        if el.tag.lower() in ('version','versionname','clientversion') and el.text:
            m=re.search(r'\d+\.\d+\.\d+\.\d+',el.text)
            if m:return m.group(0)
    raise ValueError('Game version not found')
def game_closed():
    if os.name!='nt':return False
    p=subprocess.run(['tasklist','/FO','CSV','/NH'],capture_output=True,text=True,errors='replace',timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
    need(p.returncode==0 and p.stdout.strip(),'Could not verify game process state')
    rows=list(csv.reader(p.stdout.splitlines()))
    need(rows and all(len(row)>=2 for row in rows),'Unexpected game process listing')
    return not any(row[0].casefold() in ('worldoftanks.exe','worldoftanks64.exe','worldoftanks32.exe') for row in rows)
def name(e):return 'wot_quartermaster_lite_connector-'+e['version']+'.wotmod'
def entry(e):
    need(isinstance(e,dict),'Missing Connector component')
    version(e.get('version'));version(e.get('min_app_version'))
    need(type(e.get('protocol')) is int and e['protocol']==SCHEMA,'Unsupported Connector protocol')
    patches=e.get('game_versions')
    need(isinstance(patches,list) and 0<len(patches)<=64 and all(isinstance(p,str) and PATCH.fullmatch(p) for p in patches) and len(set(patches))==len(patches),'Invalid compatible game versions')
    url=e.get('url'); n=name(e)
    need(isinstance(url,str) and url.startswith(RELEASE),'Unofficial Connector origin')
    tail=url[len(RELEASE):];tag=tail.split('/')[0]
    need(tail==tag+'/'+n and (re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+',tag) or tag=='connector-lite-v'+e['version']),'Invalid Connector asset URL')
    need(type(e.get('size')) is int and 0<e['size']<=LIMIT and isinstance(e.get('sha256'),str) and DIGEST.fullmatch(e['sha256']),'Invalid Connector asset integrity')
    return {k:e[k] for k in ('version','min_app_version','protocol','game_versions','url','size','sha256')}
def compatible(e,patch):return version(e['min_app_version'])<=version(APP_VERSION) and patch in e['game_versions']
def validate_mod(raw,e):
    need(len(raw)==e['size'] and hashlib.sha256(raw).hexdigest()==e['sha256'],'Connector checksum mismatch')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        need(z.namelist()==[MEMBER] and 0<z.getinfo(MEMBER).file_size<=LIMIT and z.testzip() is None,'Invalid Connector package')
        b=z.read(MEMBER)
        need(b[:4]==b'\x03\xf3\r\n' and e['version'].encode('ascii') in b and b'quartermaster_lite.ini' in b,'Unexpected Connector bytecode')
    return raw
def atomic_bytes(p,raw):
    need(not unsafe(p),'Unsafe Connector destination')
    fd,temp=tempfile.mkstemp(prefix='.qml-',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(temp,p)
    finally:Path(temp).unlink(missing_ok=True)
def config_bytes(folder,region,owner):
    return ('[Connector]\nlite_path='+str(folder)+'\nregion='+region+'\ninstallation='+owner+'\n').encode('utf-8')
def read_config(p):
    raw=read_limited(p,16384);c=configparser.RawConfigParser()
    c.read_string(raw.decode('utf-8-sig'))
    need(c.sections()==['Connector'] and set(c['Connector'])=={'lite_path','region','installation'},'Invalid Lite configuration')
    d=dict(c['Connector']);need(HEX32.fullmatch(d['installation']) and d['region'] in REGIONS and Path(d['lite_path']).is_absolute(),'Invalid Lite configuration')
    return d

class Connector:
    def __init__(self,root,logger,transport=None,closed=game_closed):
        self.root=Path(root).resolve();self.log=logger;self.transport=transport or Transport();self.closed=closed
        self.meta=checked_path(self.root,'components','lite-connector.json')
        self.folder=checked_path(self.root,'cache','connector')
        self.payloads=checked_path(self.root,'components','connector-payloads')
        self.owner=read_limited(checked_path(self.root,MARKER),512).decode().splitlines()[1].replace('-','')
        need(HEX32.fullmatch(self.owner),'Invalid Lite installation identifier')
        self.lock=threading.RLock()
        self.available=None;self.last=None;self.last_digest=None;self.retired=set();self.last_state=None
        self.mod_stamp=None;self.mod_ok=False;self.process_cache=(0,None);self.last_heartbeat=None
        self.info={'state':'Not installed','game':None,'patch':None,'installed':None,'available':None,'account':None,'tank':None,'heartbeat':None}
    def state(self):
        if not self.meta.exists():return {'game':None,'region':'eu','patch':None,'current':None,'previous':None}
        m=parse_json(read_limited(self.meta,65536))
        need(isinstance(m,dict) and set(m)=={'game','region','patch','current','previous'} and m['region'] in REGIONS,'Invalid Connector metadata')
        need(m['game'] is None or isinstance(m['game'],str) and len(m['game'])<4096 and Path(m['game']).is_absolute(),'Invalid game path')
        need(m['patch'] is None or isinstance(m['patch'],str) and PATCH.fullmatch(m['patch']),'Invalid installed game patch')
        for k in ('current','previous'):
            if m[k] is not None:m[k]=entry(m[k])
        need(m['current'] is None or m['game'] and m['patch'],'Missing installed location')
        return m
    def save(self,m):save_json(self.meta,m)
    def select(self,game,region):
        with self.lock:
            p=game_candidate(game);need(p is not None,'Select a valid World of Tanks folder')
            need(region in REGIONS,'Select actual account region')
            m=self.state()
            need(not m['current'] or Path(m['game'])==p,'Uninstall Lite Connector from the previous game folder first')
            if m['current'] and region!=m['region']:raise ValueError('Repair or reinstall after uninstalling to change account region')
            m['game']=str(p);m['region']=region;self.save(m);return self.poll()
    def set_available(self,e):
        with self.lock:self.available=entry(e) if e is not None else None
    def check(self):
        with self.transport.open(MANIFEST) as f:raw=f.read(MAX_MANIFEST+1)
        need(len(raw)<=MAX_MANIFEST,'Manifest too large')
        from .modules import parse_manifest
        parse_manifest(raw);self.set_available(parse_json(raw).get('connector'))
        return self.poll()
    def paths(self,game,patch):
        p=checked_path(game,'mods',patch);need(p.is_dir(),'Active game mods folder is missing')
        return checked_path(p,MOD),checked_path(p,INI)
    def payload(self,e):
        self.payloads.mkdir(exist_ok=True)
        return checked_path(self.payloads,name(e))
    def obtain(self,e,progress=lambda *a:None):
        e=entry(e);p=self.payload(e)
        try:return validate_mod(read_limited(p,LIMIT),e)
        except Exception:pass
        tmp=checked_path(self.payloads,'.download-'+os.urandom(12).hex()+'.partial')
        try:
            self.transport.download(e,tmp,threading.Event(),progress)
            raw=validate_mod(read_limited(tmp,LIMIT),e)
            need(not unsafe(p),'Unsafe Connector payload')
            os.replace(tmp,p);return raw
        finally:tmp.unlink(missing_ok=True)
    def owned(self,m,mod,ini):
        """Never overwrite another Lite installation or unknown files."""
        known=m['current'] is not None and m['patch']==mod.parent.name
        if ini.exists():
            try:c=read_config(ini)
            except Exception:
                need(known,'Unknown or damaged foreign Lite INI; leave it untouched')
                return
            need(c['installation']==self.owner,'Another Lite installation owns this Connector')
        elif mod.exists():need(known,'Unowned Lite mod; leave it untouched')
    def verify(self):
        with self.lock:
            m=self.state();need(m['current'] is not None,'Connector not installed')
            game=game_candidate(m['game']);need(game is not None,'Game folder unavailable')
            patch=game_patch(game);need(patch==m['patch'],'Game updated; reinstall compatible Connector')
            mod,ini=self.paths(game,patch);self.owned(m,mod,ini)
            validate_mod(read_limited(mod,LIMIT),m['current'])
            need(read_config(ini)=={'lite_path':str(self.folder),'region':m['region'],'installation':self.owner},'Connector destination or configuration changed')
            return self.poll()
    def install(self,e=None,progress=lambda *a:None,rollback=False):
        with self.lock:
            m=self.state();game=game_candidate(m['game'] or '')
            need(game is not None,'Select a World of Tanks installation first')
            patch=game_patch(game)
            target=entry(e or self.available or m['current'])
            need(compatible(target,patch),'Connector not verified compatible with this game/app version')
            if m['current'] and not rollback:
                need(version(target['version'])>=version(m['current']['version']),'Refusing Connector downgrade')
                if target['version']==m['current']['version']:need(target==m['current'],'Conflicting same-version Connector')
            need(self.closed(),'Close World of Tanks before installing or repairing Connector')
            mod,ini=self.paths(game,patch);self.owned(m,mod,ini)
            # Full's duplicate member guard, limited to the active mods directory.
            # Other connectors have different members and are never changed.
            for p in mod.parent.glob('*.wotmod'):
                if p==mod or unsafe(p):continue
                try:
                    with zipfile.ZipFile(p) as z:need(MEMBER not in z.namelist(),'Another copy of Lite Connector is installed: '+p.name)
                except zipfile.BadZipFile:continue
            raw=self.obtain(target,progress)
            self.folder.mkdir(exist_ok=True)
            config=config_bytes(self.folder,m['region'],self.owner)
            previous=m['previous']
            if m['current'] and m['current']!=target:
                try:validate_mod(read_limited(self.payload(m['current']),LIMIT),m['current']);previous=m['current']
                except Exception:previous=None
            if previous==target:previous=None
            new=m|{'patch':patch,'current':target,'previous':previous}
            old={p:read_limited(p,LIMIT) if p.exists() else None for p in (ini,mod,self.meta)}
            need(self.closed(),'Game opened during download; installation deferred')
            self.owned(m,mod,ini)
            changed=[]
            try:
                atomic_bytes(ini,config);changed.append(ini)
                atomic_bytes(mod,raw);changed.append(mod)
                need(read_limited(ini,16384)==config and validate_mod(read_limited(mod,LIMIT),target)==raw,'Connector installation readback failed')
                self.save(new);changed.append(self.meta)
            except Exception:
                for p in reversed(changed):
                    if old[p] is None:p.unlink(missing_ok=True)
                    else:atomic_bytes(p,old[p])
                raise
            self.mod_stamp=None;self.last=None;self.retired.clear();self.last_digest=None;self.process_cache=(0,None);self.last_heartbeat=None
            # Previous cache belongs to this portable Lite instance, not the game.
            try:checked_path(self.folder,'connector.json').unlink(missing_ok=True)
            except OSError:self.log.warning('CONNECTOR_OLD_SNAPSHOT_RETAINED')
            # Never delete unknown packages. Only prune previously recorded verified payloads.
            for x in (m['current'],m['previous']):
                if x and x not in (target,previous):
                    p=self.payload(x)
                    try:validate_mod(read_limited(p,LIMIT),x);p.unlink()
                    except Exception:pass
            self.log.info('CONNECTOR_INSTALL_COMPLETE %s',target['version'])
            return self.poll()
    def repair(self,progress=lambda *a:None):
        m=self.state()
        target=m['current'] or self.available
        if target and m['game'] and not compatible(target,game_patch(Path(m['game']))):
            if self.available is None:self.check()
            target=self.available
        return self.install(target,progress)
    def rollback(self,progress=lambda *a:None):
        m=self.state();need(m['previous'] is not None,'No previous verified Connector')
        return self.install(m['previous'],progress,True)
    def uninstall(self):
        with self.lock:
            m=self.state();need(m['current'] is not None,'Connector not installed')
            need(self.closed(),'Close World of Tanks before removing Connector')
            game=game_candidate(m['game']);need(game is not None,'Game folder unavailable')
            mod,ini=self.paths(game,m['patch']);self.owned(m,mod,ini)
            old={p:read_limited(p,LIMIT) if p.exists() else None for p in (mod,ini,self.meta)}
            changed=[]
            try:
                for p in (mod,ini):
                    if p.exists():p.unlink();changed.append(p)
                self.save(m|{'current':None,'previous':None,'patch':None});changed.append(self.meta)
            except Exception:
                for p in reversed(changed):
                    if old[p] is not None:atomic_bytes(p,old[p])
                raise
            for x in (m['current'],m['previous']):
                if x:
                    try:p=self.payload(x);validate_mod(read_limited(p,LIMIT),x);p.unlink()
                    except Exception:pass
            self.last=None;self.retired.clear();self.mod_stamp=None;self.process_cache=(0,None);self.last_heartbeat=None
            try:checked_path(self.folder,'connector.json').unlink(missing_ok=True)
            except OSError:self.log.warning('CONNECTOR_OLD_SNAPSHOT_RETAINED')
            self.log.info('CONNECTOR_UNINSTALLED')
            return self.poll()
    def report(self,state,**kw):
        if kw.get('heartbeat') is not None:self.last_heartbeat=kw['heartbeat']
        result={'state':state,'game':None,'patch':None,'installed':None,'available':self.available['version'] if self.available else None,'account':None,'username':None,'resources':None,'garage':None,'tank':None,'heartbeat':self.last_heartbeat,'previous':False}|kw
        self.info=result
        if state!=self.last_state:
            (self.log.warning if state=='Invalid or unavailable Connector data' else self.log.info)('CONNECTOR_STATE %s',state);self.last_state=state
        return result
    def process_state(self,now):
        if now-self.process_cache[0]>=15 or self.process_cache[1] is None:
            self.process_cache=(now,self.closed())
        return self.process_cache[1]
    def poll(self,now=None):
        with self.lock:
            try:return self._poll(time.time() if now is None else now)
            except Exception:
                # Keep installation context, never stale account/vehicle values.
                base={k:self.info.get(k) for k in ('game','patch','installed','previous','region')}
                try:
                    m=self.state()
                    base.update(game=m['game'],installed=m['current']['version'] if m['current'] else None,previous=m['previous'] is not None,region=m['region'])
                except Exception:pass
                return self.report('Invalid or unavailable Connector data',**base)
    def _poll(self,now):
        m=self.state();game=game_candidate(m['game'] or '') if m['game'] else detect_game()
        base={'game':str(game) if game else m['game'],'patch':None,'installed':m['current']['version'] if m['current'] else None,'previous':m['previous'] is not None,'region':m['region']}
        if game is None:return self.report('Game folder not found',**base)
        patch=game_patch(game);base['patch']=patch
        if not m['current']:return self.report('Not installed',**base)
        if patch!=m['patch']:return self.report('Game updated — compatible reinstall required',**base)
        if not compatible(m['current'],patch):return self.report('Connector compatibility warning',**base)
        mod,ini=self.paths(game,patch);self.owned(m,mod,ini)
        if not mod.is_file() or not ini.is_file():return self.report('Connector missing — repair required',**base)
        st=mod.stat();stamp=(mod,st.st_size,st.st_mtime_ns,st.st_ctime_ns,m['current']['sha256'])
        if stamp!=self.mod_stamp:
            self.mod_stamp=stamp;self.mod_ok=False
            try:validate_mod(read_limited(mod,LIMIT),m['current']);self.mod_ok=True
            except Exception:pass
        if not self.mod_ok:return self.report('Connector damaged — repair required',**base)
        cfg=read_config(ini)
        if cfg['region']!=m['region']:return self.report('Connector configuration changed — repair required',**base)
        self.folder.mkdir(exist_ok=True)
        if cfg['lite_path']!=str(self.folder):
            if self.closed():
                atomic_bytes(ini,config_bytes(self.folder,m['region'],self.owner))
                self.log.info('CONNECTOR_DESTINATION_REPAIRED')
            else:return self.report('Lite moved — close game to repair destination',**base)
        path=checked_path(self.folder,'connector.json')
        if not path.is_file():return self.report('Game not running' if self.process_state(now) else 'Waiting for connection',**base)
        raw=read_limited(path,SNAP_LIMIT);s=parse_json(raw);digest=hashlib.sha256(raw).hexdigest()
        required={'schema','connector_version','installation','region','game_version','session','revision','heartbeat_at','status','account','selected_tank','error'}
        # 0.1.0/0.1.1 remain readable during application-first upgrades.
        need(isinstance(s,dict),'Invalid snapshot envelope')
        fields=required|{'username'} if version(m['current']['version'])>=version('0.1.2') else required
        if version(m['current']['version'])>=version('0.1.3'):fields=fields|{'resources'}
        if version(m['current']['version'])>=version('0.1.4'):fields=fields|{'garage'}
        need(set(s)==fields,'Invalid snapshot envelope')
        if type(s['schema']) is not int or s['schema']!=SCHEMA or s['connector_version']!=m['current']['version'] or s['installation']!=self.owner or s['region']!=m['region'] or s['game_version']!=patch:
            return self.report('Waiting for current Connector session',**base)
        hb=s['heartbeat_at']
        need(type(hb) in (int,float) and math.isfinite(hb),'Invalid heartbeat')
        if not -5<=now-hb<=25:return self.report('Game not running' if self.process_state(now) else 'Disconnected — no recent heartbeat',**base)
        sid=s['session'];rev=s['revision']
        need(isinstance(sid,str) and HEX32.fullmatch(sid) and type(rev) is int and rev>0,'Invalid session or revision')
        if self.last and self.last[0]!=sid:
            self.retired.add(self.last[0]);need(len(self.retired)<=4096,'Too many retired sessions')
        need(sid not in self.retired,'Retired session')
        if self.last and self.last[0]==sid:need(rev>self.last[1] or rev==self.last[1] and digest==self.last_digest,'Out-of-order snapshot')
        status=s['status'];key=s['account'];tank=s['selected_tank'];err=s['error'];username=s.get('username');resources=s.get('resources');garage=s.get('garage')
        need(err is None or isinstance(err,str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,79}',err),'Invalid field error')
        statuses={'starting':'Starting','stopped':'Game not running','outside_garage':'Outside garage','waiting_for_sync':'Waiting for account synchronisation','error':'Game collection failed','garage':'Connected'}
        need(status in statuses,'Invalid game state')
        if status=='garage':
            need(isinstance(key,str) and HEX24.fullmatch(key),'Invalid account identifier')
            need(username is None or isinstance(username,str) and 0<len(username)<=64 and bool(username.strip()) and username.isprintable(),'Invalid account username')
            if version(m['current']['version'])>=version('0.1.3'):validate_resources(resources)
            if garage is not None:
                try:validate_snapshot(garage,patch,hb)
                except ValueError:garage=None # Keep valid heartbeat/resources; never adopt malformed ownership.
            if tank is not None:
                need(isinstance(tank,dict) and set(tank)=={'tank_id','name'} and type(tank['tank_id']) is int and tank['tank_id']>0 and isinstance(tank['name'],str) and 0<len(tank['name'])<=256 and tank['name'].isprintable(),'Invalid selected tank')
        else:need(key is None and tank is None and username is None and resources is None and garage is None,'Unexpected non-garage data')
        self.last=(sid,rev);self.last_digest=digest
        if self.available and compatible(self.available,patch) and version(self.available['version'])>version(m['current']['version']):
            base['update']=True
        return self.report(statuses[status],**base,account=key,username=username,resources=resources,garage=garage,tank=tank,heartbeat=hb)
    def diagnostic(self):
        i=self.info
        return i['state']+'; installed '+str(i['installed'] or '—')+'; available '+str(i['available'] or '—')+'; game '+str(i['patch'] or '—')
