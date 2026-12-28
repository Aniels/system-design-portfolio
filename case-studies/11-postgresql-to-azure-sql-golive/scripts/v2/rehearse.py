"""Concurrent exported snapshot + atomic WAL apply. Single-use synthetic lab."""
import hashlib,json,re,statistics,subprocess,sys,threading,time,traceback
from psycopg2.extras import LogicalReplicationConnection
import psycopg2
from common import ROOT,E,SCHEMA,PGDB,pg,sql,pq,sq,log,dump,check

STOP=threading.Event()
RELEASE=threading.Event()
LONG_READY=threading.Event()
LONG_DONE=threading.Event()
CDC_STOP=threading.Event()
ERRORS=[]
INFO={}
COMMITS={}
PHASE='pre_snapshot'
SLOT=PGDB+'_slot'
APP_ROLE='app_'+PGDB
if not PGDB.isidentifier() or not APP_ROLE.isidentifier():raise ValueError('Invalid database identifier')

def sha(rows):return hashlib.sha256(json.dumps(rows,separators=(',',':')).encode()).hexdigest()

def setup(p,s):
    source='''CREATE TABLE accounts(id bigint PRIMARY KEY,balance bigint NOT NULL);
CREATE TABLE journal(id bigint PRIMARY KEY,amount bigint NOT NULL);
CREATE TABLE admission(id int PRIMARY KEY,enabled boolean NOT NULL);
INSERT INTO admission VALUES(1,true);
INSERT INTO accounts SELECT i,100000 FROM generate_series(1,10000)i;
CREATE ROLE lab_v2 LOGIN;
GRANT CONNECT ON DATABASE golive_v2 TO lab_v2;
GRANT USAGE ON SCHEMA public TO lab_v2;
GRANT SELECT,INSERT,UPDATE,DELETE ON accounts,journal TO lab_v2;
GRANT SELECT ON admission TO lab_v2;
CREATE FUNCTION check_admission() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
IF current_user='lab_v2' AND NOT(SELECT enabled FROM admission WHERE id=1) THEN
RAISE EXCEPTION 'source fenced'; END IF; RETURN NULL; END $$;
CREATE TRIGGER gate_accounts BEFORE INSERT OR UPDATE OR DELETE ON accounts FOR EACH STATEMENT EXECUTE FUNCTION check_admission();
CREATE TRIGGER gate_journal BEFORE INSERT OR UPDATE OR DELETE ON journal FOR EACH STATEMENT EXECUTE FUNCTION check_admission();'''
    source=source.replace('golive_v2',PGDB).replace('lab_v2',APP_ROLE)
    target=f'''CREATE SCHEMA {SCHEMA};'''
    sq(s,target)
    target=f'''CREATE TABLE {SCHEMA}.accounts(id bigint PRIMARY KEY,balance bigint NOT NULL);
CREATE TABLE {SCHEMA}.journal(id bigint PRIMARY KEY,amount bigint NOT NULL);
CREATE TABLE {SCHEMA}.cdc_ledger(commit_lsn varchar(32) PRIMARY KEY,source_xid bigint NOT NULL,change_count int NOT NULL,applied_at datetime2 NOT NULL DEFAULT SYSUTCDATETIME());'''
    sq(s,target);pq(p,source)
    (ROOT/'source.sql').write_text(source,encoding='utf-8')
    (ROOT/'target.sql').write_text(f'CREATE SCHEMA {SCHEMA};\n'+target,encoding='utf-8')

def writer():
    c=pg(APP_ROLE,'v2-short-writer');c.autocommit=False;i=0
    try:
        while not STOP.is_set():
            k=10+i%70
            pq(c,'UPDATE accounts SET balance=balance-1 WHERE id=%s',(k,))
            pq(c,'UPDATE accounts SET balance=balance+1 WHERE id=%s',(k+1,))
            pq(c,'INSERT INTO journal VALUES(%s,1)',(1000+i,))
            pq(c,'INSERT INTO accounts VALUES(%s,5)',(100000+i,))
            pq(c,'UPDATE accounts SET balance=7 WHERE id=%s',(100000+i,))
            if i%2==0:pq(c,'DELETE FROM accounts WHERE id=%s',(100000+i,))
            c.commit()
            row=log('source_commit',index=i,journal_id=1000+i,phase=PHASE)
            COMMITS[1000+i]=row
            i+=1
            STOP.wait(.5)
        pq(c,'INSERT INTO journal VALUES(888888,999)');c.rollback()
        log('source_rollback',journal_id=888888)
        INFO['short_count']=i
    except Exception:
        c.rollback();ERRORS.append(traceback.format_exc());STOP.set()
    finally:c.close()

