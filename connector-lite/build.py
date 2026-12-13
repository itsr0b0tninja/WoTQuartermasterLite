# Python 2.7 game runtime; deterministic ZIP and compiled member name.
from __future__ import print_function
import os,py_compile,zipfile,hashlib
ROOT=os.path.dirname(os.path.abspath(__file__))
src=os.path.join(ROOT,'mod_wot_quartermaster_lite_connector.py')
out=os.path.join(ROOT,'wot_quartermaster_lite_connector-0.1.0.wotmod')
temp=src+'c'
py_compile.compile(src,cfile=temp,dfile='mod_wot_quartermaster_lite_connector.py',doraise=True)
try:
    raw=open(temp,'rb').read()
    assert raw[:4]==b'\x03\xf3\r\n'
    info=zipfile.ZipInfo('res/scripts/client/gui/mods/mod_wot_quartermaster_lite_connector.pyc',(2026,1,1,0,0,0))
    info.compress_type=zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(out,'w') as z:z.writestr(info,raw[:4]+b'\x00'*4+raw[8:])
finally:os.remove(temp)
print(hashlib.sha256(open(out,'rb').read()).hexdigest(),out)
