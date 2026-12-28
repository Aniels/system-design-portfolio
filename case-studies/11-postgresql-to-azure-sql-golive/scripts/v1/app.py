"""Lab application: actually opens the engine selected in app-route.json.
Azure SQL uses the operator's Entra identity for this isolated rehearsal only.
"""
import json
import sys
from rehearse import ROOT, pg, sql, pq, sq

route_path = ROOT/'app-route.json'
route = json.loads(route_path.read_text()) if route_path.exists() else {'engine':'postgresql'}
if len(sys.argv)!=2 or sys.argv[1] not in ('read','transfer'):
    raise SystemExit('Usage: app.py read|transfer')
is_sql = route['engine']=='azure-sql'
conn = sql() if is_sql else pg('lab_app','lab-application')
conn.autocommit = False
query = sq if is_sql else pq
prefix = 'dbo.' if is_sql else ''
try:
    if sys.argv[1]=='transfer':
        query(conn,f'UPDATE {prefix}accounts SET balance=balance-5 WHERE id=3')
        query(conn,f'UPDATE {prefix}accounts SET balance=balance+5 WHERE id=4')
        query(conn,f'INSERT INTO {prefix}journal VALUES (1000000,5)')
        if is_sql:
            query(conn,'INSERT INTO dbo.app_probe(id) VALUES (1)')
        conn.commit()
    rows = query(conn,f'SELECT id,balance FROM {prefix}accounts WHERE id IN (3,4) ORDER BY id')
    print(json.dumps({'engine':route['engine'],'action':sys.argv[1],'balances':rows}))
    conn.rollback()
except Exception:
    conn.rollback()
    raise
finally:
    conn.close()
