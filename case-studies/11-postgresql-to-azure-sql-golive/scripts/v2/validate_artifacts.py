"""Offline verification of measured evidence, release manifest and primary docs links."""
import hashlib,json,pathlib,re,sys
root=pathlib.Path(__file__).resolve().parent
repo=root.parent/'github-architecture'
case=pathlib.Path(sys.argv[1]).resolve() if len(sys.argv)>1 else repo/'case-studies'/'11-postgresql-to-azure-sql-golive'
if not case.exists():case=root.parent.parent
e=case/'evidence'/'v2'
result=json.loads((e/'result.json').read_text())
lat=json.loads((e/'latency.json').read_text())
assert result['status']=='PASS' and lat['assertions_passed']==lat['assertions']==21
boundary=json.loads((e/'snapshot-boundary.json').read_text())
assert result['short_transactions']-boundary['rows']['journal']==lat['latency']['all_post_snapshot']['samples']
assert result['writes_during_initial_copy']>0 and result['long_seconds']>=120
for table in ('accounts','journal'):
    a=json.loads((e/f'cutover-{table}-source.json').read_text())
    b=json.loads((e/f'cutover-{table}-target.json').read_text())
    assert a==b
    digest=hashlib.sha256(json.dumps(a,separators=(',',':')).encode()).hexdigest()
    assert digest==result['cutover_comparison'][table]['source_sha256']
assert all(x['seconds']>=0 for x in lat['samples'])
assert len({x['journal_id'] for x in lat['samples']})==len(lat['samples'])
ledger=json.loads((e/'target-ledger.json').read_text())
assert len({row[0] for row in ledger})==len(ledger)
post=json.loads((e/'post-cutover-journal-target.json').read_text())
before=json.loads((e/'cutover-journal-source.json').read_text())
assert [1000000,5] in post and not any(row[0]==1000000 for row in before)
close=json.loads((e/'closeout.json').read_text())
assert close['firewall_removed'] and close['source_stopped']
assert json.loads((e/'final-firewall-rules.json').read_text())==[]
assert json.loads((e/'final-database.json').read_text())['currentServiceObjectiveName']=='Basic'
assert json.loads((e/'entra-only.json').read_text())['azureAdOnlyAuthentication']
manifest=json.loads((case/'manifest.json').read_text())
for path,digest in manifest.items():assert hashlib.sha256((case/path).read_bytes()).hexdigest()==digest,path
for doc in (case/'README.md',case/'RUNBOOK.md'):
    for link in re.findall(r'\]\(([^)]+)\)',doc.read_text(encoding='utf-8')):
        if '://' not in link and not link.startswith('#'):assert (doc.parent/link.split('#')[0]).exists(),link
print(json.dumps({'evidence_integrity':'PASS','assertions':21,'latency_samples':len(lat['samples']),'source_transactions':result['short_transactions'],'ledger_unique_lsns':len(ledger),'manifest_files':len(manifest),'primary_document_links':'PASS','closeout':'PASS'}))
