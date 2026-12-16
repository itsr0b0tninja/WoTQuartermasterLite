"""Official independent Connector component metadata."""
from pathlib import Path
import hashlib,json,sys
ROOT=Path(__file__).resolve().parents[1]
def descriptor(folder,tag=None):
    folder=Path(folder)
    m=json.loads((ROOT/'connector-lite/component.json').read_text())
    tag=tag or ('v0.2.1' if m['version']=='0.1.0' else 'connector-lite-v'+m['version'])
    p=folder/('wot_quartermaster_lite_connector-'+m['version']+'.wotmod');raw=p.read_bytes()
    m.update(size=len(raw),sha256=hashlib.sha256(raw).hexdigest(),url='https://github.com/itsr0b0tninja/WoTQuartermasterLite/releases/download/'+tag+'/'+p.name)
    return m
if __name__=='__main__':
    d=Path(sys.argv[1]);(d/'connector-fixture.json').write_text(json.dumps(descriptor(d),indent=2)+'\n',encoding='utf-8')
