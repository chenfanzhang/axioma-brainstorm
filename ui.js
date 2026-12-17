'use strict';
const $=id=>document.getElementById(id);
const key=location.hash.slice(1)||sessionStorage.getItem('token')||'';
sessionStorage.setItem('token',key);
history.replaceState(null,'','/');
const names={get human(){return t('human')},codex:'Codex',claude:'Claude',gemini:'Gemini'};
const badges={human:'Y',codex:'C',claude:'✳',gemini:'✦'};
const agents=['codex','claude','gemini'];
const hostLabels=new Set(['followup','conclusion','needs_input','unresolved']);
const phases=new Set(['waiting','speaking','answered','passed','failed','skipped','stopped']);
const links={invited:'inviteWaiting',joined:'paired',waiting:'listening',expired:'expired'};
const paired=s=>!!s&&!!links[s.bridge];
const roomName=r=>r.title==='First discussion'&&r.id===data?.rooms.at(-1)?.id?t('defaultRoom'):r.title;
const statusLabel=s=>t(s.bridge==='joined'&&!data.busy?'paused':links[s.bridge]||'unpaired');
const brief=a=>agents.slice(agents.indexOf(a)).concat(agents.slice(0,agents.indexOf(a)));
const el=(tag,cls='',text='')=>{const n=document.createElement(tag); n.className=cls;n.textContent=text;return n};
const btn=(txt,cls,act)=>{const b=el('button',cls,txt); b.onclick=act;return b};
const avatar=a=>el('span','avatar '+a,badges[a]);
let data=null,toastTimer,refreshTimer,rev=0,connectionIssue='';
function roomNumber(room){
 return Number.isSafeInteger(room.number)&&room.number>0?String(room.number).padStart(3,'0'):''
}
function labelRoom(node,room){
 const number=roomNumber(room),name=roomName(room);
 node.classList.toggle('numbered',!!number);
 if(number)node.replaceChildren(el('span','topicNumber','#'+number+' '),el('span','topicText',name));
 else node.textContent=name;
 node.title=node.textContent;
}
function paintConnection(){
 const issue=connectionIssue?t(connectionIssue):'';
 for(const id of ['pageConnection','dialogConnection']){
  $(id).hidden=!issue;
  if($(id).textContent!==issue)$(id).textContent=issue
 }
 if(issue)document.title=t('reconnect');
 $('new').disabled=!!issue;
 for(const id of ['repairs','people','content','refreshModels','confirm','halt','skip'])$(id).inert=!!issue;
 mode()
}
function offline(issue,room=data?.room){
 if(connectionIssue==='pageExpired')return;
 connectionIssue=issue;
 ++rev;clearTimeout(refreshTimer);
 paintConnection();
 // A write may already have reached the server. Only refresh the view.
 if(issue!=='pageExpired')refreshTimer=setTimeout(()=>load(room),2800)
}
function toast(s){if(connectionIssue)return;clearTimeout(toastTimer);$('toast').textContent=s;$('toast').hidden=false;toastTimer=setTimeout(()=>$('toast').hidden=true,5200)}
async function api(action,obj={}){
 if(connectionIssue&&action!=='state')throw Error(t(connectionIssue));
 let r,body;
 try{
  r=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Room-Key':key},body:JSON.stringify({action,...obj,language})});
  if(r.status!==403)body=await r.json()
 }catch{
  if(action!=='state')offline('restart');
  throw Error(t('restart'))
 }
 if(r.status===403){offline('pageExpired');throw Error(t('pageExpired'))}
 if(!r.ok)throw Error(body.error||t('reopen'));
 return body
}
function modal(title,ok,action){
 $('heading').textContent=title;$('content').replaceChildren();$('confirm').textContent=ok;$('confirm').disabled=false;$('confirm').hidden=false;$('modalError').hidden=true;
 $('confirm').onclick=async()=>{ $('confirm').disabled=true;
 try{await action();$('modal').close()}catch(e){dialogError(e)}
 finally{$('confirm').disabled=false}};
 $('modal').showModal();return $('content');
}
function dialogError(e){if(connectionIssue)return;$('modalError').textContent=e.message||t('unable');$('modalError').hidden=false}
$('dismiss').onclick=()=>$('modal').close();
function closeRails(){for (const id of ['rail','right'])$(id).classList.remove('open')}
$('close').onclick=closeRails;
$('context').onclick=()=>{closeRails();$('right').classList.add('open');$('right').scrollTop=0;
 if(innerWidth>1080){if(data?.demo){toast(t('demoHint'));return}const b=$('people').querySelector('select:not(:disabled),button:not(:disabled)');if(b)b.focus();else toast(t('tryLater'))}};