def long_tx():
    c=pg(APP_ROLE,'v2-long-transfer');c.autocommit=False
    try:
        pq(c,'UPDATE accounts SET balance=balance-700 WHERE id=1')
        pq(c,'UPDATE accounts SET balance=balance+700 WHERE id=2')
        pq(c,'INSERT INTO journal VALUES(900001,700)')
        INFO['long_start']=time.monotonic()
        INFO['long_xid']=pq(c,'SELECT txid_current()')[0][0]
        log('long_open',xid=INFO['long_xid'],phase=PHASE)
        LONG_READY.set()
        if not RELEASE.wait(240):raise TimeoutError('Long transaction timeout')
        c.commit();INFO['long_duration']=time.monotonic()-INFO['long_start']
        log('long_commit',xid=INFO['long_xid'],duration_s=INFO['long_duration'])
    except Exception:
        c.rollback();ERRORS.append(traceback.format_exc());LONG_READY.set()
    finally:c.close();LONG_DONE.set()

def decode(rows):
    txs=[];changes=[];xid=None
    for lsn,txid,data in rows:
        if data.startswith('BEGIN '):xid=int(txid);changes=[]
        elif data.startswith('table '):
            m=re.fullmatch(r'table public\.(accounts|journal): (INSERT|UPDATE|DELETE): (.*)',data)
            if not m:
                if data.startswith('table public.admission:'):continue
                raise ValueError('Unsupported WAL: '+data)
            table,op,body=m.groups()
            values={k:int(v) for k,v in re.findall(r'(id|balance|amount)\[bigint\]:(-?\d+)',body)}
            expected={'id'} if op=='DELETE' else {'id','balance' if table=='accounts' else 'amount'}
            if set(values)!=expected:raise ValueError('Unsupported tuple: '+body)
            changes.append((table,op,values))
        elif data.startswith('COMMIT '):
            txs.append(dict(lsn=lsn,xid=xid,changes=changes));changes=[]
        else:raise ValueError('Unsupported record: '+data)
    return txs

def make_batch(txs):
    parts=['SET NOCOUNT ON; SET XACT_ABORT ON; DECLARE @out TABLE(lsn varchar(32),applied bit); BEGIN TRY']
    params=[]
    for tx in txs:
        parts.append(f'BEGIN TRAN; IF NOT EXISTS(SELECT 1 FROM {SCHEMA}.cdc_ledger WITH(UPDLOCK,HOLDLOCK) WHERE commit_lsn=?) BEGIN')
        params.append(tx['lsn'])
        for table,op,v in tx['changes']:
            col='balance' if table=='accounts' else 'amount'
            if op=='INSERT':parts.append(f'INSERT {SCHEMA}.{table}(id,{col}) VALUES(?,?);');params.extend((v['id'],v[col]))
            elif op=='UPDATE':parts.append(f'UPDATE {SCHEMA}.{table} SET {col}=? WHERE id=?;');params.extend((v[col],v['id']))
            else:parts.append(f'DELETE {SCHEMA}.{table} WHERE id=?;');params.append(v['id'])
        parts.append(f'INSERT {SCHEMA}.cdc_ledger(commit_lsn,source_xid,change_count) VALUES(?,?,?); INSERT @out VALUES(?,1); END ELSE INSERT @out VALUES(?,0); COMMIT;')
        params.extend((tx['lsn'],tx['xid'],len(tx['changes']),tx['lsn'],tx['lsn']))
    parts.append('END TRY BEGIN CATCH IF @@TRANCOUNT>0 ROLLBACK; THROW; END CATCH; SELECT lsn,applied FROM @out;')
    if len(params)>2000:raise ValueError('Batch exceeds safe parameter bound')
    return '\n'.join(parts),params

