"""Local isolated account profiles. No game writes, network, raw IDs or credentials."""
import copy,math,re,time
from .modules import checked_path,read_limited,parse_json,save_json
KEY=re.compile(r'(eu|na|asia)-[a-f0-9]{24}\Z')
FIELDS=('credits','gold','bonds','free_xp','premium','premium_expiry')
LIMIT=65536
MAX_PROFILES=128
SAVE_INTERVAL=60
def require(ok,msg='Invalid account data'):
    if not ok:raise ValueError(msg)
def timestamp(v):
    return type(v) in (int,float) and math.isfinite(v) and 0<=v<=253402300799
def validate_resources(data):
    require(isinstance(data,dict) and set(data)==set(FIELDS),'Invalid resource envelope')
    for k,v in data.items():
        require(v is None or (type(v) is bool if k=='premium' else type(v) is int and 0<=v<=9007199254740991),'Invalid resource value')
    require(data['premium'] is True or data['premium_expiry'] is None,'Unexpected premium expiry')
    return data
def username_valid(v):
    return v is None or isinstance(v,str) and 0<len(v)<=64 and bool(v.strip()) and v.isprintable()
def validate_profile(p,key):
    require(KEY.fullmatch(key) and isinstance(p,dict) and set(p)=={'schema','key','username','created','last_sync','resources','preferences'})
    require(type(p['schema']) is int and p['schema']==1 and p['key']==key and username_valid(p['username']))
    require(timestamp(p['created']) and timestamp(p['last_sync']) and p['created']<=p['last_sync'])
    validate_resources(p['resources'])
    require(isinstance(p['preferences'],dict))
    return p
def validate_index(i):
    require(isinstance(i,dict) and set(i)=={'schema','active','profiles'} and type(i['schema']) is int and i['schema']==1)
    rows=i['profiles'];require(isinstance(rows,dict) and len(rows)<=MAX_PROFILES)
    for key,row in rows.items():
        require(KEY.fullmatch(key) and isinstance(row,dict) and set(row)=={'username','last_sync'} and username_valid(row['username']) and timestamp(row['last_sync']))
    require(i['active'] is None or i['active'] in rows)
    return i
def validate_backup_file(name,raw):
    obj=parse_json(raw)
    if name=='accounts/index.json':return validate_index(obj)
    key=name.split('/')[1][:-5]
    return validate_profile(obj,key)
class Accounts:
    def __init__(self,root,log):
        self.root=root;self.log=log;self.index={'schema':1,'active':None,'profiles':{}}
        self.profile=None;self.live=False;self.fresh=set();self.warning='';self.saved_at=0;self.dirty=False;self.last=None
        try:
            path=self.path('index.json')
            if path.exists():
                self.index=validate_index(parse_json(read_limited(path,LIMIT)))
                if self.index['active']:self.profile=self.load(self.index['active'])
            else:
                require(not any(KEY.fullmatch(p.stem) for p in path.parent.glob('*.json')),'Account index missing')
        except Exception:
            self.warning='Account storage unreadable — restore a verified backup; existing files retained.'
            self.log.warning('ACCOUNT_STORAGE_INVALID')
    def path(self,name):return checked_path(self.root,'accounts',name)
    def load(self,key):
        require(KEY.fullmatch(key))
        return validate_profile(parse_json(read_limited(self.path(key+'.json'),LIMIT)),key)
    def flush(self):
        if self.warning or not self.dirty or not self.profile:return
        p=self.profile;key=p['key'];i=copy.deepcopy(self.index)
        i['active']=key;i['profiles'][key]={'username':p['username'],'last_sync':p['last_sync']}
        validate_profile(p,key);validate_index(i)
        save_json(self.path(key+'.json'),p);save_json(self.path('index.json'),i)
        self.index=i;self.saved_at=time.monotonic();self.dirty=False
    def apply(self,r):
        """Only accept already-validated Connector reports, on the UI thread."""
        if self.warning:return False
        try:
            if r.get('state')!='Connected' or not r.get('account'):
                if self.live and self.profile:self.dirty=True
                self.live=False;self.fresh=set();self.flush();return False
            key=str(r.get('region'))+'-'+r['account'];require(KEY.fullmatch(key))
            hb=r['heartbeat'];require(timestamp(hb))
            if self.last is not None and hb<self.last:return False
            require(username_valid(r.get('username')))
            values=r.get('resources')
            if values is not None:validate_resources(values)
            self.last=hb
            previous=self.profile['key'] if self.profile else None
            created=False;switch=key!=previous
            if switch:
                if self.profile:self.dirty=True
                self.flush()
                if key in self.index['profiles']:self.profile=self.load(key)
                else:
                    require(len(self.index['profiles'])<MAX_PROFILES,'Account profile limit')
                    path=self.path(key+'.json')
                    if path.exists():self.profile=self.load(key)
                    else:
                        self.profile=dict(schema=1,key=key,username=None,created=hb,last_sync=hb,resources=dict.fromkeys(FIELDS),preferences={})
                        created=True
                self.dirty=True
            p=self.profile;self.live=True;self.fresh=set()
            if r.get('username') is not None and r['username']!=p['username']:
                require(username_valid(r['username']));p['username']=r['username'];self.dirty=True
            if values is not None:
                for k,v in values.items():
                    if v is not None or (k=='premium_expiry' and values['premium'] is False):
                        self.fresh.add(k)
                        if v!=p['resources'][k]:p['resources'][k]=v;self.dirty=True
            if p['resources']['premium'] is not True:p['resources']['premium_expiry']=None
            if hb>=p['last_sync']:p['last_sync']=hb
            if self.dirty or time.monotonic()-self.saved_at>=SAVE_INTERVAL:
                self.dirty=True;self.flush()
            if created:self.log.info('ACCOUNT_PROFILE_CREATED')
            elif switch:self.log.info('ACCOUNT_PROFILE_LOADED')
            return created
        except Exception:
            self.live=False;self.fresh=set();self.warning='Account synchronisation/storage failed — saved data retained where possible.'
            self.log.warning('ACCOUNT_SYNC_FAILED')
            return False
    def close(self):
        if self.profile and not self.warning:
            self.dirty=True
            try:self.flush()
            except Exception:self.log.warning('ACCOUNT_SAVE_FAILED')
    def view(self):
        return copy.deepcopy(self.profile),self.live,set(self.fresh),self.warning
    def summaries(self):
        return copy.deepcopy(self.index['profiles'])
