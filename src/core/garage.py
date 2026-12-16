"""Read-only owned-vehicle service. Validated complete snapshots, account-local
cache, no game writes or catalogue duplication. Live collection runs in the
Connector worker; only changed, bounded projections are persisted.
"""
import copy,json,math,re,time
from .foundation import atomic_text
from .modules import checked_path,read_limited,parse_json

LIMIT=8*1024*1024+65536
MAX_TANKS=5000
KEY=re.compile(r'(eu|na|asia)-[a-f0-9]{24}\Z')
PATCH=re.compile(r'\d{1,5}(?:\.\d{1,5}){3}\Z')
NATIONS=('USSR','Germany','USA','China','France','UK','Japan','Czechoslovakia','Sweden','Poland','Italy')
CLASSES={'lightTank':'Light','mediumTank':'Medium','heavyTank':'Heavy','AT-SPG':'TD','SPG':'SPG'}
SYMBOLS={'Light':'◇','Medium':'◈','Heavy':'◆','TD':'▽','SPG':'□','Unknown':'?'}
TYPES=('Standard','Premium','Collector','Rental','Unknown')
SORTS=('Name','Tier','Nation','Class')
FIELDS=('name','tier','nation_id','vehicle_class','elite','premium','collector','rental','xp','modules','equipment','ammunition','consumables')
MODULES=('gun','turret','engine','chassis','radio','fuelTank')
DEFAULT_FILTERS=dict(search='',nation='All',tiers=[],classes=[],vehicle_type='All',protected=False,sort='Tier')

def need(ok,msg='Invalid garage data'):
    if not ok:raise ValueError(msg)
def num(v,lo=0,hi=9007199254740991):
    return type(v) is int and lo<=v<=hi
def stamp(v):
    return type(v) in (int,float) and math.isfinite(v) and 0<=v<=253402300799
def text_ok(v):
    return isinstance(v,str) and 0<len(v)<=128 and v.isprintable() and bool(v.strip())
def item(v,shell=False):
    if v is None:return
    need(isinstance(v,dict) and set(v)==({'id','name','count'} if shell else {'id','name'}))
    need(num(v['id'],1,0xffffffff) and (v['name'] is None or text_ok(v['name'])))
    if shell:need(v['count'] is None or num(v['count'],0,1000000))
def row(r):
    need(isinstance(r,dict) and set(r)==set(FIELDS)|{'inventory_id','tank_id'})
    need(num(r['inventory_id'],1,0xffffffff) and num(r['tank_id'],1,0xffffffff))
    for k in ('name','vehicle_class'):need(r[k] is None or text_ok(r[k]))
    for k,lo,hi in (('tier',1,20),('nation_id',0,31),('xp',0,9007199254740991)):
        need(r[k] is None or num(r[k],lo,hi))
    for k in ('elite','premium','collector','rental'):need(r[k] is None or type(r[k]) is bool)
    if r['modules'] is not None:
        need(isinstance(r['modules'],dict) and set(r['modules'])==set(MODULES))
        for v in r['modules'].values():item(v)
    for k in ('equipment','ammunition','consumables'):
        if r[k] is None:continue
        need(isinstance(r[k],list) and len(r[k])<=32)
        for v in r[k]:item(v,k=='ammunition')
    return r
def validate_snapshot(s,patch=None,heartbeat=None):
    need(isinstance(s,dict) and set(s)=={'patch','observed_at','rows','slots','free','selected'})
    need(isinstance(s['patch'],str) and PATCH.fullmatch(s['patch']) and (patch is None or s['patch']==patch))
    need(stamp(s['observed_at']) and (heartbeat is None or -5<=heartbeat-s['observed_at']<=900))
    rows=s['rows'];need(isinstance(rows,list) and len(rows)<=MAX_TANKS)
    ids=set()
    for r in rows:
        row(r);need(r['inventory_id'] not in ids,'Duplicate owned vehicle');ids.add(r['inventory_id'])
    need(s['selected'] is None or num(s['selected'],1,0xffffffff) and s['selected'] in ids)
    need(s['slots'] is None or num(s['slots'],0,100000))
    need(s['free'] is None or s['slots'] is not None and num(s['free'],0,s['slots']))
    return s
