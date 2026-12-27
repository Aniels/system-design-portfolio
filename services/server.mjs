import { createServer } from 'node:http';
import { timingSafeEqual, randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { openStore, requireThat } from './store.mjs';

process.umask(0o077);
const { SERVICE, DB_FILE, TOKEN_FILE, ORIGIN, HOSTS, PORT='8080', BIND='127.0.0.1', TENANT='default' } = process.env;
const links = SERVICE === 'links';
const hosts = new Set(HOSTS?.split(','));
if ((!links && SERVICE!=='stock') || !DB_FILE?.startsWith('/') || !/^[\w-]{1,64}$/.test(TENANT) ||
  (links && (!URL.canParse(ORIGIN) || new URL(ORIGIN).origin!==ORIGIN || !ORIGIN.startsWith('https://') ||
    !hosts.size || [...hosts].some(h=>!/^([a-z0-9-]+\.)+[a-z]{2,63}$/.test(h)))))
  throw Error('Invalid service settings');
const secret = readFileSync(TOKEN_FILE,'utf8').trim();
if (!/^[\w-]{43,128}$/.test(secret)) throw Error('Invalid key format');
const expected = Buffer.from('Bearer '+secret);
const db = openStore(DB_FILE,SERVICE,ORIGIN,hosts);
const page = readFileSync(new URL('./index.html',import.meta.url),'utf8')
  .replaceAll('__TITLE__',links?'短網址管理':'會員與庫存')
  .replace('__DESC__',links?'建立有期限的連結，或立即撤銷既有短碼。':'先註冊會員並建立一批庫存，再預留、確認或釋放數量。');
const script = readFileSync(new URL('./console.js',import.meta.url));
let budget=0, windowStart=0;
const server = createServer({requestTimeout:15000,headersTimeout:10000,maxHeaderSize:8192}, async(req,res)=>{
  const id = randomUUID(), started = performance.now();
  res.setHeader('Cache-Control','no-store');
  res.setHeader('X-Content-Type-Options','nosniff');
  res.setHeader('X-Request-Id', id);
  res.setHeader('Referrer-Policy','no-referrer');
  function send(status,body) {
    res.writeHead(status,{'Content-Type':'application/json'});
    res.end(JSON.stringify(body));
  }
  const {url:path,method,headers} = req;
  try {
    requireThat(!headers['transfer-encoding'] && Number(headers['content-length']||0)<=4096,413,'body_limit');
    requireThat(method==='POST'||!Number(headers['content-length']),400,'unexpected_body');
    if(method==='GET' && (path==='/' || path==='/console.js')) {
      res.setHeader('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'");
      res.setHeader('Content-Type',path==='/'?'text/html; charset=utf-8':'text/javascript; charset=utf-8');
      return res.end(path==='/'?page:script);
    }
    if(method==='GET' && path==='/live') return send(200,{live:true});
    if(method==='GET' && path==='/ready') return send(db.ready()?.revision===1?200:503,{service:SERVICE});
    const code = links && path.match(/^\/r\/([A-Za-z0-9_-]{16})$/);
    if(code && ['HEAD','GET'].includes(method)) {
      res.writeHead(302,{Location:db.redirect(code[1])});
      return res.end();
    }
    requireThat(path.startsWith('/v1/'),404,'missing');
    const auth = Buffer.from(headers.authorization||'');
    requireThat(auth.length===expected.length && timingSafeEqual(auth,expected),401,'unauthorized');
    if(method==='GET') return send(200,db.read(TENANT,path));
    requireThat(method==='POST',405,'method');
    if(Date.now()-windowStart>=1000) {windowStart=Date.now(); budget=0;}
    requireThat(++budget<=50,429,'slow_down');
    const key = headers['idempotency-key'];
    requireThat(/^[\w-]{8,96}$/.test(key||''),400,'invalid_key');
    requireThat(/^application\/json(?:;\s*charset=utf-8)?$/i.test(headers['content-type']||''),415,'json_required');
    const parts=[];
    for await (const chunk of req) parts.push(chunk);
    let body;
    try {body=JSON.parse(new TextDecoder('utf8',{fatal:true}).decode(Buffer.concat(parts)));}
    catch {requireThat(false,400,'invalid_json');}
    send(200,db.write(TENANT,key,path,body));
  } catch(e) {
    const busy=[5,6,10,13].includes(e.errcode & 255);
    if(!res.headersSent) send(e.status|| (busy?503:500),{error:e.status?e.code:busy?'retry':'internal',requestId:id});
    if(!e.status) console.error(JSON.stringify({id,code:e.code,sqlite:e.errcode}));
  } finally {
    if(!['/ready','/live'].includes(path)) console.log(JSON.stringify({
      id,service:SERVICE,method,status:res.statusCode,ms:+(performance.now()-started).toFixed(2)
    }));
  }
});
server.setTimeout(15000,s=>s.destroy());
server.listen(Number(PORT),BIND,()=>console.log(JSON.stringify({port:server.address().port,service:SERVICE})));
for(const signal of ['SIGINT','SIGTERM']) process.once(signal,()=>server.close(()=>db.close()));
