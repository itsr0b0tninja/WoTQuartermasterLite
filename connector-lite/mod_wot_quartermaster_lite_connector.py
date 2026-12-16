# -*- coding: utf-8 -*-
"""Quartermaster Lite read-only garage connection. Local files only.
INI discovery, atomic writer, identity and heartbeat adapted from Full 0.1.12.
No battle hooks, commands, input automation, file collection or external requests.
"""
import os, time, json, io, re, hashlib, uuid
import xml.etree.ElementTree as ET
import BigWorld
try: import ConfigParser as configparser
except ImportError: import configparser
try: text_type=unicode
except NameError: text_type=str
VERSION='0.1.3'
INTERVAL=5.0

def log(message):
    print('[Quartermaster Lite Connector] '+message)

def atomic_write(path, data, durable=False):
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        try:
            os.makedirs(folder)
        except OSError:
            if not os.path.isdir(folder):
                raise
    temp = path + '.tmp'
    try:
        with open(temp, 'wb') as stream:
            stream.write(json.dumps(data, ensure_ascii=True, indent=2,
                                    sort_keys=True).encode('ascii'))
            if durable:stream.flush();os.fsync(stream.fileno())
        if os.name == 'nt':
            # Preserve previous complete export if replacement fails.
            try:
                import ctypes
            except ImportError:
                # Some embedded runtimes lack ctypes; rename with backup.
                backup = path + '.bak'
                if os.path.exists(backup):
                    os.remove(backup)
                if os.path.exists(path):
                    os.rename(path, backup)
                try:
                    os.rename(temp, path)
                except Exception:
                    if os.path.exists(backup) and not os.path.exists(path):
                        os.rename(backup, path)
                    raise
                if os.path.exists(backup):
                    os.remove(backup)
            else:
                move = ctypes.windll.kernel32.MoveFileExW
                move.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
                move.restype = ctypes.c_int
                if not move(text_type(temp), text_type(path), 1):
                    raise OSError('MoveFileExW failed: %s' % ctypes.GetLastError() if hasattr(ctypes, 'GetLastError') else 'MoveFileExW failed')
        else:
            os.rename(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass



def config():
    roots=[os.getcwd(),os.path.dirname(os.getcwd())]
    try:
        import ResMgr
        roots.extend([ResMgr.appDirectory(),os.path.dirname(os.path.normpath(ResMgr.appDirectory()))])
    except Exception: pass
    for root in roots:
        try:
            version=None
            for el in ET.parse(os.path.join(root,'version.xml')).getroot().iter():
                if el.tag.lower() in ('version','versionname','clientversion') and el.text:
                    m=re.search(r'\d+\.\d+\.\d+\.\d+',el.text)
                    if m:version=m.group(0);break
            if not version:continue
            path=os.path.join(root,'mods',version,'quartermaster_lite.ini')
            if not os.path.isfile(path):continue
            p=configparser.RawConfigParser()
            with io.open(path,'r',encoding='utf-8-sig') as stream:
                if hasattr(p,'read_file'):p.read_file(stream)
                else:p.readfp(stream)
            dest=p.get('Connector','lite_path')
            region=p.get('Connector','region')
            token=p.get('Connector','installation')
            if not os.path.isabs(dest) or not os.path.isdir(dest) or region not in ('eu','na','asia') or not re.match(r'^[a-f0-9]{32}$',token):raise ValueError('Invalid Lite configuration')
            return dest,region,token,version
        except (IOError,OSError):continue
    raise ValueError('Lite connector.ini not found')

def account_key(player):
    dbid=int(player.databaseID)
    if dbid<=0:raise ValueError('No valid account')
    return hashlib.sha256(('wot-local:'+str(dbid)).encode('ascii')).hexdigest()[:24]

def account_name(player):
    # The live PlayerAccount nickname; never substitute the internal account ID.
    try:
        name=player.name
        if isinstance(name,bytes):name=name.decode('utf-8')
        if not isinstance(name,text_type) or not 0<len(name)<=64 or not name.strip():return None
        if any(ord(c)<32 or 127<=ord(c)<=159 for c in name):return None
        return name
    except Exception:return None

# Reuse Full's synced cache.items.stats field names and integer/boolean semantics.
try: integer_types=(int,long)
except NameError: integer_types=(int,)
RESOURCE_FIELDS=(('credits','credits'),('gold','gold'),('bonds','crystal'),('free_xp','freeXP'))
def account_resources(cache):
    data=dict((k,None) for k in ('credits','gold','bonds','free_xp','premium','premium_expiry'))
    try:stats=cache.items.stats
    except Exception:return data
    def number(attr):
        try:
            value=getattr(stats,attr)
            if isinstance(value,integer_types) and not isinstance(value,bool) and 0<=value<=9007199254740991:return int(value)
        except Exception:pass
        return None
    for key,attr in RESOURCE_FIELDS:data[key]=number(attr)
    try:
        value=stats.isPremium
        if isinstance(value,bool):data['premium']=value
    except Exception:pass
    if data['premium'] is True:data['premium_expiry']=number('activePremiumExpiryTime')
    return data

def selected_tank(current):
    if not current.isPresent():return None
    veh=current.item
    tank_id=int(veh.intCD)
    if tank_id<=0:raise ValueError('Invalid selected tank')
    name=veh.userName
    if not isinstance(name,text_type):name=name.decode('utf-8','replace') if isinstance(name,bytes) else text_type(name)
    return {'tank_id':tank_id,'name':name[:256]}

class Connector(object):
    def __init__(self):
        self.active=False;self.callback=None;self.cfg=None
        self.session=None;self.revision=0
    def publish(self,status,account=None,tank=None,error=None,username=None,resources=None):
        dest,region,token,version=self.cfg
        self.revision+=1
        atomic_write(os.path.join(dest,'connector.json'),dict(schema=1,connector_version=VERSION,installation=token,
            region=region,game_version=version,session=self.session,revision=self.revision,heartbeat_at=time.time(),
            status=status,account=account,username=username,resources=resources,selected_tank=tank,error=error))
    def tick(self):
        self.callback=None
        if not self.active:return
        try:
            from helpers import dependency,isPlayerAccount
            from skeletons.gui.shared import IItemsCache
            from CurrentVehicle import g_currentVehicle
            if not isPlayerAccount():self.publish('outside_garage')
            else:
                cache=dependency.instance(IItemsCache)
                if cache is None or cache.waitForSync or not cache.isSynced():self.publish('waiting_for_sync')
                else:
                    player=BigWorld.player();key=account_key(player);username=account_name(player);resources=account_resources(cache)
                    try:self.publish('garage',key,selected_tank(g_currentVehicle),username=username,resources=resources)
                    except Exception as exc:self.publish('garage',key,None,type(exc).__name__,username=username,resources=resources)
        except Exception as exc:
            try:self.publish('error',error=type(exc).__name__)
            except Exception:pass
        finally:
            if self.active:self.callback=BigWorld.callback(INTERVAL,self.tick)
    def start(self):
        if self.active:return
        self.cfg=config();self.session=uuid.uuid4().hex;self.revision=0
        self.active=True
        try:
            self.publish('starting');self.callback=BigWorld.callback(1.0,self.tick)
            log('Started v'+VERSION)
        except Exception:
            self.active=False;raise
    def stop(self):
        self.active=False
        if self.callback is not None:
            try:BigWorld.cancelCallback(self.callback)
            except Exception:pass
        self.callback=None
        if self.cfg:
            try:self.publish('stopped')
            except Exception:pass

_connector=Connector()
def init():
    try:_connector.start()
    except Exception as exc:log('Startup failed: '+type(exc).__name__)
def fini():
    try:_connector.stop()
    except Exception as exc:log('Shutdown failed: '+type(exc).__name__)
