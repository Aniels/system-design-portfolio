"""Embed the measured model and exact redacted raw records in one offline HTML."""
import hashlib,json,pathlib

CASE=pathlib.Path(__file__).resolve().parents[2]
model=json.loads((CASE/'timeline'/'timeline-data.json').read_text(encoding='utf-8'))
records={}
for run in model['runs']:
    source=CASE/run['source']
    if hashlib.sha256(source.read_bytes()).hexdigest()!=run['source_sha256']:raise RuntimeError('Source/model hash mismatch')
    records[run['version']]=[json.loads(line) for line in source.read_text(encoding='utf-8').splitlines()]
data={'model':model,'records':records}
payload=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
# Escape raw data so neither a record nor a traceback can terminate the script tag.
if json.loads(payload)!=data:raise RuntimeError('Embedding changed source records')
template=(CASE/'scripts'/'timeline'/'interactive.template.html').read_text(encoding='utf-8')
if template.count('__MIGRATION_DATA__')!=1:raise RuntimeError('Template data placeholder mismatch')
output=CASE/'interactive-timeline.html'
output.write_text(template.replace('__MIGRATION_DATA__',payload),encoding='utf-8')
print(json.dumps({'file':str(output),'bytes':output.stat().st_size,'raw_events':sum(map(len,records.values()))},ensure_ascii=True))
