import { DatabaseSync } from 'node:sqlite';
import { randomBytes, randomUUID } from 'node:crypto';

export function requireThat(valid, status = 422, code = 'invalid_request') {
  if (!valid) throw Object.assign(new Error(code), { status, code });
}

const identifier = /^[A-Za-z0-9_-]{1,64}$/;
const validId = x => typeof x === 'string' && identifier.test(x);
const shape = (obj, keys) => Object.keys(obj).every(k => keys.includes(k));

export function openStore(file, role, origin, hosts) {
  const db = new DatabaseSync(file, {timeout: 2000});
  const get = (sql, ...args) => db.prepare(sql).get(...args);
  const run = (sql, ...args) => db.prepare(sql).run(...args);
  db.exec('PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;');
  function atomic(fn) {
    db.exec('BEGIN IMMEDIATE');
    try {
      const value = fn();
      db.exec('COMMIT');
      return value;
    } catch (e) {
      if (db.isTransaction) db.exec('ROLLBACK');
      throw e;
    }
  }

  atomic(() => {
    db.exec('CREATE TABLE IF NOT EXISTS version(service TEXT PRIMARY KEY, revision INTEGER) STRICT');
    const found = get('SELECT * FROM version');
    if (found) {
      if (found.service !== role || found.revision !== 1) throw Error('Incompatible store');
      return;
    }
    run('INSERT INTO version VALUES(?,1)', role);
    db.exec('CREATE TABLE requests(tenant TEXT, key TEXT, payload TEXT, result TEXT, PRIMARY KEY(tenant,key)) STRICT');
    db.exec(role === 'links' ? [
      'CREATE TABLE links(code TEXT PRIMARY KEY, url TEXT, expires INTEGER, revoked INTEGER DEFAULT 0) STRICT'
    ].join('') : [
      'CREATE TABLE members(tenant TEXT, id TEXT, email TEXT, PRIMARY KEY(tenant,id), UNIQUE(tenant,email)) STRICT',
      'CREATE TABLE stock(tenant TEXT, lot TEXT, available INTEGER CHECK(available BETWEEN 0 AND 1000000000), PRIMARY KEY(tenant,lot)) STRICT',
      "CREATE TABLE holds(tenant TEXT, id TEXT, member TEXT, lot TEXT, qty INTEGER CHECK(qty>0), state TEXT CHECK(state IN ('held','released','confirmed')), PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,member) REFERENCES members(tenant,id), FOREIGN KEY(tenant,lot) REFERENCES stock(tenant,lot)) STRICT",
      'CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT, at INTEGER, data TEXT) STRICT',
      'CREATE INDEX tenant_events ON events(tenant,seq)'
    ].join(';'));
  });

  function change(tenant, path, b) {
    const { lot, qty, member } = b;
    if (role === 'links') {
      const revoke = path.match(/^\/v1\/links\/([A-Za-z0-9_-]{16})\/revoke$/);
      if (revoke) {
        requireThat(shape(b, []));
        requireThat(run('UPDATE links SET revoked=1 WHERE code=?', revoke[1]).changes,404,'missing');
        return {code: revoke[1], revoked:true};
      }
      requireThat(path === '/v1/links',404,'missing');
      requireThat(shape(b,['url','ttl']) && typeof b.url === 'string' && b.url.length <= 2048 &&
        !/[\s\\\u0000-\u001f]/.test(b.url) && URL.canParse(b.url));
      const u = new URL(b.url);
      requireThat(u.protocol === 'https:' && !u.port && !u.username && !u.password &&
        hosts.has(u.hostname) && u.origin !== origin && u.href.length <= 2048);
      const ttl = b.ttl === undefined ? 86400 : b.ttl;
      requireThat(Number.isInteger(ttl) && ttl >= 1 && ttl <= 31536000);
      const expires = Date.now() + ttl*1000;
      for (let n=0; n<4; n++) {
        const code = randomBytes(12).toString('base64url');
        if (run('INSERT INTO links(code,url,expires) VALUES(?,?,?) ON CONFLICT(code) DO NOTHING',code,u.href,expires).changes)
          return {code, shortUrl:origin+'/r/'+code, expiresAt:new Date(expires).toISOString()};
      }
      requireThat(false,503,'retry');
    }
    if (path === '/v1/members') {
      requireThat(shape(b,['email']) && typeof b.email === 'string' && b.email.length <= 254 &&
        /^[a-z0-9._+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$/i.test(b.email));
      const id = randomUUID();
      requireThat(run('INSERT INTO members VALUES(?,?,?) ON CONFLICT(tenant,email) DO NOTHING',
        tenant,id,b.email.toLowerCase()).changes,409,'member_exists');
      return {member:id};
    }
    const action = path.match(/^\/v1\/holds\/([a-f0-9-]{36})\/(release|confirm)$/);
    if (action) {
      requireThat(shape(b,[]));
      const hold = get('SELECT id,lot,qty,state FROM holds WHERE tenant=? AND id=?',tenant,action[1]);
      requireThat(hold,404,'missing');
      requireThat(hold.state === 'held',409,'already_final');
      const state = action[2] === 'release' ? 'released' : 'confirmed';
      if (state === 'released') run('UPDATE stock SET available=available+? WHERE tenant=? AND lot=?',hold.qty,tenant,hold.lot);
      run('UPDATE holds SET state=? WHERE tenant=? AND id=?',state,tenant,hold.id);
      return {...hold,state};
    }
    requireThat(['/v1/lots','/v1/holds'].includes(path),404,'missing');
    requireThat(validId(lot) && Number.isInteger(qty) && qty>=1 && qty<=1e9);
    if (path === '/v1/lots') {
      requireThat(shape(b,['lot','qty']));
      requireThat(run('INSERT INTO stock VALUES(?,?,?) ON CONFLICT DO NOTHING',tenant,lot,qty).changes,409,'lot_exists');
      return {lot,available:qty};
    }
    requireThat(shape(b,['lot','qty','member']) && validId(member));
    requireThat(get('SELECT 1 FROM members WHERE tenant=? AND id=?',tenant,member),404,'unknown_member');
    requireThat(run('UPDATE stock SET available=available-? WHERE tenant=? AND lot=? AND available>=?',
      qty,tenant,lot,qty).changes,409,'unavailable');
    const id = randomUUID();
    run("INSERT INTO holds VALUES(?,?,?,?,?,'held')",tenant,id,member,lot,qty);
    return {id,member,lot,qty,state:'held'};
  }

  return {
    close: () => db.close(),
    ready: () => get('SELECT revision FROM version'),
    redirect(code) {
      const row = get('SELECT * FROM links WHERE code=?',code);
      requireThat(row,404,'missing');
      requireThat(!row.revoked && row.expires>Date.now() && hosts.has(new URL(row.url).hostname),410,'gone');
      return row.url;
    },
    read(tenant,path) {
      if(role === 'links') requireThat(false,404,'missing');
      const lot = path.match(/^\/v1\/lots\/([A-Za-z0-9_-]{1,64})$/);
      const hold = path.match(/^\/v1\/holds\/([a-f0-9-]{36})$/);
      const cursor = path.match(/^\/v1\/events\/(\d{1,15})$/);
      if (cursor) return db.prepare('SELECT seq,at,data FROM events WHERE tenant=? AND seq>? ORDER BY seq LIMIT 100')
        .all(tenant, Number(cursor[1])).map(e=>({...e,data:JSON.parse(e.data)}));
      const row = lot ? get('SELECT lot,available FROM stock WHERE tenant=? AND lot=?',tenant,lot[1])
        : hold && get('SELECT id,member,lot,qty,state FROM holds WHERE tenant=? AND id=?',tenant,hold[1]);
      requireThat(row,404,'missing');
      return row;
    },
    write(tenant,key,path,b) {
      requireThat(b && typeof b === 'object' && !Array.isArray(b) &&
        Object.values(b).every(x=>['string','number'].includes(typeof x)));
      const payload = JSON.stringify([path,Object.entries(b).sort(([a],[c])=>a<c?-1:a>c?1:0)]);
      return atomic(()=>{
        const prev = get('SELECT * FROM requests WHERE tenant=? AND key=?',tenant,key);
        if(prev) {
          requireThat(prev.payload === payload,409,'key_reused');
          return JSON.parse(prev.result);
        }
        const result = change(tenant,path,b);
        if(role==='stock') run('INSERT INTO events(tenant,at,data) VALUES(?,?,?)',tenant,Date.now(),JSON.stringify({path,result}));
        run('INSERT INTO requests VALUES(?,?,?,?)',tenant,key,payload,JSON.stringify(result));
        return result;
      });
    }
  };
}
