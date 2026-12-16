"""Portable foundation. Atomic text and portable path patterns adapted from Full A-v0.4.1."""
import configparser
import io
import os
import sys
import tempfile
import logging
import re
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

VERSION = '0.2.4'
PRODUCT = 'WoTQuartermasterLite'
COPYRIGHT = 'ItsR0b0tNinja / CJ Shanks'
FOLDERS = ('modules', 'components', 'database', 'accounts', 'assets', 'cache', 'updates', 'backups', 'logs')
MARKER = '.quartermaster-lite'
DEFAULTS = {'geometry': '', 'maximized': 'yes', 'monitor': '', 'monitor_x': '', 'monitor_y': '', 'selected_page': 'Advisor',
    'advisor_side':'left','restore_position':'yes','restore_size':'yes','restore_page':'yes',
    'auto_updates':'yes','update_interval':'24','download_mode':'ask','notify_success':'yes',
    'log_level':'Minimal','log_days':'7','log_limit':'10'}


def atomic_text(path, value):
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def default_root():
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2] / 'portable-lite'


def bundled_assets():
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2])) / 'assets'


def unsafe(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()


def validate_root(root):
    root = Path(root).resolve()
    if (root / '.quartermaster-alpha').exists() or unsafe(root / '.quartermaster-alpha') or (root / 'WoTQuartermaster.exe').exists():
        raise ValueError('Full installation detected. Choose a separate writable folder for Lite.')
    for name in (*FOLDERS, MARKER, 'settings.ini', '.instance.lock'):
        p = root / name
        if unsafe(p) or (p.exists() and (p.is_dir() != (name in FOLDERS))):
            raise ValueError('Unsafe or conflicting installation path: ' + name)
    marker = root / MARKER
    if marker.exists():
        from uuid import UUID
        try:
            prefix, identifier = marker.read_text(encoding='utf-8').splitlines()
            if prefix != 'quartermaster-lite-installation-v1':
                raise ValueError()
            UUID(identifier)
        except (ValueError, UnicodeError):
            raise ValueError('Invalid Lite installation marker.') from None
    elif any((root / n).exists() for n in ('settings.ini', 'data', *FOLDERS)):
        raise ValueError('Unknown existing installation. Choose a separate folder for Lite.')
    return root


def prepare(root):
    root = validate_root(root)
    root.mkdir(parents=True, exist_ok=True)
    marker = root / MARKER
    if not marker.exists():
        atomic_text(marker, 'quartermaster-lite-installation-v1\n' + str(uuid4()) + '\n')
    for n in FOLDERS:
        (root / n).mkdir(exist_ok=True)
    if not (root / 'settings.ini').exists():
        Settings(root).save()
    return root


BOOL_KEYS={k for k,v in DEFAULTS.items() if v in ('yes','no')}
CHOICES={'advisor_side':('left','right'),'update_interval':('12','24','48','168'),
    'download_mode':('ask','auto'),'log_level':('Minimal','Normal','Debug'),
    'log_days':('3','7','14','30'),'log_limit':('5','10','25','50')}
CATEGORIES={'appearance':('advisor_side','restore_position','restore_size','restore_page'),
    'updates':('auto_updates','update_interval','download_mode','notify_success'),
    'logs':('log_level','log_days','log_limit')}

def valid_setting(key,value):
    if key not in DEFAULTS or not isinstance(value,str) or len(value)>16384 or any(c in value for c in '\x00\n\r'):
        return False
    if key in BOOL_KEYS: return value in ('yes','no')
    if key in CHOICES: return value in CHOICES[key]
    if key in ('monitor_x','monitor_y') and value:
        try: int(value)
        except ValueError: return False
    return True

def parse_settings(text):
    if len(text)>256*1024: raise ValueError('Settings file too large')
    parser=configparser.ConfigParser(interpolation=None)
    parser.read_string(text); section=parser['Application']
    values={k:section.get(k,v) for k,v in DEFAULTS.items()}
    if not all(valid_setting(k,v) for k,v in values.items()): raise ValueError('Invalid setting')
    return parser,values

class Settings:
    def __init__(self, root):
        self.path=Path(root)/'settings.ini'
        self.lastgood=Path(root)/'settings.lastgood.ini'
        self.values=DEFAULTS.copy(); self.warning=''; self.recovered=False
        self.parser=configparser.ConfigParser(interpolation=None)
        if self.path.exists():
            try: self.parser,self.values=self.read(self.path)
            except (KeyError,OSError,ValueError,UnicodeError,configparser.Error):
                try:
                    self.parser,self.values=self.read(self.lastgood)
                    self.recovered=True
                    atomic_text(self.path,self.lastgood.read_text(encoding='utf-8'))
                except (KeyError,OSError,ValueError,UnicodeError,configparser.Error):
                    self.values=DEFAULTS.copy()
                    self.warning='Unreadable settings: safe defaults used; original retained.'
    @staticmethod
    def read(path):
        if unsafe(path) or not path.is_file() or path.stat().st_size>256*1024:
            raise ValueError('Unsafe or invalid settings file')
        return parse_settings(path.read_text(encoding='utf-8'))
    def save(self,**changes):
        if self.warning: return False
        if not all(valid_setting(k,v) for k,v in changes.items()):
            raise ValueError('Invalid setting change')
        if unsafe(self.path) or unsafe(self.lastgood): raise ValueError('Unsafe settings path')
        values=self.values|changes
        if not self.parser.has_section('Application'): self.parser.add_section('Application')
        self.parser['Application'].update(values)
        stream=io.StringIO(); self.parser.write(stream); text=stream.getvalue()
        parse_settings(text)
        atomic_text(self.path,text)
        atomic_text(self.lastgood,text)
        self.values=values
        return True
    def reset(self,category):
        return self.save(**{k:DEFAULTS[k] for k in CATEGORIES[category]})

# Full-style bounded local redaction; avoid recording raw payloads or credentials.
SECRET=re.compile(r"""(?i)\b(password|passwd|access[_ -]?token|refresh[_ -]?token|authorization|api[_ -]?key|secret|cookie|session[_ -]?token|player[_ -]?name)\b['"]?\s*[:=]\s*(?:bearer\s+)?(?:"[^"\n]*"|'[^'\n]*'|[^\s,;]+)""")
PATH=re.compile(r"""(?i)(?:[a-z]:[\\/]|\\\\|/(?:home|Users|mnt|tmp|opt|var|private)/)[^\n\r"'<>|]+""")
URL=re.compile(r'https?://[^\s<>"\']+')
EMAIL=re.compile(r'\b[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}\b')
IMPORTANT=re.compile(r'^(STARTUP|SHUTDOWN|SMOKE_|UPDATE_|MODULE_INSTALLED|MODULE_LOADED|MODULE_SMOKE_|BACKUP_|RESTORE_|REPAIR_|SETTINGS_|DATABASE_|CONNECTOR_INSTALL_COMPLETE|CONNECTOR_UNINSTALLED|CONNECTOR_DESTINATION_REPAIRED|CONNECTOR_SMOKE_|CONNECTOR_VERIFY_OK|ACCOUNT_)')
def clean(value):
    s=SECRET.sub(lambda m:m.group(1)+'=[redacted]',str(value))
    s=URL.sub('[URL redacted]',s)
    s=PATH.sub('[path redacted]',s)
    return EMAIL.sub('[email redacted]',s)[:8192]

class PrivateFormatter(logging.Formatter):
    def format(self,record):
        return clean(super().format(record))

class ModeFilter(logging.Filter):
    def __init__(self,mode): super().__init__(); self.mode=mode
    def filter(self,record):
        if self.mode=='Debug': return True
        if self.mode=='Normal': return record.levelno>=logging.INFO
        return record.levelno>=logging.WARNING or bool(IMPORTANT.match(record.getMessage()))

def log_paths(root):
    p=Path(root)/'logs'
    return [x for x in p.glob('quartermaster.log*') if re.fullmatch(r'quartermaster\.log(?:\.[1-9][0-9]*)?',x.name) and x.is_file() and not unsafe(x)]

def prune_logs(root,days,limit):
    paths=log_paths(root); active=Path(root)/'logs'/'quartermaster.log'
    now=time.time()
    for p in paths:
        if p!=active and now-p.stat().st_mtime>days*86400:
            try: p.unlink(missing_ok=True)
            except PermissionError: pass
    paths=sorted(log_paths(root),key=lambda p:p.stat().st_mtime)
    total=sum(p.stat().st_size for p in paths)
    for p in paths:
        if total<=limit: break
        if p==active: continue
        size=p.stat().st_size
        try: p.unlink(missing_ok=True); total-=size
        except PermissionError: pass

def trim_active_log(path,days,cap):
    if not path.exists(): return
    # Read only a bounded tail, preserve timestamped records younger than the configured age.
    with path.open('rb') as f:
        size=path.stat().st_size; count=min(size,cap)
        f.seek(size-count); raw=f.read(count)
    lines=raw.decode('utf-8',errors='replace').splitlines(keepends=True)
    if count<size and lines: lines=lines[1:]
    cutoff=time.time()-days*86400; kept=[]; retain=False
    for line in lines:
        try: retain=datetime.strptime(line[:19],'%Y-%m-%d %H:%M:%S').timestamp()>=cutoff
        except ValueError: pass
        if retain: kept.append(line)
    if count<size or len(kept)!=len(lines):
        atomic_text(path,''.join(kept))

def setup_logging(root,max_bytes=None,backups=3):
    path=Path(root)/'logs'/'quartermaster.log'
    prefs=Settings(root).values
    mode=prefs['log_level']; cap=int(prefs['log_limit'])*1024**2
    size=max_bytes if max_bytes is not None else cap//(backups+1)
    for p in [path,*(path.with_name(path.name+'.'+str(i)) for i in range(1,backups+1))]:
        if unsafe(p) or (p.exists() and not p.is_file()): raise ValueError('Unsafe log file')
    logger=logging.getLogger('quartermaster'); logger.setLevel(logging.DEBUG if mode=='Debug' else logging.INFO); logger.propagate=False
    for h in tuple(logger.handlers): logger.removeHandler(h); h.close()
    prune_logs(root,int(prefs['log_days']),cap)
    try: trim_active_log(path,int(prefs['log_days']),cap)
    except PermissionError: pass  # The update helper may still hold the log briefly.
    h=RotatingFileHandler(path,maxBytes=size,backupCount=backups,encoding='utf-8')
    h.setFormatter(PrivateFormatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    h.addFilter(ModeFilter(mode))
    if path.stat().st_size>=size:
        try: h.doRollover()
        except PermissionError: pass
    prune_logs(root,int(prefs['log_days']),cap)
    logger.addHandler(h)
    return logger
