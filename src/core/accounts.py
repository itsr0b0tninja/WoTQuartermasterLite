"""Local isolated account profiles. No game writes, network, raw IDs or credentials."""
import copy,math,re,time
from .modules import checked_path,read_limited,parse_json,save_json
from .garage import GarageStore,validate_prefs,filters,DEFAULT_FILTERS,num,MAX_TANKS
KEY=re.compile(r'(eu|na|asia)-[a-f0-9]{24}\Z')
FIELDS=('credits','gold','bonds','free_xp','premium','premium_expiry')
LIMIT=512*1024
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
def validate_manual(values):
    require(isinstance(values,dict) and set(values)<=set(FIELDS),'Invalid manual resource fields')
    for key,value in values.items():
        require(value is None or (type(value) is bool if key=='premium' else type(value) is int and 0<=value<=(253402300799 if key=='premium_expiry' else 9007199254740991)),'Invalid manual resource value')
    require(values.get('premium') is not False or values.get('premium_expiry') is None,'Unexpected premium expiry')
    return values

def effective(p):
    if not p:return None
    values=p['resources'].copy();values.update(p['preferences'].get('manual_resources',{}))
    if values['premium'] is not True:values['premium_expiry']=None
    return values

def username_valid(v):
    return v is None or isinstance(v,str) and 0<len(v)<=64 and bool(v.strip()) and v.isprintable()
