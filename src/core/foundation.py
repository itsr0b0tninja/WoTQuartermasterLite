"""Portable foundation. Atomic text and portable path patterns adapted from Full A-v0.4.1."""
import configparser
import io
import os
import sys
import tempfile
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

VERSION = '0.1.2'
PRODUCT = 'WoTQuartermasterLite'
COPYRIGHT = 'ItsR0b0tNinja / CJ Shanks'
FOLDERS = ('modules', 'components', 'database', 'accounts', 'assets', 'cache', 'updates', 'backups', 'logs')
MARKER = '.quartermaster-lite'
DEFAULTS = {'geometry': '', 'maximized': 'yes', 'monitor': '', 'monitor_x': '', 'monitor_y': '', 'selected_page': 'Advisor'}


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


class Settings:
    def __init__(self, root):
        self.path = Path(root) / 'settings.ini'
        self.values = DEFAULTS.copy()
        self.warning = ''
        self.parser = configparser.ConfigParser(interpolation=None)
        if self.path.exists():
            try:
                self.parser.read_string(self.path.read_text(encoding='utf-8'))
                section = self.parser['Application']
                for k in DEFAULTS:
                    v = section.get(k, DEFAULTS[k])
                    if len(v) > 16384 or any(c in v for c in '\x00\n\r') or (k == 'maximized' and v not in ('yes', 'no')):
                        raise ValueError('Invalid setting')
                    if k in ('monitor_x', 'monitor_y') and v:
                        int(v)
                    self.values[k] = v
            except (KeyError, OSError, ValueError, UnicodeError, configparser.Error):
                self.values = DEFAULTS.copy()
                self.warning = 'Unreadable settings: safe defaults used; original retained.'

    def save(self, **changes):
        if self.warning:
            return False
        self.values.update(changes)
        if not self.parser.has_section('Application'):
            self.parser.add_section('Application')
        self.parser['Application'].update(self.values)
        stream = io.StringIO()
        self.parser.write(stream)
        atomic_text(self.path, stream.getvalue())
        return True


def setup_logging(root, max_bytes=1024*1024, backups=3):
    path = Path(root) / 'logs' / 'quartermaster.log'
    for p in [path, *(path.with_name(path.name + '.' + str(i)) for i in range(1, backups + 1))]:
        if unsafe(p) or (p.exists() and not p.is_file()):
            raise ValueError('Unsafe log file: ' + p.name)
    logger = logging.getLogger('quartermaster')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in tuple(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    logger.addHandler(handler)
    return logger
