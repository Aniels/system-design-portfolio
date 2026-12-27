import {DatabaseSync,backup} from 'node:sqlite';
import {mkdirSync,rmSync} from 'node:fs';
import {join} from 'node:path';
process.umask(0o077);
const dir=process.argv[2];
const source=new DatabaseSync(process.env.DB_FILE,{readOnly:true});
mkdirSync(dir);
try {
  const file=join(dir,'snapshot.db');
  await backup(source,file);
  const copy=new DatabaseSync(file,{readOnly:true});
  if(copy.prepare('PRAGMA integrity_check').get().integrity_check!=='ok' ||
    copy.prepare('PRAGMA foreign_key_check').get() ||
    copy.prepare('SELECT service FROM version').get().service!==process.env.SERVICE)
    throw Error('Invalid backup');
  copy.close();
  console.log(file);
} catch(e) {
  rmSync(dir,{recursive:true});
  throw e;
} finally {source.close();}
