"""Hash the published case-study files, excluding local caches and dependencies."""
import hashlib,json,pathlib

case=pathlib.Path(__file__).resolve().parents[2]
excluded={'.venv','__pycache__','.mpl-cache'}
files=sorted(p for p in case.rglob('*') if p.is_file() and not (set(p.relative_to(case).parts)&excluded) and p.name!='manifest.json')
manifest={p.relative_to(case).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
(case/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
print(json.dumps({'manifest_files':len(files)}))
