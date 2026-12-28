"""Read-only evidence capture after the rehearsal, before closing access."""
import json
from datetime import datetime,timezone
from rehearse import E,pg,sql,pq,sq

p = pg(app='lab-final-evidence')
s = sql()
try:
    source = {'captured_at':datetime.now(timezone.utc).isoformat()}
    target = {'captured_at':datetime.now(timezone.utc).isoformat()}
    for table,col in [('accounts','balance'),('journal','amount')]:
        source[table] = pq(p,f'SELECT id,{col} FROM {table} ORDER BY id')
        target[table] = sq(s,f'SELECT id,{col} FROM dbo.{table} ORDER BY id')
    source['admission'] = pq(p,'SELECT * FROM admission')
    source['slot'] = pq(p,"SELECT slot_name,restart_lsn::text,confirmed_flush_lsn::text,active FROM pg_replication_slots WHERE slot_name='golive_slot'")
    source['app_write_privileges'] = pq(p,"SELECT has_table_privilege('lab_app','accounts','INSERT'),has_table_privilege('lab_app','accounts','UPDATE'),has_table_privilege('lab_app','accounts','DELETE')")
    target['app_probe'] = sq(s,'SELECT id,created_at FROM dbo.app_probe')
    target['ledger'] = sq(s,'SELECT commit_lsn,source_xid,change_count,applied_at FROM dbo.cdc_ledger ORDER BY applied_at')
    for name,body in [('source-final.json',source),('target-final.json',target)]:
        (E/name).write_text(json.dumps(body,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'source_accounts':len(source['accounts']),'target_accounts':len(target['accounts']),'source_journal':len(source['journal']),'target_journal':len(target['journal']),'source_app_write_privileges':source['app_write_privileges'],'app_probe':target['app_probe']},default=str))
finally:
    s.rollback()
    p.close()
    s.close()