def filters(v):
    need(isinstance(v,dict) and set(v)==set(DEFAULT_FILTERS),'Invalid garage filters')
    need(isinstance(v['search'],str) and len(v['search'])<=128 and (not v['search'] or v['search'].isprintable()))
    need(v['nation'] in ('All','Unknown',*NATIONS) and v['sort'] in SORTS and v['vehicle_type'] in ('All',*TYPES))
    for k,valid in (('tiers',range(1,21)),('classes',(*CLASSES.values(),'Unknown'))):
        a=v[k];need(isinstance(a,list) and len(a)<=len(valid))
        need(all((type(x) is int if k=='tiers' else isinstance(x,str)) and x in valid for x in a) and len(set(a))==len(a))
    need(type(v['protected']) is bool)
    return v
def validate_prefs(p):
    if 'garage_saved' in p:need(p['garage_saved'] is True)
    if 'garage_filters' in p:filters(p['garage_filters'])
    if 'garage_protected' in p:
        a=p['garage_protected'];need(isinstance(a,list) and len(a)<=MAX_TANKS and all(num(x,1,0xffffffff) for x in a) and len(set(a))==len(a))
def filename(key):
    need(isinstance(key,str) and KEY.fullmatch(key))
    return key+'.garage.json'
def validate_saved(d,key,created=None):
    need(isinstance(d,dict) and set(d)=={'schema','key','created','snapshot','cached'})
    need(type(d['schema']) is int and d['schema']==1 and d['key']==key and KEY.fullmatch(key))
    need(stamp(d['created']) and (created is None or d['created']==created))
    validate_snapshot(d['snapshot'])
    ids={str(r['inventory_id']) for r in d['snapshot']['rows']}
    c=d['cached'];need(isinstance(c,dict) and set(c)<=ids)
    for fields in c.values():need(isinstance(fields,list) and len(fields)<=len(FIELDS) and all(isinstance(k,str) and k in FIELDS for k in fields) and len(set(fields))==len(fields))
    return d
def saved_bytes(d):
    b=json.dumps(d,ensure_ascii=True,separators=(',',':'),sort_keys=True,allow_nan=False)+'\n'
    need(len(b.encode('ascii'))<=LIMIT,'Saved garage size limit')
    return b
def nation(r):
    v=r['nation_id'];return NATIONS[v] if type(v) is int and 0<=v<len(NATIONS) else 'Unknown'
def cls(r):return CLASSES.get(r['vehicle_class'],'Unknown')
def vehicle_type(r):
    if r['rental'] is True:return 'Rental'
    if r['premium'] is True:return 'Premium'
    if r['collector'] is True:return 'Collector'
    if all(r[k] is False for k in ('rental','premium','collector')):return 'Standard'
    return 'Unknown'
def title(r):return r['name'] or 'Vehicle '+str(r['tank_id'])
def select_rows(rows,prefs,protected):
    f=filters(prefs);q=f['search'].casefold().strip();p=set(protected)
    found=[r for r in rows if (not q or q in title(r).casefold()) and (f['nation']=='All' or nation(r)==f['nation']) and
           (not f['tiers'] or r['tier'] in f['tiers']) and (not f['classes'] or cls(r) in f['classes']) and
           (f['vehicle_type']=='All' or vehicle_type(r)==f['vehicle_type']) and (not f['protected'] or r['tank_id'] in p)]
    def key(r):
        name=title(r).casefold()
        v={'Name':name,'Tier':-(r['tier'] or 0),'Nation':nation(r),'Class':cls(r)}[f['sort']]
        return v,name,r['inventory_id']
    return sorted(found,key=key)
def merge(previous,snapshot):
    # Complete membership is authoritative; retain only previously verified
    # optional fields of the exact same inventory and vehicle, within a patch.
    old={}
    if previous and previous['snapshot']['patch']==snapshot['patch']:
        old={r['inventory_id']:r for r in previous['snapshot']['rows']}
    out=dict(snapshot);out['rows']=[];cached={}
    for r in snapshot['rows']:
        p=old.get(r['inventory_id']);new=dict(r);missing=[]
        if p and p['tank_id']==r['tank_id']:
            for field in FIELDS:
                if r[field] is None and p[field] is not None:
                    new[field]=p[field];missing.append(field)
        if missing:cached[str(r['inventory_id'])]=missing
        out['rows'].append(new)
    return out,cached

