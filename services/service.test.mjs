import test from 'node:test';
import assert from 'node:assert/strict';
import { randomBytes,randomUUID } from 'node:crypto';
import { mkdtempSync,writeFileSync,rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { spawn,execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { DatabaseSync } from 'node:sqlite';
import { setTimeout as sleep } from 'node:timers/promises';

async function fixture(t,service) {
  const dir=mkdtempSync(tmpdir()+'/release-');
  const token=randomBytes(32).toString('hex');
  writeFileSync(dir+'/key',token,{mode:0o600});
  const env={SERVICE:service,DB_FILE:dir+'/test.db',PORT:'0',TOKEN_FILE:dir+'/key',
    ORIGIN:'https://go.example.org',HOSTS:'example.org'};
  const children=[];
  t.after(async()=>{
    await Promise.all(children.filter(p=>p.exitCode===null && !p.signalCode).map(p=>{
      const done=once(p,'exit'); p.kill(); return done;
    }));
    rmSync(dir,{recursive:true});
  });
  async function start(extra={}) {
    const child=spawn(process.execPath,['server.mjs'],{env:{...env,...extra},stdio:['ignore','pipe','inherit']});
    children.push(child);
    const [line]=await Promise.race([once(child.stdout,'data'),once(child,'exit').then(()=>[null])]);
    assert.ok(line,'startup failed');
    const base='http://127.0.0.1:'+JSON.parse(line.toString().split('\n')[0]).port;
    async function request(path,body,key=randomUUID(),status=200,auth=token) {
      const r=await fetch(base+path,{method:body===undefined?'GET':'POST',redirect:'manual',
        headers:{Authorization:'Bearer '+auth,'Idempotency-Key':key,'Content-Type':'application/json'},
        body:JSON.stringify(body),signal:AbortSignal.timeout(5000)});
      assert.equal(r.headers.get('cache-control'),'no-store');
      if(status) assert.equal(r.status,status,path);
      if(r.status===302) return r.headers.get('location');
      return {...await r.json(),status:r.status};
    }
    await request('/ready');
    const page=await fetch(base+'/');
    assert.match(page.headers.get('content-security-policy'),/frame-ancestors 'none'/);
    assert.ok((await page.text()).includes(service==='links'?'短網址管理':'會員與庫存'));
    assert.equal((await fetch(base+'/console.js')).status,200);
    return request;
  }
  return {start,dir,env,children};
}

test('links: deny unsafe targets, replay, expire, revoke and survive restart',async t=>{
  const {start,children}=await fixture(t,'links');
  const send=await start();
  const path='/v1/links',body={url:'https://example.org/docs'};
  await send(path,body,undefined,401,'wrong');
  await send(path,{url:'x'.repeat(5000)},undefined,413);
  for(const url of ['http://example.org','https://example.org.evil.org','https://user@example.org','javascript:alert(1)'])
    await send(path,{url},undefined,422);
  const key=randomUUID();
  const link=await send(path,body,key);
  assert.deepEqual(await send(path,body,key),link);
  await send(path,{...body,ttl:20},key,409);
  const exit=once(children[0],'exit');
  children[0].kill('SIGKILL'); await exit;
  const next=await start();
  const short='/r/'+link.code;
  assert.equal(await next(short,undefined,undefined,302),body.url);
  await next(path+'/'+link.code+'/revoke',{});
  await next(short,undefined,undefined,410);
  const exp=await next(path,{...body,ttl:1});
  await sleep(1100);
  await next('/r/'+exp.code,undefined,undefined,410);
});

test('stock: two writers, duplicate email, replay, final states and tenant isolation',async t=>{
  const {start}=await fixture(t,'stock');
  const a=await start(),b=await start(),other=await start({TENANT:'other'});
  const m='/v1/members', h='/v1/holds', l='/v1/lots', email='demo@example.org';
  const members=await Promise.all([a(m,{email},undefined,0),b(m,{email:email.toUpperCase()},undefined,0)]);
  assert.deepEqual(members.map(x=>x.status).sort(),[200,409]);
  const member=members.find(x=>x.member).member;
  await other(m,{email});
  const lot='A';
  await a(l,{lot,qty:100});
  await other(l+'/A',undefined,undefined,404);
  const keys=[randomUUID(),randomUUID()],qtys=[80,60];
  const results=await Promise.all([a,b].map((fn,i)=>fn(h,{qty:qtys[i],member,lot},keys[i],0)));
  assert.deepEqual(results.map(x=>x.status).sort(),[200,409]);
  const i=results.findIndex(x=>x.status===200),qty=qtys[i],id=results[i].id;
  assert.equal((await b(l+'/A')).available,100-qty);
  assert.equal((await b(h,{member,lot,qty},keys[i])).id,id);
  await b(h,{member,lot,qty:1},keys[i],409);
  await other(h+'/'+id+'/release',{},undefined,404);
  await a(h+'/'+id+'/release',{});
  await b(h+'/'+id+'/confirm',{},undefined,409);
  assert.equal((await b(l+'/A')).available,100);
  const key=randomUUID();
  const holds=await Promise.all([a,b].map(fn=>fn(h,{member,lot,qty:30},key)));
  assert.equal(holds[0].id,holds[1].id);
  await a(h+'/'+holds[0].id+'/confirm',{});
  await b(h+'/'+holds[0].id+'/release',{},undefined,409);
  assert.equal((await b(l+'/A')).available,70);
  assert.equal(Object.keys(await a('/v1/events/0')).length-1,6);
});

test('event failure rolls back debit and key, verified snapshot restores replay',async t=>{
  const {env,start,dir}=await fixture(t,'stock');
  const a=await start();
  const {member}=await a('/v1/members',{email:'test@example.org'});
  await a('/v1/lots',{lot:'B',qty:100});
  const db=new DatabaseSync(env.DB_FILE);
  db.exec("CREATE TRIGGER fail BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'inject'); END");
  const key=randomUUID(), body={member,lot:'B',qty:60};
  await a('/v1/holds',body,key,500);
  assert.equal((await a('/v1/lots/B')).available,100);
  db.exec('DROP TRIGGER fail'); db.close();
  const {id}=await a('/v1/holds',body,key);
  execFileSync(process.execPath,['backup.mjs',dir+'/bak'],{env});
  const restored=await start({DB_FILE:dir+'/bak/snapshot.db'});
  assert.equal((await restored('/v1/holds',body,key)).id,id);
  assert.equal((await restored('/v1/lots/B')).available,40);
});

test('admin page, browser script and private API boundary',async t=>{
  const {start}=await fixture(t,'stock');
  const request=await start();
  await request('/v1/lots/A',undefined,undefined,401,'bad');
  await request('/v1/links',{url:'https://example.org'},undefined,404);
  await request('/v1/lots',{lot:'bad',qty:-1},undefined,422);
  await request('/v1/lots',{lot:'A',qty:2},'short',400);
  await request('/v1/lots',{lot:'A',qty:2});
  await request('/v1/lots',{lot:'A',qty:200},undefined,409);
  assert.equal((await request('/v1/lots/A')).available,2);
});
