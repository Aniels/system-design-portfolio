"""Verify chart intervals against immutable source events, without plotting or Azure."""
import csv,hashlib,json,pathlib,re
from datetime import datetime

CASE=pathlib.Path(__file__).resolve().parents[2]
OUT=CASE/'timeline'
data=json.loads((OUT/'timeline-data.json').read_text(encoding='utf-8'))
checks=0

def check(value,message):
    global checks
    assert value,message
    checks+=1

for run in data['runs']:
    source=CASE/run['source']
    check(hashlib.sha256(source.read_bytes()).hexdigest()==run['source_sha256'],'Source hash changed')
    rows=[json.loads(x) for x in source.read_text(encoding='utf-8').splitlines()]
    origin=run['origin_elapsed_s']
    check(all(a['elapsed_s']<=b['elapsed_s'] for a,b in zip(rows,rows[1:])),'Events out of order')
    for interval in run['intervals']:
        start,end=rows[interval['start_line']-1],rows[interval['end_line']-1]
        check(start['event']==interval['start_event'] and end['event']==interval['end_event'],'Wrong source events')
        check(start['utc']==interval['start_utc'] and end['utc']==interval['end_utc'],'Wrong source UTC')
        check(abs(start['elapsed_s']-origin-interval['start_s'])<1e-6,'Wrong start')
        check(abs(end['elapsed_s']-origin-interval['end_s'])<1e-6,'Wrong end')
        check(abs(interval['end_s']-interval['start_s']-interval['duration_s'])<1e-6,'Wrong duration')
    d=run['details']
    check(d['long_commit']<=d['barrier']<=d['barrier_applied']<=d['barrier_confirmed']<=d['fence']<=d['go']<=d['app_verified']<=d['pass_s'],'Unsafe / incorrect cutover order')
    check(d['long_commit']<=d['long_applied']<=d['barrier_applied'],'Target committed out of source order')
    commits=[x for x in rows if x['event']==('short_transaction_committed' if run['version']=='v1' else 'source_commit')]
    overlap=[x for x in commits if d['copy_start']<=x['elapsed_s']-origin<=d['copy_end']]
    check(len(overlap)==d['source_commits_during_copy'],'Wrong copy/write overlap count')
    check(len(overlap)==(0 if run['version']=='v1' else 22),'Unexpected copy/write evidence')
    check(d['long_copy_overlap_s']==0 if run['version']=='v1' else d['long_copy_overlap_s']>0,'Wrong parallel long/copy evidence')
    check(any(x['event']=='rehearsal_passed' and x['status']=='PASS' for x in rows),'Run missing PASS')

with (OUT/'events.csv').open(encoding='utf-8-sig') as f:
    exported=list(csv.DictReader(f))
check(len(exported)==sum(len((CASE/r['source']).read_text(encoding='utf-8').splitlines()) for r in data['runs']),'Missing event CSV rows')
for name in ['migration-overview','cutover-detail']:
    check((OUT/(name+'.png')).read_bytes().startswith(b'\x89PNG\r\n\x1a\n'),'Invalid PNG')
    check('<svg' in (OUT/(name+'.svg')).read_text(encoding='utf-8'),'Invalid SVG')
for doc in [CASE/'TIMELINE-REPORT.md']:
    for link in re.findall(r'\]\(([^)]+)\)',doc.read_text(encoding='utf-8')):
        if '://' not in link and not link.startswith('#'):check((doc.parent/link.split('#')[0]).exists(),'Missing link '+link)
result={'status':'PASS','checks':checks,'runs':len(data['runs']),'event_rows':len(exported),'intervals':sum(len(r['intervals']) for r in data['runs'])}
(OUT/'verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
