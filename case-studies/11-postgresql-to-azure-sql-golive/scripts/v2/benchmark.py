"""Same-tier controlled comparison: same six changes and dedup ledger per source tx.
No table from run 1 or run 2 is modified.
"""
import json, statistics, time
from common import sql,sq,dump,ROOT

def main():
    evidence=ROOT/'evidence'/'benchmark.json'
    if evidence.exists(): raise RuntimeError('Do not overwrite benchmark evidence')
    s=sql(False)
    sq(s,'CREATE TABLE dbo.v2_bench(id bigint PRIMARY KEY,balance bigint NOT NULL); CREATE TABLE dbo.v2_bench_ledger(id bigint PRIMARY KEY); INSERT dbo.v2_bench VALUES(1,100000),(2,100000);')
    s.commit()
    rtt=[]
    for _ in range(12):
        t=time.perf_counter();sq(s,'SELECT 1');rtt.append(time.perf_counter()-t)
        s.rollback()
    samples=[]
    for block,mode in enumerate(['serial','batch','batch','serial']):
        for n in range(8):
            ident=100+block*10+n
            steps=[]
            start=time.perf_counter()
            if mode=='serial':
                queries=[('dedup','SELECT id FROM dbo.v2_bench_ledger WHERE id=?',(ident,)),
                    ('update1','UPDATE dbo.v2_bench SET balance=balance-1 WHERE id=1',()),
                    ('update2','UPDATE dbo.v2_bench SET balance=balance+1 WHERE id=2',()),
                    ('insert','INSERT dbo.v2_bench VALUES(?,5)',(ident,)),
                    ('update_new','UPDATE dbo.v2_bench SET balance=7 WHERE id=?',(ident,)),
                    ('delete','DELETE dbo.v2_bench WHERE id=?',(ident,)),
                    ('journal_equivalent','INSERT dbo.v2_bench VALUES(?,1)',(ident+1000,)),
                    ('ledger','INSERT dbo.v2_bench_ledger VALUES(?)',(ident,))]
                for label,q,args in queries:
                    t=time.perf_counter();sq(s,q,args);steps.append((label,time.perf_counter()-t))
                t=time.perf_counter();s.commit();steps.append(('commit',time.perf_counter()-t))
                calls=9
            else:
                s.autocommit=True
                batch='''SET NOCOUNT ON; SET XACT_ABORT ON; BEGIN TRAN;
IF NOT EXISTS(SELECT 1 FROM dbo.v2_bench_ledger WHERE id=?) BEGIN
UPDATE dbo.v2_bench SET balance=balance-1 WHERE id=1;
UPDATE dbo.v2_bench SET balance=balance+1 WHERE id=2;
INSERT dbo.v2_bench VALUES(?,5);
UPDATE dbo.v2_bench SET balance=7 WHERE id=?;
DELETE dbo.v2_bench WHERE id=?;
INSERT dbo.v2_bench VALUES(?,1);
INSERT dbo.v2_bench_ledger VALUES(?); END; COMMIT; SELECT 1;'''
                sq(s,batch,(ident,ident,ident,ident,ident+1000,ident));calls=1
                steps=[('single_rpc',time.perf_counter()-start)]
            sample=dict(mode=mode,block=block,index=n,seconds=time.perf_counter()-start,client_calls=calls,stages=steps)
            samples.append(sample)
            print(json.dumps(sample),flush=True)
            s.autocommit=False
    resources=sq(s,'SELECT TOP(30) end_time,avg_cpu_percent,avg_data_io_percent,avg_log_write_percent,max_worker_percent,max_session_percent FROM sys.dm_db_resource_stats ORDER BY end_time DESC')
    s.rollback()
    balances=sq(s,'SELECT id,balance FROM dbo.v2_bench WHERE id IN(1,2) ORDER BY id');s.rollback()
    s.close()
    result=dict(rtt_seconds=rtt,samples=samples,resource_stats=resources,balances=balances,
        summary={m:{'median_seconds':statistics.median(x['seconds'] for x in samples if x['mode']==m),'max_seconds':max(x['seconds'] for x in samples if x['mode']==m)} for m in ('serial','batch')})
    dump('benchmark.json',result)
    print(json.dumps(result['summary']))

if __name__=='__main__':main()