class GarageStore:
    def __init__(self,root,log):
        self.root=root;self.log=log;self.identity=None;self.data=None;self.live=False;self.warning='';self.revision=0;self.last_received=None
    def path(self,key):return checked_path(self.root,'accounts',filename(key))
    def activate(self,p):
        identity=(p['key'],p['created']) if p else None
        if identity==self.identity:return
        self.identity=identity;self.data=None;self.live=False;self.warning='';self.revision+=1;self.last_received=None
        if identity and p['preferences'].get('garage_saved'):
            try:self.data=validate_saved(parse_json(read_limited(self.path(identity[0]),LIMIT)),*identity)
            except Exception:
                self.warning='Saved garage unavailable — restore a verified backup.'
                self.log.warning('GARAGE_STORAGE_INVALID')
    def disconnect(self):
        if self.live:self.live=False;self.revision+=1
    def receive(self,p,report):
        self.activate(p)
        if not p or report.get('state')!='Connected' or p['key']!=str(report.get('region'))+'-'+str(report.get('account')):
            self.disconnect();return False
        s=report.get('garage')
        if s is None or self.warning:
            self.disconnect();return False
        # Core Connector already validated this complete envelope in its worker.
        try:
            if s==self.last_received:
                if not self.live:self.live=True;self.revision+=1
                return False
            validate_snapshot(s)
            snap,cached=merge(self.data,s)
            record=dict(schema=1,key=p['key'],created=p['created'],snapshot=snap,cached=cached)
            previous=self.data
            def content(d):
                return ({k:v for k,v in d['snapshot'].items() if k!='observed_at'},d['cached']) if d else None
            changed=content(previous)!=content(record)
            if changed:
                atomic_text(self.path(p['key']),saved_bytes(record))
                self.log.info('GARAGE_SAVED %d vehicles',len(snap['rows']))
            self.data=record;self.last_received=s;self.live=True
            if changed or not previous or previous['snapshot']['observed_at']!=snap['observed_at']:self.revision+=1
            return not p['preferences'].get('garage_saved')
        except Exception:
            self.disconnect();self.warning='Garage synchronisation failed — saved garage retained.'
            self.log.warning('GARAGE_SYNC_FAILED')
            return False

class Catalogue:
    """Small lookup cache for missing static presentation fields. No independent database."""
    def __init__(self):self.identity=None;self.cache={}
    def enrich(self,report,database):
        s=report.get('garage');active=database.active
        if s is None or not active or active['game_version']!=s['patch']:return report
        ident=(active['sha256'],s['patch'])
        if ident!=self.identity:self.identity=ident;self.cache={}
        keys={'name':'userName','tier':'level','nation_id':'nationID','vehicle_class':'type','premium':'isPremium','collector':'isCollectible'}
        missing={r['tank_id'] for r in s['rows'] if any(r[k] is None for k in keys) and r['tank_id'] not in self.cache}
        try:
            if missing:
                with database.read() as pack:
                    for cd in sorted(missing):
                        records=pack.native_records('vehicles',str(cd))
                        d={}
                        if len(records)==1 and records[0][5]:
                            i=json.loads(records[0][5]).get('identity',{})
                            def observed(k):
                                v=i.get(k)
                                return v.get('value') if isinstance(v,dict) and v.get('status')=='observed' else None
                            if observed('intCD')==cd:
                                for k,v in keys.items():d[k]=observed(v)
                        if len(self.cache)>=MAX_TANKS:self.cache.clear()
                        self.cache[cd]=d
            out=dict(s);out['rows']=[]
            for r in s['rows']:
                n=dict(r)
                for k,v in self.cache.get(r['tank_id'],{}).items():
                    if n[k] is None and v is not None:
                        candidate=n|{k:v}
                        try:row(candidate);n=candidate
                        except ValueError:pass
                out['rows'].append(n)
            validate_snapshot(out)
            return report|{'garage':out}
        except Exception:return report
