# Match Full and Master Collector: CPython 2.7 bytecode in a STORED wotmod.
from __future__ import print_function
import os,sys,imp,py_compile,zipfile,hashlib,tempfile,shutil,json
assert sys.version_info[:2]==(2,7) and imp.get_magic()==b'\x03\xf3\r\n'
root=os.path.dirname(os.path.abspath(__file__))
version=json.load(open(os.path.join(root,'component.json')))['version']
src=os.path.join(root,'mod_wot_quartermaster_lite_connector.py')
out=os.path.join(root,'wot_quartermaster_lite_connector-'+version+'.wotmod')
member='res/scripts/client/gui/mods/mod_wot_quartermaster_lite_connector.pyc'
work=tempfile.mkdtemp()
try:
    source=os.path.join(work,os.path.basename(src))
    shutil.copyfile(src,source)
    os.utime(source,(1767225600,1767225600))
    compiled=source+'c'
    py_compile.compile(source,cfile=compiled,dfile=os.path.basename(src),doraise=True)
    os.utime(compiled,(1767225600,1767225600))
    os.chmod(compiled,0o644)
    with zipfile.ZipFile(out,'w',zipfile.ZIP_STORED) as z:z.write(compiled,member)
    with zipfile.ZipFile(out) as z:
        assert z.testzip() is None and z.namelist()==[member]
        info=z.getinfo(member)
        assert info.compress_type==zipfile.ZIP_STORED and info.compress_size==info.file_size
        assert z.read(member)[:4]==imp.get_magic()
        assert version.encode('ascii') in z.read(member)
finally:shutil.rmtree(work)
print(hashlib.sha256(open(out,'rb').read()).hexdigest(),out)