def validate_profile(p,key):
    require(KEY.fullmatch(key) and isinstance(p,dict) and set(p)=={'schema','key','username','created','last_sync','resources','preferences'})
    require(type(p['schema']) is int and p['schema']==1 and p['key']==key and username_valid(p['username']))
    require(timestamp(p['created']) and timestamp(p['last_sync']) and p['created']<=p['last_sync'])
    validate_resources(p['resources'])
    require(isinstance(p['preferences'],dict))
    validate_manual(p['preferences'].get('manual_resources',{}));validate_prefs(p['preferences'])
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
        self.root=root;self.log=log;self.garage=GarageStore(root,log);self.index={'schema':1,'active':None,'profiles':{}}
        self.profile=None;self.live=False;self.fresh=set();self.warning='';self.saved_at=0;self.dirty=False;self.last=None;self.connected=False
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
        self.garage.activate(self.profile)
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
        self.connected=r.get('state')=='Connected'
        if self.warning:return False
        try:
            if r.get('state')!='Connected' or not r.get('account'):
                if self.live and self.profile:self.dirty=True
                self.live=False;self.fresh=set();self.garage.disconnect();self.flush();return False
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
                    # Unindexed remnants (including removed profiles or older backups) are not adopted.
                    self.profile=dict(schema=1,key=key,username=None,created=hb,last_sync=hb,resources=dict.fromkeys(FIELDS),preferences={})
                    created=True
                self.dirty=True
            p=self.profile;self.live=True;self.fresh=set()
            if r.get('username') is not None and r['username']!=p['username']:
                require(username_valid(r['username']));p['username']=r['username'];self.dirty=True
            if values is not None:
                manual=p['preferences'].get('manual_resources',{})
                for k,v in values.items():
                    if v is not None or (k=='premium_expiry' and values['premium'] is False):
                        self.fresh.add(k)
                        if v!=p['resources'][k]:p['resources'][k]=v;self.dirty=True
                        if k in manual:del manual[k];self.dirty=True
                if values['premium'] is False and 'premium_expiry' in manual:
                    del manual['premium_expiry'];self.dirty=True
                if not manual:p['preferences'].pop('manual_resources',None)
            if p['resources']['premium'] is not True:p['resources']['premium_expiry']=None
            if hb>=p['last_sync']:p['last_sync']=hb
            if self.dirty or time.monotonic()-self.saved_at>=SAVE_INTERVAL:
                self.dirty=True;self.flush()
            self.garage.activate(p)
            if self.garage.receive(p,r):
                p['preferences']['garage_saved']=True;self.dirty=True;self.flush()
            if created:self.log.info('ACCOUNT_PROFILE_CREATED')
            elif switch:self.log.info('ACCOUNT_PROFILE_LOADED')
            return created
        except Exception:
            self.live=False;self.fresh=set();self.garage.disconnect();self.warning='Account synchronisation/storage failed — saved data retained where possible.'
            self.log.warning('ACCOUNT_SYNC_FAILED')
            return False
    def offline(self):
        require(not self.connected and not self.live and not self.warning,'Account changes available only offline')
    def select(self,key):
        self.offline();require(key in self.index['profiles'],'Unknown account')
        self.flush()
        profile=self.load(key)
        index=copy.deepcopy(self.index);index['active']=key
        validate_index(index);save_json(self.path('index.json'),index)
        self.index=index;self.profile=profile;self.fresh=set();self.dirty=False
        self.garage.activate(self.profile)
        self.log.info('ACCOUNT_OFFLINE_SELECTED')
    def remove(self,key):
        self.offline();require(key in self.index['profiles'],'Unknown account')
        self.flush()
        index=copy.deepcopy(self.index);del index['profiles'][key]
        if index['active']==key:index['active']=next(iter(sorted(index['profiles'])),None)
        profile=self.load(index['active']) if index['active'] else None
        path=self.path(key+'.json');validate_index(index)
        # Commit logical removal before deleting the unreferenced file. A remnant is never adopted.
        save_json(self.path('index.json'),index);self.index=index;self.profile=profile;self.dirty=False
        try:path.unlink(missing_ok=True)
        except OSError:self.log.warning('ACCOUNT_REMOVAL_FILE_RETAINED')
        try:self.garage.path(key).unlink(missing_ok=True)
        except OSError:self.log.warning('GARAGE_REMOVAL_FILE_RETAINED')
        self.garage.activate(self.profile)
        self.log.info('ACCOUNT_LOCAL_REMOVED')
    def edit(self,key,values):
        self.offline();require(self.profile and self.profile['key']==key,'Active account changed')
        values=validate_manual(copy.deepcopy(values))
        p=copy.deepcopy(self.profile)
        manual=p['preferences'].get('manual_resources',{}).copy();manual.update(values)
        merged=p['resources']|manual
        if merged['premium'] is not True and merged['premium_expiry'] is not None:
            if 'premium_expiry' in values and values['premium_expiry'] is not None:raise ValueError('Premium expiry requires active premium')
            manual['premium_expiry']=None
        validate_manual(manual)
        if manual:p['preferences']['manual_resources']=manual
        else:p['preferences'].pop('manual_resources',None)
        validate_profile(p,key);save_json(self.path(key+'.json'),p)
        self.profile=p;self.log.info('ACCOUNT_MANUAL_SAVED')
    def reset(self,key):
        self.offline();require(self.profile and self.profile['key']==key,'Active account changed')
        p=copy.deepcopy(self.profile);p['preferences'].pop('manual_resources',None)
        save_json(self.path(key+'.json'),p);self.profile=p;self.log.info('ACCOUNT_MANUAL_RESET')
    def garage_preferences(self):
        p=self.profile['preferences'] if self.profile else {}
        return copy.deepcopy(p.get('garage_filters',DEFAULT_FILTERS)),set(p.get('garage_protected',[]))
    def set_garage_filters(self,key,value):
        require(self.profile and self.profile['key']==key and not self.warning,'Active account changed')
        value=filters(copy.deepcopy(value))
        if value!=self.profile['preferences'].get('garage_filters',DEFAULT_FILTERS):
            self.profile['preferences']['garage_filters']=value;self.dirty=True;self.flush()
    def protect_tank(self,key,tank_id):
        require(self.profile and self.profile['key']==key and not self.warning,'Active account changed')
        require(num(tank_id,1,0xffffffff) and self.garage.data and any(r['tank_id']==tank_id for r in self.garage.data['snapshot']['rows']),'Tank unavailable')
        _,protected=self.garage_preferences()
        if tank_id in protected:protected.remove(tank_id)
        else:
            require(len(protected)<MAX_TANKS,'Protection limit')
            protected.add(tank_id)
        self.profile['preferences']['garage_protected']=sorted(protected);self.dirty=True;self.flush()
    def manual(self):
        return set(self.profile['preferences'].get('manual_resources',{})) if self.profile else set()
    def close(self):
        if self.profile and not self.warning:
            self.dirty=True
            try:self.flush()
            except Exception:self.log.warning('ACCOUNT_SAVE_FAILED')
    def view(self):
        p=copy.deepcopy(self.profile)
        if p:p['resources']=effective(p)
        return p,self.live,set(self.fresh),self.warning
    def summaries(self):
        return copy.deepcopy(self.index['profiles'])
