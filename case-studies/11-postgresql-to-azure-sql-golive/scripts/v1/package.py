"""Package scripts and evidence, excluding local dependencies and bytecode."""
import hashlib
import json
import pathlib
import zipfile

root = pathlib.Path(__file__).resolve().parent
files = sorted(p for p in root.rglob('*') if p.is_file() and not any(x in ('.venv','__pycache__') for x in p.relative_to(root).parts) and p.name!='manifest.json' and not p.name.endswith('.zip'))
manifest = {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
(root/'evidence'/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
archive = root.parent/'pg-azsql-golive-record.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for p in files+[root/'evidence'/'manifest.json']:
        z.write(p,p.relative_to(root))
print(json.dumps({'archive':str(archive),'files':len(files)+1,'bytes':archive.stat().st_size},ensure_ascii=False))
