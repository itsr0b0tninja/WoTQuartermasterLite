"""Build deterministic official dummy ZIP and manifest after EXE compilation."""
from pathlib import Path
import argparse
import hashlib
import json
import zipfile
import stat

ROOT=Path(__file__).resolve().parents[1]
RELEASE='https://github.com/itsr0b0tninja/WoTQuartermasterLite/releases/download/v0.1.4/'
def build(dist):
    dist=Path(dist); dist.mkdir(parents=True,exist_ok=True)
    source=ROOT/'module-src'/'dummy'
    package=dist/'dummy-0.1.0.qmodule'
    with zipfile.ZipFile(package,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for path in sorted(source.rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts:
                continue
            info=zipfile.ZipInfo(path.relative_to(source).as_posix(),(2026,1,1,0,0,0))
            info.create_system=3; info.external_attr=(stat.S_IFREG|0o644)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,path.read_bytes(),compresslevel=9)
    return package

def asset(path):
    data=path.read_bytes()
    return {'url':RELEASE+path.name,'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}

def manifest(dist):
    dist=Path(dist); package=build(dist)
    meta=json.loads((ROOT/'module-src'/'dummy'/'module.json').read_text())
    meta.pop('entry_point')
    meta.update(asset(package),description='Temporary official test module for installation, loading and update testing.',required=True)
    app=asset(dist/'WoTQuartermasterLite.exe')|{'version':'0.1.4','description':'Official software updater, module updates and recovery.'}
    result={'schema':1,'app':app,'modules':[meta]}
    (dist/'components.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n',encoding='utf-8')
    (dist/'WoTQuartermasterLite.exe.sha256').write_text(app['sha256']+'  WoTQuartermasterLite.exe\n',encoding='ascii')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--dist',type=Path,default=ROOT/'dist')
    args=p.parse_args(); manifest(args.dist)
