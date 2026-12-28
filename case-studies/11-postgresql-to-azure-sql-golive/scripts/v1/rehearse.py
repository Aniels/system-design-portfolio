"""Single-run isolated lab. Not a general-purpose migration tool.
No credentials or tokens are written to the evidence log.
"""
import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone

import psycopg2
import pyodbc
from azure.identity import AzureCliCredential

ROOT = pathlib.Path(__file__).resolve().parent
CFG = json.loads((ROOT / 'config.json').read_text(encoding='utf-8-sig'))
E = ROOT / 'evidence'
E.mkdir(exist_ok=True)
LOCK = threading.Lock()
START = time.monotonic()


def log(event, **details):
    item = dict(utc=datetime.now(timezone.utc).isoformat(), elapsed_s=round(time.monotonic()-START,3), event=event, **details)
    line = json.dumps(item, ensure_ascii=False, default=str)
    with LOCK:
        with (E / 'timeline.jsonl').open('a',encoding='utf-8') as f:
            f.write(line+'\n')
        print(line,flush=True)


def pg(user='postgres', app='lab-admin'):
    c = psycopg2.connect(host='127.0.0.1',port=CFG['pg_port'],dbname='golive',user=user,application_name=app,connect_timeout=10)
    c.autocommit = True
    return c


def sql():
    raw = AzureCliCredential(tenant_id='<REDACTED_GUID>').get_token('https://database.windows.net/.default').token.encode('utf-16-le')
    return pyodbc.connect('DRIVER={ODBC Driver 17 for SQL Server};SERVER=tcp:'+CFG['server']+'.database.windows.net,1433;DATABASE='+CFG['database']+';Encrypt=yes;TrustServerCertificate=no;',attrs_before={1256:struct.pack('<I',len(raw))+raw},timeout=30,autocommit=False)


def pq(c, statement, params=None):
    with c.cursor() as cur:
        cur.execute(statement,params)
        return cur.fetchall() if cur.description else []


def sq(c, statement, params=()):
    cur = c.cursor()
    try:
        cur.execute(statement,params)
        return [tuple(r) for r in cur.fetchall()] if cur.description else []
    finally:
        cur.close()


def check(condition, name, **evidence):
    log('assertion',name=name,passed=bool(condition),**evidence)
    if not condition:
        raise AssertionError(name)


def canonical(rows):
    return hashlib.sha256(json.dumps(rows,separators=(',',':')).encode()).hexdigest()


class CDC:
    def __init__(self):
        self.p = pg(app='lab-cdc')
        self.s = sql()
        self.applied = 0
        self.replayed = 0
        self.crash_once = True

    def close(self):
        self.p.close()
        self.s.close()

    def poll(self):
        rows = pq(self.p,"SELECT lsn::text,xid::text,data FROM pg_logical_slot_peek_changes('golive_slot',NULL,NULL)")
        changes = []
        xid = None
        for lsn, txid, data in rows:
            if data.startswith('BEGIN '):
                xid = int(txid)
                changes = []
            elif data.startswith('table '):
                # This lab intentionally only supports exactly two bigint columns.
                match = re.fullmatch(r'table public\.(accounts|journal): (INSERT|UPDATE|DELETE): (.*)',data)
                if not match:
                    if data.startswith('table public.admission:'):
                        continue
                    raise ValueError('Unsupported WAL record: '+data)
                table,op,body = match.groups()
                vals = dict((k,int(v)) for k,v in re.findall(r'(id|balance|amount)\[bigint\]:(-?\d+)',body))
                expected = {'id'} if op=='DELETE' else {'id', 'balance' if table=='accounts' else 'amount'}
                if set(vals)!=expected:
                    raise ValueError('Unsupported tuple: '+data)
                changes.append((table,op,vals))
            elif data.startswith('COMMIT '):
                try:
                    seen = sq(self.s,'SELECT 1 FROM dbo.cdc_ledger WHERE commit_lsn=?',(lsn,))
                    if seen:
                        self.s.rollback()
                        self.replayed += 1
                        log('cdc_duplicate_skipped',commit_lsn=lsn,xid=xid)
                    else:
                        for table,op,vals in changes:
                            column = 'balance' if table=='accounts' else 'amount'
                            if op=='INSERT':
                                sq(self.s,f'INSERT INTO dbo.{table}(id,{column}) VALUES (?,?)',(vals['id'],vals[column]))
                            elif op=='UPDATE':
                                sq(self.s,f'UPDATE dbo.{table} SET {column}=? WHERE id=?',(vals[column],vals['id']))
                            else:
                                sq(self.s,f'DELETE FROM dbo.{table} WHERE id=?',(vals['id'],))
                        sq(self.s,'INSERT INTO dbo.cdc_ledger(commit_lsn,source_xid,change_count) VALUES (?,?,?)',(lsn,xid,len(changes)))
                        self.s.commit()
                        self.applied += 1
                        log('cdc_target_committed',commit_lsn=lsn,xid=xid,changes=len(changes),journal_ids=[v['id'] for t,o,v in changes if t=='journal' and o=='INSERT'])
                        if self.crash_once and changes:
                            self.crash_once = False
                            log('fault_injected_after_target_commit_before_source_ack',commit_lsn=lsn)
                            # Disconnect both clients at the uncertain-ACK boundary.
                            self.close()
                            self.p = pg(app='lab-cdc-restarted')
                            self.s = sql()
                            return 1
                    consumed = pq(self.p,"SELECT count(*) FROM pg_logical_slot_get_changes('golive_slot',%s::pg_lsn,NULL)",(lsn,))
                    log('cdc_source_acknowledged',commit_lsn=lsn,records=consumed[0][0])
                except Exception:
                    self.s.rollback()
                    raise
                changes = []
            else:
                raise ValueError('Unsupported decoder message: '+data)
        return len(rows)