$('menu').onclick=()=>{closeRails();$('rail').classList.add('open')};
document.addEventListener('pointerdown',e=>{if(e.target.closest('main'))closeRails()});
$('new').onclick=()=>{
 const title=el('input'); title.placeholder=t('titleHint');title.setAttribute('aria-label',t('titleHint'));title.maxLength=64;
 const box=modal(t('createTitle'),t('create'),async()=>{const result=await api('new',{title:title.value});closeRails();show(result)});
 box.append(el('p','',t('createInfo')),title);
 title.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)$('confirm').click()};title.select()
};
function copyBlock(title,value,short=false){
 const box=el('div','copybox'),top=el('div','between'),field=el('textarea');
 field.readOnly=true;field.value=value;field.rows=short?1:4;field.setAttribute('aria-label',title);
 const copy=btn(t('copy'),'mini',async()=>{
  try{await navigator.clipboard.writeText(value);copy.textContent=t('copied')}
  catch{field.select();copy.textContent=t('manualCopy')}
 });
 top.append(el('b','',title),copy);box.append(top,field);return box;
}
async function copyResume(a){
 try{await navigator.clipboard.writeText(t('resumePrompt'));toast(t('resumeCopied',names[a]))}
 catch{if(data.seats[a].bridge==='joined')bind(a)}
}
let dialogVersion=0;
$('modal').addEventListener('close',()=>{dialogVersion++;$('content').replaceChildren()});
async function bind(a,reconnectNow=false){
 const room=data.room,s=data.seats[a],select=el('select'),id=el('input'),version=++dialogVersion;
 if(data.demo||s.sid||data.busy)return;
 const valid=()=>version===dialogVersion&&$('modal').open&&room===data.room;
 id.placeholder=t('sourcePlaceholder');id.value=s.source||'';id.autocomplete='off';
 id.setAttribute('aria-label',t('sourceLabel'));select.setAttribute('aria-label',t('localSessions'));
 const content=modal(names[a]+' · '+t('source'),t('saveSource'),async()=>{
  const result=await api('bind',{room,agent:a,source:id.value.trim()});
  if(room===data.room)show(result);closeRails()});
 function pairing(invite){
  $('confirm').hidden=true;
  content.replaceChildren(el('b','pairtitle',t('joinTitle',names[a])));
  if(invite){
   content.append(el('p','',t('joinHelp')));
   const setup=el('details','setup');
   setup.append(el('summary','',t('setup')),
     copyBlock(t('config'),invite.config),copyBlock(t('code'),invite.code,true));
   content.append(copyBlock(t('invitation'),invite.instruction),setup);
  }else if(s.bridge==='joined'){
   const resume=el('div','resume');
   resume.append(el('p','',t('resumeHelp')),copyBlock(t('resumeTitle'),t('resumePrompt')));
   content.append(resume);
  }else{
   content.append(el('p','',s.bridge==='expired'?t('expiredHelp'):
    s.bridge==='invited'?t('inviteHelp'):t('listenHelp')));
  }
  const status=el('div','bridgeStatus',statusLabel(data.seats[a]));
  status.dataset.agent=a;
  const revoke=btn(t('revoke'),'revoke',async()=>{
    revoke.disabled=true;
    try{const d=await api('revoke',{agent:a,room});if(valid()){$('modal').close();show(d)}}
    catch(e){if(valid())dialogError(e)}finally{revoke.disabled=false}
  });
  const tail=el('div','between connect');tail.append(status,revoke);content.append(tail);
  if(!data.mcpEnabled)content.append(el('p','',t('mcpOff')));
  if(data.mcpEnabled&&!invite){
   const reconnect=btn(s.bridge==='expired'?t('repair'):t('issue'),'add invite',()=>issue(reconnect));content.append(reconnect);
   if(reconnectNow&&s.bridge==='expired')issue(reconnect)
  }
 }
 if(paired(s))return pairing();
 async function issue(trigger){
   if(!valid()||data.busy)return;
   if(['joined','waiting'].includes(data.seats[a].bridge)&&!window.confirm(t('replacePair')))return;
   trigger.disabled=true;$('confirm').disabled=true;$('modalError').hidden=true;
   try{
    const ticket=await api('invite',{room,agent:a});
    if(valid())pairing(ticket);
    if(room===data.room)load(room)
   }catch(e){if(valid()){dialogError(e);trigger.disabled=false;$('confirm').disabled=false}}
 }
 const invite=btn(t('invite'),'add invite',()=>issue(invite));
 const sep=el('div','subhead',t('branch'));
 if(data.mcpEnabled)content.append(el('b','pairtitle',t('mcp')),el('p','',t('mcpHelp')),invite);
 content.append(sep,el('p','',t('branchHelp')+(a==='gemini'?t('agyOnly'):'')));
 select.add(new Option(t('loading'),''));select.disabled=true;
 content.append(select,id,el('small','',t('branchPrivacy')));
 try{
  const {items}=await api('sources',{agent:a});if(!valid()||!select.isConnected)return;
  select.replaceChildren(new Option(t('fresh'),''));
  for(const row of items)select.add(new Option(row.label,row.id));
  select.value=s.source||'';select.disabled=false;select.onchange=()=>id.value=select.value;
  if(!items.length)content.append(el('p','',t('noSessions')))
 }catch(e){select.replaceChildren(new Option(t('cannotList'),''))}
}
function person(a,s){
 const row=el('div','person'),col=el('div');row.append(avatar(a),col);
 const desc=!s?t('user'):data.demo?t('demoParticipant'):paired(s)?statusLabel(s):!s.available?t('missing'):
  s.sid?t('resumed')+' · '+s.sid.slice(0,8):s.source?t('branchPending')+' · '+s.source.slice(0,8):t('newSession');
 col.append(el('b','',names[a]),el('small','',desc));
 if(s&&!s.sid&&!data.demo){
  const expired=s.bridge==='expired';
  const b=btn(expired?t('repair'):paired(s)?t('manage'):s.source?t('change'):t('choose'),expired?'needsPair':'',()=>bind(a,expired));
  b.disabled=!!data.busy;b.setAttribute('aria-label',names[a]+' · '+b.textContent+' · '+t('source'));row.append(b)
 }
 return row;
}
const catalogs={},fetching=new Set();
// Launch local client catalog queries only after the user asks for them.
let modelDiscoveryEnabled=false,savingModel=false;
function optionName(a,id){
 const row=catalogs[a]?.options?.find(o=>o.id===id);
 return row?.label||id;
}
function modelBadge(msg){
 if(data.demo)return t('demoReply');
 if(msg.model_source==='external')return t('external');
 if(!msg.model_id)return msg.model_source?t('unconfirmed'):t('unrecorded');
 const label=msg.model_source==='reported'?t('reported'):t('configured');
 return label+' · '+msg.model_id;
}
function shortChoice(a,s){
 if(paired(s))return t('external');
 return s.model?t('selected')+' · '+optionName(a,s.model):t('auto');
}
function fillModel(a){
 const box=$('model-'+a);
 if(!box||!data||data.demo)return;
 const s=data.seats[a],cat=catalogs[a],id=s.model||'',live=paired(s);
 const menu=el('select','modelInput');
 menu.setAttribute('aria-label',names[a]+' '+t('model'));
 menu.dataset.agent=a;
 menu.add(new Option(live?t('external'):t('auto'),''));
 if(!live){
  const list=cat?.options||[];
  if(id&&!list.some(o=>o.id===id)){
   const saved=new Option(id+(list.length?' · '+t('unlisted'):''),id);saved.disabled=true;menu.add(saved)
  }
  for(const o of list){const item=new Option(o.label,o.id);item.title=o.id;menu.add(item)}
  menu.value=id;
 }
 menu.disabled=!!data.busy||savingModel||live||(!cat?.options?.length&&!id);
 menu.title=live?t('useClient'):id||t('useAuto');
 menu.onchange=()=>setModel(a,menu.value);
 box.replaceChildren(menu);
 const helper=el('small','modelHint');
 if(live)helper.textContent=t('useClient');
 else if(fetching.has(a))helper.textContent=t('listBusy');
 else if(cat?.error){helper.classList.add('error');helper.textContent=t('listError');helper.title=cat.error}
 else if(s.last_model){
  helper.textContent=(s.last_source==='reported'?t('lastReported')+' · ':t('lastConfigured')+' · ')+s.last_model;
  helper.title=t('usedModel')
 }else if(id)helper.textContent=t('nextModel')+' · '+id;
 else if(cat?.default){
  helper.textContent=(a==='gemini'?t('preferred')+' · ':t('catalogDefault')+' · ')+optionName(a,cat.default);
  helper.title=t('catalogTip',cat.default)
 }else helper.textContent=t(modelDiscoveryEnabled?'afterReply':'loadHint');
 box.append(helper);
}
let standbyTimer;
function renderPeople(){
 if(!data)return;
 $('demoBadge').hidden=!data.demo;
 $('demoBadge').title=t('demoHint');
 $('context').textContent=t(data.demo?'members':'models');
 document.querySelector('footer div').textContent=t(data.demo?'demoLocal':'local');
 $('refreshModels').hidden=!!data.demo;
 $('refreshModels').textContent=t(modelDiscoveryEnabled?'refresh':'loadModels');
 $('refreshModels').disabled=fetching.size>0||agents.every(a=>paired(data.seats[a]));
 $('refreshModels').title=t('loadHelp');
 $('blurb').textContent=t(data.demo?'demoCaption':'modelHint');
 clearTimeout(standbyTimer);
 const alerts=data.demo?[]:agents.filter(a=>!data.seats[a].sid&&['expired','invited'].includes(data.seats[a].bridge));
 $('repairs').hidden=!alerts.length||!!data.busy;
 $('repairs').replaceChildren(...alerts.map(a=>{
  const expired=data.seats[a].bridge==='expired',row=el('div','repair');
  const text=expired?t('disconnected'):t('waitingForJoin');
  row.append(el('span','',names[a]+' '+text),btn(expired?t('repair'):t('checkPair'),'mini',()=>bind(a,expired)));
  return row
 }));
 // Leave a grace period for the client to resume waiting after its reply.
 const paused=data.demo||!data.mcpEnabled?[]:agents.filter(a=>data.seats[a].bridge==='joined');
 if(!data.busy&&paused.length)standbyTimer=setTimeout(()=>{
  for(const a of paused){
   const row=el('div','repair');
   row.append(el('span','',names[a]+' '+t('resumeHint')),btn(t('resumeCopy'),'mini',()=>copyResume(a)));
   $('repairs').append(row)
  }
  $('repairs').hidden=false
 },6000);
 const people=[person('human')];
 for(const a of agents){
  const item=el('div','member'),box=el('div','modelBox');
  box.hidden=!!data.demo;box.id='model-'+a;item.append(person(a,data.seats[a]),box);people.push(item)
 }
 $('people').replaceChildren(...people);
 for(const a of agents)fillModel(a)
}
async function fetchModels(a,refresh=false){
 if(!modelDiscoveryEnabled||data?.demo||fetching.has(a)||(!refresh&&catalogs[a])||paired(data.seats[a]))return;
 fetching.add(a);$('refreshModels').disabled=true;fillModel(a);
 try{catalogs[a]=await api('models',{agent:a,refresh})}
 catch(e){catalogs[a]={error:e.message}}
 finally{fetching.delete(a);$('refreshModels').disabled=fetching.size>0||agents.every(k=>paired(data.seats[k]));fillModel(a)}
}
$('refreshModels').onclick=()=>{
 if(!data||data.demo)return;
 modelDiscoveryEnabled=true;
 $('refreshModels').textContent=t('refresh');
 for(const a of agents)fetchModels(a,true)
};
async function setModel(a,model){
 if(!data||data.demo||savingModel||data.busy)return;
 const room=data.room;
 savingModel=true;for(const key of agents)fillModel(key);mode();
 try{
  const next=await api('choose_model',{room,agent:a,model});
  if(data.room===room){show(next);toast(names[a]+' · '+(model?optionName(a,model):t('auto'))+' · '+t('saved'))}
 }catch(e){toast(e.message)}
 finally{savingModel=false;for(const key of agents)fillModel(key);mode()}
}

