"""Bounded local display-name corrections from authenticated Connector reports.

Never change QMPACK, protected rules or account state. Only the native vehicle
identity.userName field is currently collected by both Collector and Lite.
Names are installation-local presentation information, not gameplay statistics.
"""
import copy,json,re
from .modules import checked_path,read_limited,parse_json,save_json
FILE='local-corrections.json'
LIMIT=65536
MAX_ROWS=32
PATCH=re.compile(r'\d{1,5}(?:\.\d{1,5}){3}\Z')
HEX=re.compile(r'[a-f0-9]{64}\Z')
def require(ok):
    if not ok:raise ValueError('Invalid local correction')
def name_ok(s):
    return isinstance(s,str) and 0<len(s)<=256 and s.isprintable() and bool(s.strip())
def patch_ok(s):
    return isinstance(s,str) and PATCH.fullmatch(s)
def version(s):return tuple(map(int,s.split('.')))
def validate(data):
    require(isinstance(data,dict) and set(data)=={'schema','game_version','base_sha256','vehicles'} and type(data['schema']) is int and data['schema']==1)
    require(patch_ok(data['game_version']) and isinstance(data['base_sha256'],str) and HEX.fullmatch(data['base_sha256']))
    rows=data['vehicles'];require(isinstance(rows,dict) and len(rows)<=MAX_ROWS)
    for key,value in rows.items():
        require(isinstance(key,str) and re.fullmatch(r'[1-9]\d{0,9}',key) and int(key)<=0xffffffff and name_ok(value))
    return data
def validate_backup(raw):return validate(parse_json(raw))
def base_name(pack,tank_id):
    rows=pack.native_records('vehicles',str(tank_id))
    if len(rows)!=1 or not rows[0][5]:return None
    doc=json.loads(rows[0][5]);identity=doc.get('identity')
    if not isinstance(identity,dict):return None
    ident=identity.get('intCD');name=identity.get('userName')
    if not isinstance(ident,dict) or not isinstance(name,dict):return None
    if ident.get('status')!='observed' or type(ident.get('value')) is not int or ident['value']!=tank_id:return None
    if name.get('status')!='observed' or not name_ok(name.get('value')):return None
    return name['value']

class Corrections:
    def __init__(self,root):
        self.path=checked_path(root,'database',FILE);self.data=None;self.last=None;self.warning=False
        try:
            if self.path.exists():self.data=validate_backup(read_limited(self.path,LIMIT))
        except Exception:self.warning=True
    def save(self,data):
        if self.warning:return
        if data==self.data:return
        validate(data);save_json(self.path,data);self.data=copy.deepcopy(data)
    def reconcile(self,pack,manifest,game_version=None):
        if self.warning or not self.data:return
        d=copy.deepcopy(self.data);patch=d['game_version']
        if patch_ok(game_version) and game_version!=patch:
            d.update(game_version=game_version,base_sha256=manifest['sha256'],vehicles={})
        elif version(manifest['game_version'])>version(patch):
            d.update(game_version=manifest['game_version'],base_sha256=manifest['sha256'],vehicles={})
        elif d['base_sha256']!=manifest['sha256']:
            for key,value in list(d['vehicles'].items()):
                base=base_name(pack,int(key))
                if base is None or base==value:del d['vehicles'][key]
            d['base_sha256']=manifest['sha256']
        self.save(d)
    def observe(self,pack,manifest,report):
        if self.warning:return
        patch=report.get('patch')
        if not patch_ok(patch):return
        self.reconcile(pack,manifest,patch)
        if report.get('state')!='Connected' or version(patch)<version(manifest['game_version']):return
        tank=report.get('tank')
        if not isinstance(tank,dict):return
        ident=tank.get('tank_id');name=tank.get('name')
        if type(ident) is not int or not 0<ident<=0xffffffff or not name_ok(name):return
        token=(manifest['sha256'],patch,ident,name)
        if token==self.last:return
        base=base_name(pack,ident)
        if base is None:self.last=token;return
        d=copy.deepcopy(self.data) if self.data and self.data['game_version']==patch else dict(schema=1,game_version=patch,base_sha256=manifest['sha256'],vehicles={})
        if self.data and patch!=self.data['game_version'] and version(patch)<version(manifest['game_version']):return
        key=str(ident)
        if base==name:d['vehicles'].pop(key,None)
        elif key in d['vehicles'] or len(d['vehicles'])<MAX_ROWS:d['vehicles'][key]=name
        if d['vehicles'] or self.data:self.save(d)
        self.last=token
    def effective(self,pack,manifest,tank_id,game_version=None):
        base=base_name(pack,tank_id)
        d=self.data
        if base is None or self.warning or not d or d['base_sha256']!=manifest['sha256']:return base
        if version(d['game_version'])<version(manifest['game_version']):return base
        if game_version is not None and d['game_version']!=game_version:return base
        return d['vehicles'].get(str(tank_id),base)