class CDC(threading.Thread):
    def __init__(self,p,s):
        super().__init__();self.p=p;self.s=s;self.duplicates=0;self.fault=True;self.durations=[]
    def run(self):
        try:
            while not CDC_STOP.is_set():
                begin=time.monotonic()
                rows=pq(self.p,"SELECT lsn::text,xid::text,data FROM pg_logical_slot_peek_changes(%s,NULL,1000)",(SLOT,))
                decoded=time.monotonic()
                txs=decode(rows)
                for offset in range(0,len(txs),20):
                    batch=txs[offset:offset+20]
                    text,params=make_batch(batch)
                    t=time.monotonic();out=sq(self.s,text,params);end=time.monotonic()
                    flags=dict(out)
                    for tx in batch:
                        ids=[v['id'] for table,op,v in tx['changes'] if table=='journal' and op=='INSERT']
                        applied=bool(flags[tx['lsn']])
                        self.duplicates+=not applied
                        log('cdc_commit',lsn=tx['lsn'],xid=tx['xid'],changes=len(tx['changes']),journal_ids=ids,applied=applied,batch_size=len(batch),rpc_seconds=round(end-t,6))
                    self.durations.append(dict(peek_seconds=decoded-begin,rpc_seconds=end-t,transactions=len(batch)))
                    if self.fault and any(tx['changes'] for tx in batch):
                        self.fault=False
                        log('fault_after_target_commit_before_ack',lsns=[x['lsn'] for x in batch])
                        self.p.close();self.s.close()
                        self.p=pg(app='v2-cdc-restarted');self.s=sql()
                        log('fault_reconnected')
                        break
                    t=time.monotonic()
                    count=pq(self.p,"SELECT count(*) FROM pg_logical_slot_get_changes(%s,%s::pg_lsn,NULL)",(SLOT,batch[-1]['lsn']))[0][0]
                    log('cdc_ack',lsn=batch[-1]['lsn'],records=count,seconds=round(time.monotonic()-t,6))
                if not txs:CDC_STOP.wait(.1)
        except Exception:ERRORS.append(traceback.format_exc());log('cdc_failed',error=ERRORS[-1])
        finally:self.p.close();self.s.close()

def compare(p,s,label):
    result={}
    for table,col in [('accounts','balance'),('journal','amount')]:
        a=pq(p,f'SELECT id,{col} FROM {table} ORDER BY id')
        b=sq(s,f'SELECT id,{col} FROM {SCHEMA}.{table} ORDER BY id')
        result[table]=dict(source_count=len(a),target_count=len(b),source_sum=sum(x[1] for x in a),target_sum=sum(x[1] for x in b),source_sha256=sha(a),target_sha256=sha(b))
        check(a==b,label+'_'+table,**result[table])
        dump(label+'-'+table+'-source.json',a);dump(label+'-'+table+'-target.json',b)
    dump(label+'-comparison.json',result);return result

def wait_for(s,ident,timeout=120):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if ERRORS:raise RuntimeError(ERRORS)
        if sq(s,f'SELECT COUNT(*) FROM {SCHEMA}.journal WHERE id=?',(ident,))[0][0]:return
        time.sleep(.1)
    raise TimeoutError('Target did not receive marker '+str(ident))

