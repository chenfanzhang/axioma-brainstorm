'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync,writeFileSync,existsSync,mkdtempSync,rmSync}=require('node:fs');
const {execFileSync}=require('node:child_process');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const {tmpdir}=require('node:os');
const cwd=path.resolve(__dirname,'..');
const chrome=[process.env.CHROME,'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome','/usr/bin/chromium','/usr/bin/chromium-browser'].find(v=>v&&existsSync(v));
const simulated=String.raw`
import json,time,tempfile,uuid
from pathlib import Path
import brainstorm,demo
demo.DELAY_SECONDS=0
def fail(*a,**k):raise RuntimeError('no real integrations')
brainstorm.binary=fail
with tempfile.TemporaryDirectory() as local:
 rooms=brainstorm.Rooms(Path(local),demo=True)
 rid=rooms.state()['room']
 ids=[rooms.create('Same title · 重名测试') for _ in range(4)]
 states={'init':rooms.state(rid),'four':rooms.state(ids[2]),'five':rooms.state(ids[3])}
 for language in ('en','zh'):
  topic=ids[0 if language=='en' else 1]
  st=rooms.change(dict(action='send',key=str(uuid.uuid4()),room=topic,body='Trial?',language=language))
  end=time.monotonic()+3
  while st['busy'] and time.monotonic()<end:
   time.sleep(.01)
   st=rooms.state(topic)
  assert st['floor']['outcome']=='resolved' and st['floor']['calls']==6
  states[language]=st
 rooms.db.close()
 print(json.dumps(states))
`;
const home=mkdtempSync(path.join(tmpdir(),'public-check-'));
let states;
try {
 states=JSON.parse(execFileSync('python3',['-E','-s','-B','-c',simulated],{cwd,encoding:'utf8',env:{PATH:process.env.PATH,HOME:home,TMPDIR:home}}));
}finally{rmSync(home,{recursive:true,force:true})}
function fixture(states){
 history.replaceState=()=>{};
 window.sample=states;
 window.sent=[];
 window.caseMode='';
 window.fetch=async(url,init)=>{
  const req=JSON.parse(init.body);
  sent.push(req);
  if(caseMode==='expired')return {ok:false,status:403,json:async()=>{throw Error('bad json')}};
  if(caseMode==='offline')throw TypeError('Failed to fetch');
  let body=req.action==='send'?sample[req.language]:
    Object.values(sample).find(d=>d.room===req.room)||sample.init;
  return {ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(body))}
 }
}
async function browserChecks(lang,width) {
 const tick=()=>new Promise(r=>setTimeout(r,30));
 const check=(flag,name)=>{if(!flag)throw Error(name)};
 const click=async id=>{(typeof id==='string'?$(id):id).click();await tick()};
 const fill=text=>{$('body').value=text;$('body').dispatchEvent(new Event('input'))};
 const fit=()=>{
  const coords=e=>e.getBoundingClientRect();
  const header=document.querySelector('header');
  for(const item of header.children){
   if(item.hidden)continue;
   const rect=coords(item);
   check(rect.left>=-1&&rect.right<=width+1,'header '+item.id+' overspills');
  }
  check(header.scrollWidth<=header.clientWidth+1,'header scroll');
  check($('title').querySelector('.topicNumber').offsetWidth<=$('title').offsetWidth,'number clipped');
  const actions=document.querySelector('.actions');
  check(actions.scrollWidth<=actions.clientWidth+1,'actions scroll');
  check($('post').getBoundingClientRect().right<=width,'post clipped');
 };
 try{
  await tick();
  const zh=lang==='zh';
  if(language!==lang)await click('language');
  check(language===lang,'language mismatch');
  check(data.demo && $('title').textContent==='#001 '+t('defaultRoom'),'localized default');
  check(document.title==='Brainstorm-001','anonymous title');
  check(!$('demoBadge').hidden,'demo indicator');
  fit();
  await click(document.querySelector('.suggest'));
  await click('post');
  check($('modal').open && $('heading').textContent===t('demoTitle'),'demo dialog');
  await click('confirm');
  check($('feed').textContent.includes(zh?'十位':'ten testers'),'actual scripted reply');
  check(sent.filter(x=>x.action==='send').length===1,'one demo send');
  fit();
  const switchRoom=async(num)=>{
   if(width<741)await click('menu');
   const b=[...$('titles').children].find(item=>item.textContent.startsWith('#00'+num+' '));
   check(b&&b.offsetWidth>0,'room selectable');
   await click(b);
   check($('title').textContent==='#00'+num+' Same title · 重名测试','active topic number');
   check($('titles').querySelector('[aria-current=page]').textContent===$('title').textContent,'active topic label');
   check(document.title==='Brainstorm-00'+num,'anonymous tab');
   fit()
  };
  await switchRoom(4);fill('draft four');
  await switchRoom(5);check(!$('body').value,'draft not leaked');
  fill('draft five');await switchRoom(4);
  check($('body').value==='draft four','draft restored');
  const sitting=sample.four;
  sitting.demo=false;sitting.mcpEnabled=true;sitting.seats.claude.bridge='joined';
  show(structuredClone(sitting));
  fill('@Claude hello');
  let count=sent.length;
  await click('post');
  const prompt=$('content').querySelector('.resume textarea')?.value||'';
  check($('modal').open&&prompt.includes('WAIT_AGAIN')&&prompt.includes('IDLE')&&
   prompt.includes('FINISHED')&&prompt.includes('brainstorm_wait({"resume":true})')&&
   prompt.includes('brainstorm_wait({})'),'one meeting resume prompt');
  check($('body').value==='@Claude hello'&&sent.length===count,'idle seat blocks send');
  await click('dismiss');
  sitting.seats.claude.bridge='waiting'; show(structuredClone(sitting));
  await click('post'); check($('modal').open,'first manual approval');
  sitting.seats.claude.bridge='joined';show(structuredClone(sitting));
  await click('confirm');
  check($('modal').open&&!$('modalError').hidden&&sent.length===count,'became idle before confirmation');
  await click('dismiss');
  sitting.seats.claude.bridge='waiting';show(structuredClone(sitting));
  await click('post');caseMode='offline';await click('confirm');
  check(!$('dialogConnection').hidden&&$('confirm').inert,'dialog blocked offline');
  check(!$('pageConnection').hidden&&$('post').disabled,'page offline');
  check(document.title===t('reconnect')&&$('pageConnection').textContent===t('restart'),'localized loss');
  check(sent.length===count+1,'exactly one attempt');
  await click('dismiss');
  await click('language');
  check($('pageConnection').textContent===t('restart')&&document.title===t('reconnect'),'localized while offline');
  await click('language');await click('post');
  check($('body').value==='@Claude hello'&&sent.length===count+1,'draft held during outage');
  caseMode='';await load(sitting.room);
  check($('pageConnection').hidden&&!$('post').disabled&&document.title==='Brainstorm-004','recovered state');
  check(sent.slice(count+1).every(x=>x.action==='state'),'never replay writes');
  caseMode='expired';await load(sitting.room);
  check($('pageConnection').textContent===t('pageExpired')&&$('post').disabled,'permanent expiry');
  count=sent.length;caseMode='';await click('post');await load(sitting.room);
  check(sent.length===count&&$('post').disabled,'expired stays disabled');
  parent.document.body.dataset.result='ok'
 }catch(e){parent.document.body.dataset.result='fail '+e.message}
}
for(const width of [1180,411,320])for(const lang of ['zh','en']){
 test(lang+' · '+width,{skip:chrome?false:'Set CHROME to local Chromium'},()=>{
  const dir=mkdtempSync(path.join(tmpdir(),'community-room-'));
  try{
   const read=file=>readFileSync(path.join(cwd,file),'utf8');
   const page=read('index.html').replace('<link href="/ui.css" rel="stylesheet">',()=>'<style>'+read('ui.css')+'</style>')
    .replace('<script src="/ui.js" defer></script>','')
    .replace('<script src="/i18n.js" defer></script>','')
    .replace('</body>',()=>'<script>('+fixture.toString()+')('+JSON.stringify(states)+');</script><script>'+read('i18n.js')+'</script><script>'+read('ui.js')+'</script><script>('+browserChecks.toString()+')('+JSON.stringify(lang)+','+width+')</script></body>');
   const file=path.join(dir,'mock.html');
   const source=page.replaceAll('&','&amp;').replaceAll('"','&quot;');
   writeFileSync(file,'<!doctype html><body><iframe width="'+width+'" height="750" srcdoc="'+source+'"></iframe></body>');
   const output=execFileSync(chrome,['--headless','--disable-gpu','--no-first-run','--disable-background-networking','--disable-component-update','--no-default-browser-check',
     ...(process.platform==='darwin'?['--use-mock-keychain']:[]),
     '--user-data-dir='+dir,'--window-size='+width+',750','--virtual-time-budget=2400','--dump-dom',pathToFileURL(file).href],
     {encoding:'utf8',timeout:32000,maxBuffer:5e6,stdio:['ignore','pipe','ignore']});
   assert.equal(output.match(/<body data-result="([^"]+)"/)?.[1],'ok')
  }finally{rmSync(dir,{recursive:true,force:true})}
 })
}