def snapshots(p,s,label):
    result = {}
    for table,col in [('accounts','balance'),('journal','amount')]:
        a = pq(p,f'SELECT id,{col} FROM {table} ORDER BY id')
        b = sq(s,f'SELECT id,{col} FROM dbo.{table} ORDER BY id')
        s.rollback()
        result[table] = {'source_rows':len(a),'target_rows':len(b),'source_sum':sum(x[1] for x in a),'target_sum':sum(x[1] for x in b),'source_sha256':canonical(a),'target_sha256':canonical(b)}
        check(a==b,f'{label}_{table}_all_rows_equal',**result[table])
    (E / (label+'-comparison.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


def main():
    if (E/'run-started.json').exists():
        raise RuntimeError('Single-use lab already started. Inspect evidence; do not reset data implicitly.')
    p = pg()
    s = sql()
    versions = {'postgres':pq(p,'SELECT version()')[0][0],'sql_server':sq(s,'SELECT @@VERSION')[0][0],'python':sys.version,'odbc':pyodbc.drivers()}
    s.rollback()
    log('environment_verified',**versions)
    (E/'run-started.json').write_text(json.dumps({'utc':datetime.now(timezone.utc).isoformat(),'versions':versions},indent=2),encoding='utf-8')
    pq(p,(ROOT/'source.sql').read_text())
    sq(s,(ROOT/'target.sql').read_text())
    s.commit()
    slot = pq(p,"SELECT slot_name,lsn::text FROM pg_create_logical_replication_slot('golive_slot','test_decoding')")
    log('slot_created_before_initial_copy',slot=slot)
    baseline = pq(p,'SELECT id,balance FROM accounts ORDER BY id')
    cur = s.cursor()
    cur.executemany('INSERT INTO dbo.accounts(id,balance) VALUES (?,?)',baseline)
    s.commit()
    cur.close()
    snapshots(p,s,'initial')
    log('initial_copy_complete',rows=len(baseline),source_writers_running=False)

    long_ready = threading.Event()
    release_long = threading.Event()
    long_done = threading.Event()
    worker_done = threading.Event()
    errors = []
    long_info = {}

    def long_tx():
        c = pg('lab_app','lab-long-transfer')
        c.autocommit = False
        try:
            pq(c,'UPDATE accounts SET balance=balance-700 WHERE id=1')
            pq(c,'UPDATE accounts SET balance=balance+700 WHERE id=2')
            pq(c,'INSERT INTO journal VALUES (900001,700)')
            long_info['xid'] = pq(c,'SELECT txid_current()')[0][0]
            long_info['opened_at'] = time.monotonic()
            log('long_transaction_open',xid=long_info['xid'],balance_delta=[-700,700],journal_id=900001)
            long_ready.set()
            if not release_long.wait(240):
                raise TimeoutError('Long transaction not released')
            c.commit()
            long_info['duration_s'] = round(time.monotonic()-long_info['opened_at'],3)
            log('long_transaction_committed',xid=long_info['xid'],duration_s=long_info['duration_s'])
        except Exception as exc:
            c.rollback()
            errors.append(str(exc))
            long_ready.set()
        finally:
            c.close()
            long_done.set()

    def short_work():
        c = pg('lab_app','lab-short-writer')
        c.autocommit = False
        try:
            for i in range(30):
                k = 10+i%70
                pq(c,'UPDATE accounts SET balance=balance-1 WHERE id=%s',(k,))
                pq(c,'UPDATE accounts SET balance=balance+1 WHERE id=%s',(k+1,))
                pq(c,'INSERT INTO journal VALUES (%s,1)',(1000+i,))
                pq(c,'INSERT INTO accounts VALUES (%s,5)',(10000+i,))
                pq(c,'UPDATE accounts SET balance=7 WHERE id=%s',(10000+i,))
                if i%2==0:
                    pq(c,'DELETE FROM accounts WHERE id=%s',(10000+i,))
                c.commit()
                log('short_transaction_committed',index=i)
                time.sleep(.5)
            pq(c,'INSERT INTO journal VALUES (888888,999)')
            c.rollback()
            log('source_transaction_rolled_back',journal_id=888888)
        except Exception as exc:
            errors.append(str(exc))
            c.rollback()
        finally:
            c.close()
            worker_done.set()

    lt = threading.Thread(target=long_tx)
    st = threading.Thread(target=short_work)
    lt.start()
    check(long_ready.wait(15) and not errors,'long_transaction_started')
    st.start()
    cdc = CDC()
    fenced = False
    checked = False
    maintenance_start = None
    try:
        while not long_done.is_set():
            cdc.poll()
            age = time.monotonic()-long_info['opened_at']
            if worker_done.is_set() and not fenced:
                maintenance_start = time.monotonic()
                pq(p,'UPDATE admission SET enabled=false WHERE id=1')
                log('maintenance_started_new_source_writes_disabled')
                blocked = pg('lab_app','lab-admission-probe')
                try:
                    pq(blocked,'INSERT INTO journal VALUES (777777,1)')
                    raise AssertionError('Admission incorrectly permitted a write')
                except psycopg2.Error as exc:
                    check(exc.pgcode=='P0001','new_source_write_rejected_during_drain',sqlstate=exc.pgcode)
                finally:
                    blocked.close()
                fenced = True
            if age>=30 and not checked:
                active = pq(p,"SELECT pid,application_name,state,extract(epoch from clock_timestamp()-xact_start)::float8 FROM pg_stat_activity WHERE datname='golive' AND application_name='lab-long-transfer' AND xact_start IS NOT NULL")
                old_pg = pq(p,'SELECT id,balance FROM accounts WHERE id IN (1,2) ORDER BY id')
                old_sql = sq(s,'SELECT id,balance FROM dbo.accounts WHERE id IN (1,2) ORDER BY id')
                missing = sq(s,'SELECT COUNT(*) FROM dbo.journal WHERE id=900001')[0][0]
                short_count = sq(s,'SELECT COUNT(*) FROM dbo.journal WHERE id BETWEEN 1000 AND 1029')[0][0]
                s.rollback()
                check(len(active)==1,'cutover_gate_rejects_active_long_transaction',active_transactions=active,decision='NO_GO')
                check(old_pg==[(1,100000),(2,100000)] and old_sql==old_pg and missing==0,'no_partial_long_transaction_visible',source=old_pg,target=old_sql)
                check(short_count>0,'short_transactions_replicated_while_long_transaction_open',target_short_transactions=short_count)
                log('slot_observation_during_long_transaction',slot=pq(p,"SELECT slot_name,restart_lsn::text,confirmed_flush_lsn::text,pg_wal_lsn_diff(pg_current_wal_lsn(),restart_lsn)::bigint FROM pg_replication_slots WHERE slot_name='golive_slot'"))
                checked = True
            if age>=120 and fenced:
                release_long.set()
            if errors:
                raise RuntimeError(errors)
            time.sleep(.3)

        lt.join()
        st.join()
        check(not errors,'source_workload_threads_succeeded',errors=errors)
        check(checked,'long_transaction_gate_was_exercised')
        # Revoke permissions and lock tables only after all pre-existing writers drain.
        pq(p,'REVOKE INSERT,UPDATE,DELETE ON accounts,journal FROM lab_app')
        p.autocommit = False
        pq(p,"SET LOCAL lock_timeout='10s'")
        pq(p,'LOCK TABLE accounts,journal IN ACCESS EXCLUSIVE MODE')
        active = pq(p,"SELECT application_name,state FROM pg_stat_activity WHERE datname='golive' AND usename='lab_app' AND xact_start IS NOT NULL")
        check(not active,'all_source_application_transactions_drained',active=active)
        pq(p,'INSERT INTO journal VALUES (999999,0)')
        p.commit()
        p.autocommit = True
        log('source_fenced_and_barrier_committed',barrier_id=999999)
        deadline = time.monotonic()+180
        while time.monotonic()<deadline:
            cdc.poll()
            barrier = sq(s,'SELECT COUNT(*) FROM dbo.journal WHERE id=999999')[0][0]
            s.rollback()
            if barrier:
                break
            time.sleep(.3)
        check(barrier==1,'target_barrier_received')
        check(cdc.replayed>=1,'uncertain_ack_replay_deduplicated',duplicates_skipped=cdc.replayed)
        final = snapshots(p,s,'cutover')
        long_rows = sq(s,'SELECT id,balance FROM dbo.accounts WHERE id IN (1,2) ORDER BY id')
        rolled_back = sq(s,'SELECT COUNT(*) FROM dbo.journal WHERE id IN (888888,777777)')[0][0]
        s.rollback()
        check(long_rows==[(1,99300),(2,100700)],'committed_long_transaction_fully_applied',rows=long_rows)
        check(rolled_back==0,'rollback_and_rejected_write_not_replicated')
        blocked = pg('lab_app','lab-final-source-write-probe')
        try:
            pq(blocked,'INSERT INTO journal VALUES (777778,1)')
            raise AssertionError('Source accepted write after final fence')
        except psycopg2.Error as exc:
            check(exc.pgcode=='42501','source_app_permissions_fenced',sqlstate=exc.pgcode)
        finally:
            blocked.close()
        (ROOT/'app-route.json').write_text(json.dumps({'engine':'azure-sql','server':CFG['server']+'.database.windows.net','database':CFG['database'],'switched_at':datetime.now(timezone.utc).isoformat()},indent=2),encoding='utf-8')
        log('application_route_switched_to_azure_sql',decision='GO')
        # A separate application process reads the route and opens its own connection.
        probe = subprocess.run([sys.executable,str(ROOT/'app.py'),'transfer'],cwd=ROOT,text=True,capture_output=True,timeout=60)
        log('application_process_result',returncode=probe.returncode,stdout=probe.stdout.strip(),stderr=probe.stderr.strip())
        check(probe.returncode==0,'application_process_succeeded')
        rows = sq(s,'SELECT id,balance FROM dbo.accounts WHERE id IN (3,4) ORDER BY id')
        s.rollback()
        check(rows==[(3,99995),(4,100005)],'azure_sql_post_cutover_business_write',rows=rows)
        check(pq(p,'SELECT count(*) FROM journal WHERE id=1000000')[0][0]==0,'post_cutover_write_exists_only_on_target')
        duration = round(time.monotonic()-maintenance_start,3)
        ledger = sq(s,'SELECT commit_lsn,source_xid,change_count,applied_at FROM dbo.cdc_ledger ORDER BY applied_at')
        s.rollback()
        (E/'target-ledger.json').write_text(json.dumps(ledger,indent=2,default=str),encoding='utf-8')
        summary = {'status':'PASS','long_transaction_seconds':long_info['duration_s'],'maintenance_until_target_write_verification_seconds':duration,'short_transactions':30,'duplicate_transactions_skipped':cdc.replayed,'cutover_comparison':final,'ledger_transactions':len(ledger),'source_fenced':True,'target_write_verified':True,'reverse_replication':False}
        (E/'result.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
        log('rehearsal_passed',**summary)
    finally:
        release_long.set()
        lt.join(timeout=15)
        st.join(timeout=15)
        cdc.close()
        p.close()
        s.close()


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        log('rehearsal_failed',error=str(exc),traceback=traceback.format_exc())
        sys.exit(1)