function paintFloor(f,busy){
 const free=f?.mode==='free',visible=!!f&&!!(busy||free||f.summary||f.order?.length);
 $('floor').hidden=!visible;
 $('skip').hidden=!busy||!f?.active;
 $('halt').hidden=!busy;
 const otherLanguage=f?.language&&f.language!==language;
 const current=otherLanguage?(f.active?names[f.active]+' · '+t(f.phase==='chair'?'assessment':'speaking'):t('inProgress')):busy;
 $('status').textContent=busy?current+'…':'';
 if(!visible)return;
 $('floor').className='floor'+(free?' free':'')+(busy?' running':'');
 const progress=$('progress'),question=$('focus'),queue=$('queue');
 progress.hidden=!free;question.hidden=!free||!f.focus||!busy;
 queue.hidden=!busy&&free;
 if(free){
  const stage=busy?t(f.phase==='chair'?'assessment':f.phase||'free'):t('previous');
  $('phase').textContent=stage+' · '+t('chairs',names[f.chair]);
  const summary=f.language&&f.language!==language?'':(f.summary||'').split(' · ')[0];
  $('summary').textContent=busy?t('inProgress'):(summary||t(f.outcome||'blocked'));
  const count=Number(f.cycle)||1,limit=Number(f.limit)||5;
  const progressText=el('span','',t('round',count,limit));
  const dots=el('span','steps');
  for(let i=1;i<=Math.min(limit,10);i++)dots.append(el('i',i<count?'complete':i===count?'now':''));
  progress.replaceChildren(progressText,dots,el('span','',t('requests',Number(f.calls)||0)));
  question.textContent=f.focus?t('followup')+' · '+f.focus:'';
  question.title=f.focus||'';
  question.onclick=()=>{
   const latest=$('feed').querySelectorAll('.followup');
   if(latest.length)latest[latest.length-1].scrollIntoView({block:'center'});
   else toast(f.focus)
  };
 }else{
  $('phase').textContent=busy?(f.phase==='review'?t('reviewOrder'):t('order')):
   (f.phase==='review'?t('lastReview'):t('lastRound'));
  $('summary').textContent=otherLanguage?'':busy?f.summary||'':(f.summary||'').replace(/^本轮/,'上轮');
 }
 const steps=(f.order||[]).map(a=>{
  const state=f.active===a?'speaking':f.results?.[a]||(busy?'waiting':'');
  const slot=el('div','slot '+(phases.has(state)?state:''));
  slot.append(avatar(a),el('b','',names[a]),el('small','',phases.has(state)?t(state):''));
  return slot;
 });
 queue.replaceChildren(...steps);
 if(!steps.length)queue.hidden=true;
}
const drafts=new Map();
let commentFor=null;
function show(next,repaint=false){
 if(connectionIssue&&!repaint)return;
 ++rev;clearTimeout(refreshTimer);
 const changed=next.room!==data?.room;
 const feed=$('feed'),atBottom=feed.scrollHeight-feed.scrollTop-feed.clientHeight<90;
 if(changed){
  if(data)drafts.set(data.room,{body:$('body').value,who:$('who').value,first:$('first').value,chair:$('chair').value,commentFor});
  const draft=drafts.get(next.room);
  commentFor=draft?.commentFor??null;
  $('body').value=draft?.body||'';$('who').value=draft?.who||'free';$('first').value=draft?.first||'codex';
  $('chair').value=draft?.chair||(next.busy&&next.floor?.mode==='free'?next.floor.chair:'codex')
 }
 const seatChange=repaint||changed||JSON.stringify(next.seats)!==JSON.stringify(data?.seats)||!!next.busy!==!!data?.busy;
 const redraw=repaint||changed||next.msgs.length!==data?.msgs.length||!!next.busy!==!!data?.busy||
  agents.some(a=>next.seats[a].err!==data?.seats[a].err);
 const topics=repaint||changed||JSON.stringify(next.rooms)!==JSON.stringify(data?.rooms);
 data=next;const {room,rooms,busy,msgs,seats}=data;
 sessionStorage.setItem('room',room);
 const current=rooms.find(r=>r.id===room),number=roomNumber(current);
 document.title=number?'Brainstorm-'+number:'Axioma Brainstorm';
 if(topics){
  labelRoom($('title'),current);
  $('titles').replaceChildren(...rooms.map(r=>{
   const item=btn('','topic '+(r.id===room?'active':''),()=>{closeRails();load(r.id)});
   labelRoom(item,r);
   if(r.id===room)item.setAttribute('aria-current','page');
   return item
  }))
 }
 paintFloor(data.floor,busy);
 mode();
 if(seatChange){renderPeople();if(modelDiscoveryEnabled)for(const a of agents)fetchModels(a)}
 const line=$('content').querySelector('.bridgeStatus');
 if(line){
  const seat=seats[line.dataset.agent],resume=$('content').querySelector('.resume');
  line.textContent=statusLabel(seat);
  if(resume)resume.hidden=!!busy||seat.bridge!=='joined'
 }
 if(redraw){
  feed.replaceChildren();
  if(!msgs.length){
   const intro=el('div','empty');
   const group=el('div','group');group.append(...['human',...agents].map(avatar));
   intro.append(group,el('h2','',t('intro')),el('p','',t(data.demo?'demoLead':'lead')));
   const card=btn('','suggest',()=>{$('body').value=t('example');$('who').value='free';mode();$('body').focus()});
   card.append(el('b','suggestLabel',t(data.demo?'demoSample':'sample')),el('span','',t('example')));
   intro.append(card);
   if(!data.demo)intro.append(el('p','privacy',t('privacy')));
   feed.append(intro)
  }
  const pins=[];
  for (const msg of msgs){
   const host=hostLabels.has(msg.phase)?t(msg.phase):'',note=msg.phase==='note';
   const row=el('article','msg'+(note?' note':'')+(host?' chairCard '+msg.phase:'')),col=el('div'),meta=el('div','meta');
   const stamp=new Date(msg.ts*1000).toLocaleString(language==='zh'?'zh-CN':'en-GB',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
   const tag={note:'noteLabel',free:'free',review:'reviewLabel',debate:'replyLabel'}[msg.phase];
   const label=tag?' · '+t(tag):msg.speaker==='human'&&names[msg.phase]?' → '+names[msg.phase]:'';
   if(host)meta.append(el('span','chairLabel',host));
   meta.append(el('b','',names[msg.speaker]+label),el('small','',stamp));
   if(msg.speaker!=='human'){
    const badge=el('small','modelBadge',modelBadge(msg));
    badge.title=data.demo?t('demoHint'):msg.model_source==='external'?t('externalTip'):(msg.requested_model?t('selected')+' '+msg.requested_model:t('autoTip'))+
      (msg.model_source==='configured'?t('configTip'):msg.model_source==='reported'?t('reportTip'):t('unconfirmed'));
    meta.append(badge)
   }
   col.append(meta,el('p','',msg.body));
   if(msg.phase==='conclusion')col.append(el('small','decisionHint',t('decisionHint')));
   row.append(avatar(msg.speaker),col);feed.append(row);
   if(note)pins.push(el('p','',msg.body))
  }
  $('pins').replaceChildren(...(pins.length?pins:[el('small','',t('emptyPins'))]));
  for(const [a,s] of Object.entries(seats))if(s.err&&!busy)feed.append(el('p','warning',names[a]+' · '+s.err));
  if(!msgs.length)feed.scrollTop=0;
  else if(changed||atBottom)feed.scrollTop=feed.scrollHeight;
 }
 if(connectionIssue)offline(connectionIssue,room);
 else if(busy||agents.some(a=>paired(seats[a])))refreshTimer=setTimeout(()=>load(room),busy?700:2500)
}
async function load(room){
 if(connectionIssue==='pageExpired')return;
 clearTimeout(refreshTimer);const id=++rev;
 let next;
 try{next=await api('state',{room})}
 catch(e){
  if(rev!==id)return;
  if(room&&/找不到|not found|unknown room/i.test(e.message))return load(null);
  offline('restart',room);return
 }
 if(rev!==id)return;
 if(connectionIssue){connectionIssue='';paintConnection()}
 show(next)
}
function target(){
 const body=$('body').value.trim(),m=body.match(/^[@＠](codex|claude|gemini|all|全员)(?=[\s,，:：]|$)/i);
 if(data?.busy||commentFor!==null)return {body,who:'interject'};
 if($('who').value==='note')return {body,who:'note'};
 return {body:m?body.slice(m[0].length).replace(/^[\s,，:：]+/,''):body,who:m?(m[1]==='全员'?'all':m[1].toLowerCase()):$('who').value};
}
function mode(){
 const {who}=target(),busy=!!data?.busy;
 const group=who==='all'||who==='cross',free=who==='free',comment=who==='interject';
 $('who').hidden=comment;
 $('body').closest('.compose').classList.toggle('speaking',comment);
 $('first').hidden=!group;$('chair').hidden=!free;
 $('continue').hidden=busy||!data?.msgs.length||!!$('body').value.trim()||!free;
 $('mode').textContent=comment?t(busy?'comment':'lateComment'):free?t(data?.demo?'demoHint':'freeHint'):who==='note'?t('noteHint'):group?
  brief($('first').value).map(a=>names[a]).join(' → ')+(who==='cross'?' · '+t('reviewLabel'):''):t('solo',names[who]);
 $('notice').textContent=comment?t('newline'):t('public');
 $('post').textContent=who==='note'?t('save'):free?t(data?.demo?'demoGo':'start')+' ↑':t('send');
 $('post').disabled=!!connectionIssue||!data||pendingSend||savingModel||comment&&(!data.floor?.discussion||!target().body);
 $('post').title=comment?t('commentTip'):'';
 $('body').placeholder=t(comment?'commentPrompt':free?'freePrompt':who==='note'?'notePrompt':'prompt');
}
let pendingSend=false;
$('who').onchange=mode;$('first').onchange=mode;$('chair').onchange=mode;
$('body').oninput=()=>{
 // Keep an in-progress message a comment if the chair finishes while typing.
 if(!$('body').value.trim())commentFor=null;
 else if(data?.busy)commentFor=data.floor.discussion;
 mode()
};
$('continue').onclick=()=>{
 if(!data||data.busy||$('body').value.trim())return;
 $('who').value='free';
 $('body').value=t('continuePrompt');
 mode();$('body').focus()
};
for(const [id,action] of [['halt','stop'],['skip','skip']]){
 $(id).onclick=async()=>{
  if(!data?.busy||$(id).disabled)return;
  const room=data.room,turn=data.floor?.turn,discussion=data.floor?.discussion;
  $(id).disabled=true;
  try{const result=await api(action,{room,turn,discussion});if(data.room===room)show(result)}
  catch(e){toast(e.message);if(data.room===room)load(room)}
  finally{$(id).disabled=false}
 }
}
$('post').onclick=async()=>{
 if(!data||pendingSend||$('post').disabled)return;
 const {who,body}=target(),room=data.room,first=$('first').value,raw=$('body').value;
 if(!body){$('body').focus();return}
 const comment=who==='interject',action=comment?'interject':'send';
 const chair=$('chair').value,free=who==='free';
 const targets=who==='note'||comment?[]:free?brief(chair):names[who]?[who]:brief(first);
 const unavailable=()=>targets.find(a=>['expired','invited','joined'].includes(data.seats[a].bridge));
 if(!data.busy){
  const reconnect=unavailable();
  if(reconnect){bind(reconnect);return}
 }
 const obj={body,room,key:crypto.randomUUID()};
 if(comment)obj.discussion=commentFor??data.floor?.discussion;
 else Object.assign(obj,{who,chair,first:free?chair:first});
 const sent=async()=>{
  if(pendingSend)return;
  const offlineAgent=unavailable();
  if(offlineAgent)throw Error(t('offlineReminder',names[offlineAgent]));
  pendingSend=true;mode();
  try{
   const result=await api(action,obj);
   if(data.room===room){
    if($('body').value===raw){$('body').value='';$('who').value='free';commentFor=null}
    show(result);$('feed').scrollTop=$('feed').scrollHeight;
    if(comment){
     $('body').focus({preventScroll:true});
     if(!result.busy)toast(t('sentLate'))
    }
   }else if(drafts.get(room)?.body===raw)drafts.delete(room);
  }finally{pendingSend=false;mode()}
 };
 if(comment){
  try{await sent()}catch(e){toast(e.message);if(data.room===room)load(room)}
  return
 }
 const firstFree=free&&!data.msgs.some(m=>m.speaker==='human'&&m.phase==='free');
 const firstManual=!free&&who!=='note'&&targets.some(a=>(!data.seats[a].sid&&!paired(data.seats[a]))||!data.msgs.some(m=>m.speaker===a));
 if(firstFree||firstManual){
  const box=modal(t(data.demo?'demoTitle':free?'confirmFree':'confirmOnce'),t(data.demo?'demoGo':'start'),sent);
  if(data.demo){
   box.append(el('p','freeInfo',t('demoCaption')));
   return
  }
  if(free)box.append(el('p','freeInfo',t('chairInfo',names[chair])));
  box.append(el('p','',t('confirmPrivacy')));
  for(const a of targets)box.append(person(a,data.seats[a]),el('small','pickSummary',shortChoice(a,data.seats[a])));
  for(const b of box.querySelectorAll('button'))b.remove();
  if(targets.some(a=>paired(data.seats[a])))box.append(el('p','',t('waitReminder')));
  box.append(el('p','',t('adjustSources')))
 }else try{await sent()}catch(e){toast(e.message)}
};
$('body').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();$('post').click()}};
$('language').onclick=()=>{
 language=language==='en'?'zh':'en';
 try{localStorage.setItem('brainstorm.language',language)}catch{}
 localizePage();
 if(data)show(data,true);
 else mode();
 if(connectionIssue)paintConnection()
};
localizePage();
mode();load(sessionStorage.getItem('room'));
