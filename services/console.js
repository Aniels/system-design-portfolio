'use strict';
const el=id=>document.getElementById(id);
const links=document.title.startsWith('短網址');
const fields={
  url:['目的網址','url'],ttl:['有效秒數','number'],code:['短碼','text'],
  email:['會員信箱','email'],lot:['批次代號','text'],qty:['數量','number'],
  member:['會員 ID','text'],id:['預留 ID','text'],cursor:['上一筆事件序號','number']
};
const actions=links ? [
  ['建立短網址','links',['url','ttl']],
  ['撤銷短網址','links/:code/revoke',['code']]
]:[
  ['註冊會員','members',['email']],['建立庫存批次','lots',['lot','qty']],
  ['預留庫存','holds',['member','lot','qty']],['查詢可用量','lots/:lot',['lot'],'GET'],
  ['查詢預留','holds/:id',['id'],'GET'],['確認出庫','holds/:id/confirm',['id']],
  ['釋放預留','holds/:id/release',['id']],['讀取事件','events/:cursor',['cursor'],'GET']
];
let previous;
function resetRetry(){previous=undefined; el("retry").disabled=true;}
el("action").addEventListener("change",resetRetry);
el("fields").addEventListener("input",resetRetry);
const values={ttl:86400,cursor:0};
const selected=()=>actions[Number(el('action').value)];
function render(){
  el('fields').replaceChildren(...selected()[2].map(name=>{
    const [label,type]=fields[name], node=document.createElement('label'),input=document.createElement('input');
    node.textContent=label;
    Object.assign(input,{type,name,required:true,value:values[name]??'',autocomplete:'off'});
    if(type==='number') input.min=name==='cursor'?0:1;
    node.append(input);
    return node;
  }));
}
actions.forEach(([name],i)=>el('action').add(new Option(name,i)));
el('action').onchange=render;
render();
const form=document.querySelector('form');
async function execute(job){
  if(!el('token').value.trim()){el('result').textContent='請先輸入金鑰';return;}
  previous=job;
  el('clear').disabled=true;
  for(const field of form.elements) field.disabled=true;
  el('status').textContent=job.label+' · '+job.key;
  el('result').textContent='處理中';
  try {
    const response=await fetch(job.path,{method:job.method,body:job.body,signal:AbortSignal.timeout(10000),
      headers:{Authorization:'Bearer '+el('token').value.trim(),'Content-Type':'application/json','Idempotency-Key':job.key}});
    const data=await response.json();
    el('status').textContent=job.label+' · HTTP '+response.status+' · '+job.key;
    el('result').textContent=JSON.stringify(data,null,2);
    if(response.ok) for(const name of ['member','lot','id','code']) if(data[name]) values[name]=data[name];
  } catch {el('result').textContent='結果未知，請重送同一請求確認。';}
  finally {el('clear').disabled=false; for(const field of form.elements) field.disabled=false;}
}
form.onsubmit=e=>{
  e.preventDefault();
  const [label,route,names,method='POST']=selected();
  let path='/v1/'+route;
  const body={};
  for(const name of names){
    const field=form.elements.namedItem(name);
    if(path.includes(':'+name)){
      if(!/^[\w-]+$/.test(field.value)){el('result').textContent='代號格式錯誤';return;}
      path=path.replace(':'+name,field.value);
    } else body[name]=field.type==='number'?field.valueAsNumber:field.value;
  }
  execute({label,path,method,body:method==='POST'?JSON.stringify(body):undefined,key:crypto.randomUUID()});
};
el('retry').onclick=()=>execute(previous);
el('clear').onclick=()=>{el('token').value='';location.reload();};
fetch('/ready').then(r=>{el('health').textContent=r.ok?'● 服務就緒':'服務尚未就緒';})
  .catch(()=>{el('health').textContent='連線失敗';});
