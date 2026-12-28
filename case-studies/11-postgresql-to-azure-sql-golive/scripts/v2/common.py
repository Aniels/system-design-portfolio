"""Shared lab connections; environment variables override local private config.
No access tokens are persisted. Database identifiers are validated, not interpolated unchecked.
"""
import json, os, pathlib, struct, time, threading
from datetime import datetime, timezone
import psycopg2, pyodbc
from azure.identity import AzureCliCredential

ROOT = pathlib.Path(__file__).resolve().parent
fallback = ROOT.parent/'pg-azsql-golive'/'config.json'
CFG = json.loads(fallback.read_text(encoding='utf-8-sig')) if fallback.exists() else {}
SERVER = os.getenv('LAB_SQL_SERVER', CFG.get('server',''))
DATABASE = os.getenv('LAB_SQL_DATABASE', CFG.get('database','golive_lab'))
PORT = int(os.getenv('LAB_PG_PORT',CFG.get('pg_port',55432)))
PGDB = os.getenv('LAB_PG_DATABASE','golive_v2')
SCHEMA = os.getenv('LAB_SQL_SCHEMA','r2')
if not SCHEMA.isidentifier(): raise ValueError('Invalid schema')
E = ROOT/'evidence'
E.mkdir(exist_ok=True)
START = time.monotonic()
LOCK = threading.Lock()
CREDENTIAL = AzureCliCredential()

def log(event,**kw):
    row = dict(utc=datetime.now(timezone.utc).isoformat(),mono=time.monotonic(),elapsed_s=round(time.monotonic()-START,3),event=event,**kw)
    with LOCK:
        with (E/'timeline.jsonl').open('a',encoding='utf-8') as f: f.write(json.dumps(row,default=str)+'\n')
        print(json.dumps(row,default=str),flush=True)
    return row

def dump(name,value):
    (E/name).write_text(json.dumps(value,indent=2,default=str),encoding='utf-8')

def pg(user='postgres',app='v2-admin',database=None,**kwargs):
    c=psycopg2.connect(host='127.0.0.1',port=PORT,dbname=database or PGDB,user=user,application_name=app,connect_timeout=10,**kwargs)
    if not kwargs.get('connection_factory'):c.autocommit=True
    return c

def sql(auto=True):
    raw=CREDENTIAL.get_token('https://database.windows.net/.default').token.encode('utf-16-le')
    return pyodbc.connect('DRIVER={ODBC Driver 17 for SQL Server};SERVER=tcp:'+SERVER+'.database.windows.net,1433;DATABASE='+DATABASE+';Encrypt=yes;TrustServerCertificate=no;',attrs_before={1256:struct.pack('<I',len(raw))+raw},autocommit=auto,timeout=30)

def pq(c,q,args=None):
    with c.cursor() as cur:
        cur.execute(q,args)
        return cur.fetchall() if cur.description else []

def sq(c,q,args=()):
    cur=c.cursor()
    try:
        cur.execute(q,args)
        rows=[]
        while True:
            if cur.description: rows=[tuple(x) for x in cur.fetchall()]
            if not cur.nextset(): break
        return rows
    finally: cur.close()

def check(ok,name,**kw):
    log('assertion',name=name,passed=bool(ok),**kw)
    if not ok: raise AssertionError(name)