def main():
    global PHASE
    if (E/'run-started.json').exists():raise RuntimeError('Single-use evidence exists; do not overwrite')
    dump('run-started.json',{'start':time.time(),'phase':'preflight'})
    admin=pg(database='postgres');pq(admin,'CREATE DATABASE '+PGDB);admin.close()
    p=pg();s=sql();setup(p,s)
    log('environment',postgres=pq(p,'SELECT version()'),azure_sql=sq(s,'SELECT @@VERSION'),source_rows=10000,source_rate_target=2)
    # Prewarm credentials and connections outside measured replication phase.
    cdc=CDC(pg(app='v2-cdc'),sql())
    wt=threading.Thread(target=writer);wt.start()
    startup_deadline=time.monotonic()+20
    while len(COMMITS)<5:
        if ERRORS or not wt.is_alive() or time.monotonic()>startup_deadline:raise RuntimeError('Writer failed to start: '+str(ERRORS))
        time.sleep(.05)
    exporter=pg(app='v2-snapshot-exporter',connection_factory=LogicalReplicationConnection)
    cur=exporter.cursor()
    cur.execute("CREATE_REPLICATION_SLOT "+SLOT+" LOGICAL test_decoding (SNAPSHOT 'export')")
    slot=cur.fetchone();log('snapshot_exported',slot_name=slot[0],consistent_point=slot[1],snapshot_name=slot[2],source_commits=len(COMMITS))
    snapshot=pg(app='v2-snapshot-reader');snapshot.autocommit=False
    pq(snapshot,'BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
    pq(snapshot,'SET TRANSACTION SNAPSHOT %s',(slot[2],))
    boundary=pq(snapshot,'SELECT txid_current_snapshot()::text')[0][0]
    exporter.close()
    PHASE='initial_copy';initial_start=time.monotonic();log('initial_copy_started',snapshot=boundary,consistent_point=slot[1])
    lt=threading.Thread(target=long_tx);lt.start()
    check(LONG_READY.wait(15) and not ERRORS,'long_started_during_snapshot')
    baseline={}
    bulk=sql(False)
    for table,col in [('accounts','balance'),('journal','amount')]:
        baseline[table]=[]
        reader=snapshot.cursor(name='copy_'+table);reader.itersize=500
        reader.execute(f'SELECT id,{col} FROM {table} ORDER BY id')
        while True:
            rows=reader.fetchmany(500)
            if not rows:break
            baseline[table].extend(rows)
            target=bulk.cursor();target.fast_executemany=True
            t=time.monotonic();target.executemany(f'INSERT {SCHEMA}.{table}(id,{col}) VALUES(?,?)',rows);bulk.commit();target.close()
            log('snapshot_chunk_copied',table=table,rows=len(rows),elapsed=time.monotonic()-t,source_commits=len(COMMITS))
        reader.close()
    bulk.close();snapshot.rollback();snapshot.close()
    for table,col in [('accounts','balance'),('journal','amount')]:
        rows=sq(s,f'SELECT id,{col} FROM {SCHEMA}.{table} ORDER BY id')
        check(rows==baseline[table],'target_equals_exported_snapshot_'+table,snapshot_rows=len(rows),sha256=sha(rows))
    initial_end=time.monotonic()
    snapshot_writes=[v for v in COMMITS.values() if initial_start<=v['mono']<=initial_end]
    check(len(snapshot_writes)>0,'committed_writes_during_initial_copy',count=len(snapshot_writes))
    log('initial_copy_finished',seconds=initial_end-initial_start,source_commits_during_copy=len(snapshot_writes),snapshot_rows={k:len(v) for k,v in baseline.items()})
    dump('snapshot-boundary.json',dict(slot=slot,txid_snapshot=boundary,rows={k:len(v) for k,v in baseline.items()},hashes={k:sha(v) for k,v in baseline.items()},writes_during_copy=len(snapshot_writes)))
    PHASE='catchup';cdc.start()
    pq(p,'INSERT INTO journal VALUES(800000,0)');wait_for(s,800000)
    PHASE='steady';steady_start=time.monotonic();log('steady_started')
    checked=False;fenced=False
    while not LONG_DONE.is_set():
        if ERRORS:raise RuntimeError(ERRORS)
        age=time.monotonic()-INFO['long_start']
        if age>=35 and not checked:
            active=pq(p,"SELECT application_name,state,extract(epoch FROM clock_timestamp()-xact_start)::float8 FROM pg_stat_activity WHERE application_name='v2-long-transfer' AND xact_start IS NOT NULL")
            rows=sq(s,f'SELECT id,balance FROM {SCHEMA}.accounts WHERE id IN(1,2) ORDER BY id')
            count=sq(s,f'SELECT COUNT(*) FROM {SCHEMA}.journal WHERE id=900001')[0][0]
            check(len(active)==1,'no_go_for_long_transaction',active=active,decision='NO_GO')
            check(rows==[(1,100000),(2,100000)] and count==0,'no_partial_long_transaction',balances=rows)
            short=sq(s,f'SELECT COUNT(*) FROM {SCHEMA}.journal WHERE id BETWEEN 1000 AND 799999')[0][0]
            check(short>len(baseline['journal']),'short_commits_applied_while_long_open',target_journal_count=short)
            log('slot_during_long',slot=pq(p,"SELECT restart_lsn::text,confirmed_flush_lsn::text,pg_wal_lsn_diff(pg_current_wal_lsn(),restart_lsn)::bigint FROM pg_replication_slots WHERE slot_name=%s",(SLOT,)))
            checked=True
        if age>=100 and not fenced:
            PHASE='drain';STOP.set();wt.join(timeout=15)
            check(not wt.is_alive(),'short_writer_stopped')
            INFO['maintenance_start']=time.monotonic();pq(p,'UPDATE admission SET enabled=false WHERE id=1');log('maintenance_started')
            probe=pg(APP_ROLE,'v2-admission-probe')
            try:
                pq(probe,'INSERT INTO journal VALUES(777777,1)');raise AssertionError('Admission bypassed')
            except psycopg2.Error as exc:check(exc.pgcode=='P0001','admission_rejects_new_writes',sqlstate=exc.pgcode)
            finally:probe.close()
            fenced=True
        if age>=120 and fenced:RELEASE.set()
        time.sleep(.1)
    lt.join();wt.join()
    check(not ERRORS,'source_threads_success',errors=ERRORS)
    pq(p,'REVOKE INSERT,UPDATE,DELETE ON accounts,journal FROM '+APP_ROLE)
    p.autocommit=False;pq(p,"SET LOCAL lock_timeout='10s'");pq(p,'LOCK TABLE accounts,journal IN ACCESS EXCLUSIVE MODE')
    active=pq(p,"SELECT application_name FROM pg_stat_activity WHERE datname=%s AND usename=%s AND xact_start IS NOT NULL",(PGDB,APP_ROLE))
    check(not active,'all_source_app_transactions_drained',active=active)
    pq(p,'INSERT INTO journal VALUES(999999,0)');p.commit();p.autocommit=True
    log('final_barrier_committed');wait_for(s,999999)
    CDC_STOP.set();cdc.join(timeout=30);check(not cdc.is_alive() and not ERRORS,'cdc_stopped_cleanly')
    check(cdc.duplicates>0,'uncertain_ack_replay_deduplicated',duplicates=cdc.duplicates)
    final=compare(p,s,'cutover')
    check(sq(s,f'SELECT id,balance FROM {SCHEMA}.accounts WHERE id IN(1,2) ORDER BY id')==[(1,99300),(2,100700)],'long_transaction_fully_applied')
    check(sq(s,f'SELECT COUNT(*) FROM {SCHEMA}.journal WHERE id IN(777777,888888)')[0][0]==0,'rollback_and_rejection_absent')
    probe=pg(APP_ROLE,'v2-fence-probe')
    try:
        pq(probe,'INSERT INTO journal VALUES(777778,1)');raise AssertionError('Final fence bypassed')
    except psycopg2.Error as exc:check(exc.pgcode=='42501','source_permissions_fenced',sqlstate=exc.pgcode)
    finally:probe.close()
    (ROOT/'app-route.json').write_text(json.dumps({'engine':'azure-sql','schema':SCHEMA}),encoding='utf-8');log('route_switched',decision='GO')
    probe=subprocess.run([sys.executable,str(ROOT/'app.py')],text=True,capture_output=True,timeout=60)
    log('app_result',returncode=probe.returncode,stdout=probe.stdout,stderr=probe.stderr)
    check(probe.returncode==0,'independent_app_process_succeeded')
    check(sq(s,f'SELECT id,balance FROM {SCHEMA}.accounts WHERE id IN(3,4) ORDER BY id')==[(3,99995),(4,100005)],'target_business_write_verified')
    check(pq(p,'SELECT COUNT(*) FROM journal WHERE id=1000000')[0][0]==0,'new_write_only_on_target')
    dump('target-ledger.json',sq(s,f'SELECT commit_lsn,source_xid,change_count,applied_at FROM {SCHEMA}.cdc_ledger ORDER BY applied_at'))
    dump('resource-stats.json',sq(s,'SELECT TOP(40) end_time,avg_cpu_percent,avg_data_io_percent,avg_log_write_percent,max_worker_percent,max_session_percent FROM sys.dm_db_resource_stats ORDER BY end_time DESC'))
    dump('cdc-timing.json',cdc.durations)
    for table,col in [('accounts','balance'),('journal','amount')]:
        dump('post-cutover-'+table+'-target.json',sq(s,f'SELECT id,{col} FROM {SCHEMA}.{table} ORDER BY id'))
    result=dict(status='PASS',short_transactions=INFO['short_count'],initial_copy_seconds=initial_end-initial_start,writes_during_initial_copy=len(snapshot_writes),long_seconds=INFO['long_duration'],maintenance_to_target_verification_seconds=time.monotonic()-INFO['maintenance_start'],duplicates_skipped=cdc.duplicates,cutover_comparison=final,sku_changed=False,steady_start_mono=steady_start)
    dump('result.json',result);log('rehearsal_passed',**result)
    p.close();s.close()

if __name__=='__main__':
    try:main()
    except Exception:
        log('rehearsal_failed',error=traceback.format_exc());STOP.set();RELEASE.set();CDC_STOP.set();sys.exit(1)
