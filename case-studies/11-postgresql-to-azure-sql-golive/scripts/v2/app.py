"""Independent business application process; respects the cutover route."""
import json
from common import ROOT,SCHEMA,sql,sq
route=json.loads((ROOT/'app-route.json').read_text())
if route!={'engine':'azure-sql','schema':SCHEMA}:raise RuntimeError('Unexpected route')
s=sql()
try:
    sq(s,f'''SET XACT_ABORT ON; BEGIN TRAN;
UPDATE {SCHEMA}.accounts SET balance=balance-5 WHERE id=3;
UPDATE {SCHEMA}.accounts SET balance=balance+5 WHERE id=4;
INSERT {SCHEMA}.journal VALUES(1000000,5); COMMIT;''')
    print(json.dumps({'engine':'azure-sql','balances':sq(s,f'SELECT id,balance FROM {SCHEMA}.accounts WHERE id IN(3,4) ORDER BY id')}))
finally:s.close()
