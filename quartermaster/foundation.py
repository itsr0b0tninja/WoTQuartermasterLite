"""Portable installation foundation, adapted from Full A-v0.4.1."""
from pathlib import Path
import configparser
import io
import os
import sys
import tempfile

VERSION = "0.1.0"
FOLDERS = ("modules", "components", "database", "accounts", "assets", "cache", "updates", "backups", "logs")
MARKER = ".quartermaster-lite"
IDENTITY = "quartermaster-lite-installation-v1\n"

def default_root():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1] / "portable-lite"

def atomic_text(path, value):
    fd, name = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def unsafe(p):
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())

def prepare(root):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    marker = root / MARKER
    if (root / ".quartermaster-alpha").exists() or unsafe(root / ".quartermaster-alpha"):
        raise ValueError("Choose a separate folder. This is a Full installation.")
    for name in (MARKER, "settings.ini", ".instance.lock", *FOLDERS):
        p = root / name
        if unsafe(p):
            raise ValueError("Unsafe installation path: " + name)
        if name in FOLDERS and p.exists() and not p.is_dir():
            raise ValueError("Expected folder: " + name)
        if name not in FOLDERS and p.exists() and not p.is_file():
            raise ValueError("Expected file: " + name)
    if marker.exists():
        if marker.read_text(encoding="utf-8") != IDENTITY:
            raise ValueError("Unknown Lite installation marker.")
    else:
        if any((root / n).exists() for n in ("settings.ini", "data", *FOLDERS)):
            raise ValueError("Choose a separate empty folder for Lite.")
        atomic_text(marker, IDENTITY)
    for name in FOLDERS:
        (root / name).mkdir(exist_ok=True)
    if not (root / "settings.ini").exists():
        Settings(root).save()
    return root

class Settings:
    def __init__(self, root):
        self.path = Path(root) / "settings.ini"
        self.values = {"geometry": "", "maximized": "no"}
        self.warning = ""
        if self.path.exists():
            try:
                p = configparser.ConfigParser(interpolation=None)
                p.read_string(self.path.read_text(encoding="utf-8"))
                for key in self.values:
                    self.values[key] = p.get("Window", key, fallback=self.values[key])
                if self.values["maximized"] not in ("yes", "no"):
                    raise ValueError("Invalid window state")
            except (OSError, UnicodeError, ValueError, configparser.Error):
                self.values = {"geometry": "", "maximized": "no"}
                self.warning = "Settings could not be read; defaults used. Original retained."
    def save(self, **changes):
        if self.warning:
            return False
        values = self.values | changes
        p = configparser.ConfigParser(interpolation=None)
        p["Window"] = values
        stream = io.StringIO()
        p.write(stream)
        atomic_text(self.path, stream.getvalue())
        self.values = values
        return True
