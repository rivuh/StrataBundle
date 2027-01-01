/* Connects the page to the agent: live events in, actions out. */
'use strict';
let cfg=null,sess=null,seq=0,nodes={},running=null,lastTok=0;
const api=async(name,body)=>{
  const r=await fetch('/api/'+name,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{}).catch(()=>{throw new Error('StrataBundle is not running. Start it again with its start file.')});
  const j=await r.json();if(!r.ok)throw new Error(j.error||'That did not work.');return j};
let toastT;const toast=t=>{$('toast').textContent=t;$('toast').hidden=false;clearTimeout(toastT);toastT=setTimeout(()=>$('toast').hidden=true,6000)};
const go=(name,body={})=>api(name,body).catch(e=>{toast(e.message)});
const btn=(t,f,c)=>{const b=el('button',c,t);b.type='button';b.onclick=f;return b};
const K=n=>(n/1000).toFixed(1)+'K',GB=n=>(n/2**30).toFixed(1);

/* chat */
const stick=()=>{if(follow)$('log').scrollTop=1e7};
$('log').onscroll=()=>{const l=$('log');follow=l.scrollHeight-l.scrollTop-l.clientHeight<60};
$('log').addEventListener('animationend',e=>{if(e.target.matches('.step,.ask'))e.target.style.animation='none'}); // moving a panel must not replay it
const diff=rows=>{const d=el('div','diff');for(const[s,x]of rows)d.append(el('div',{'+':'a','-':'d','@':'g'}[s]||'',s=='@'?'':s+x));return d};
const LONG=['Read','List','Find','Fetch','Search','Browse'];   // long results of these start collapsed
function build(it){
  let n;
  if(it.kind=='me'){n=el('div','me',it.text);for(const u of it.images||[]){const i=el('img');i.src=u;i.alt='Attached picture';n.append(i)}}
  else if(it.kind=='say'){n=el('div','say');n.classList.toggle('cur',it.status=='busy');n.innerHTML=MD.render(it.text)} // MD escapes everything first
  else if(it.kind=='note')n=el('div','note'+(it.bad?' bad':''),it.text);
  else if(it.kind=='plan'){n=el('div','ask');const d=el('div');n.append(el('p','','Start this plan?'),d);d.append(btn('Approve and start',async()=>{n.remove();await go('mode',{mode:'ask'});await go('send',{sid:sess.id,text:'The plan is approved. Carry it out.'})},'go'));
    if(it.old)n.hidden=true}
  else{
    const think=it.kind=='think';n=el('div','step'+(think?' think':''));n.classList.toggle('busy',it.status=='busy');n.classList.toggle('bad',it.status=='failed');
    const h=el('header');h.append(el('b','',think?'Think':it.tool),el('span','',think?'':it.arg),el('i','',{busy:'working',ask:'needs your OK',stopped:'stopped'}[it.status]||it.note||'done'));n.append(h);
    h.onclick=()=>{it.shut=!n.classList.contains('shut');n.classList.toggle('shut',it.shut)};
    if(it.diff)n.append(diff(it.diff));
    const body=think?it.text:it.body;if(body){const p=el('pre','',body);n.append(p);if(it.status=='busy')requestAnimationFrame(()=>p.scrollTop=1e7)}
    const auto=LONG.includes(it.tool)&&it.status=='done'&&(body||'').split('\n').length>12;
    n.classList.toggle('shut',it.shut??auto);
    if(it.status=='ask'){n.classList.remove('shut');const a=el('div','ask'),d=el('div'),verb={Edit:'Save this edit to ',Write:'Write ',Run:'Run ',Search:'Search the web for ',Fetch:'Read ',Browse:'In the browser: ',Remember:'Remember: '}[it.tool]||it.tool+' ';
      a.append(el('p','',verb+it.arg+(it.outside?' (outside the project folder)':'')+'?'));if(it.preview)a.append(el('pre','',it.preview.map(r=>r[1]).join('\n')));
      const ans=answer=>()=>go('answer',{sid:sess.id,id:it.id,answer});d.append(btn('Allow once',ans('once'),'go'),btn('Always allow this',ans('always')),btn('Deny',ans('no')));a.append(d);n.append(a)}
  }
  return n}
function paintItem(it){const n=build(it),old=nodes[it.id];if(old){n.style.animation='none';old.replaceWith(n)}else{$('log').querySelector('.starts')?.remove();$('log').append(n)}nodes[it.id]=n;stick()}
const dirty=new Set();let raf=0;
const later=it=>{dirty.add(it);raf=raf||requestAnimationFrame(()=>{raf=0;for(const i of dirty)paintItem(i);dirty.clear()})};
function show_session(s){
  sess=s;nodes={};dirty.clear();follow=true;
  const c=el('div','core');c.append(el('canvas'),el('h1','',s.items.length?s.title:'What are we digging into?'));$('log').replaceChildren(c);
  if(!s.items.length){const d=el('div','starts');d.append(el('p','','The model runs on this PC. Describe a task, or start with one of these. It works in the folder shown in Files.'));
    for(const t of['Explain what is in this folder','Write a Python script that finds duplicate files, then test it','Search the web for the latest stable Python version'])d.append(btn(t,()=>send(t)));$('log').append(d)}
  s.items.forEach((it,i)=>{if(it.kind=='plan'&&i<s.items.length-1)it.old=true;paintItem(it)});
  $('out').replaceChildren(el('div','dim','Commands the agent runs show up here.'));for(const it of s.items)if(it.tool=='Run')outItem(it);
  changes(s.changes);busy(s.busy);used(s.used);sessions();$('proj').textContent=s.project;tree()}
/* The open session is kept per tab: a refresh returns to it, opening StrataBundle again starts a new one. */
const stay=sid=>{try{sid?sessionStorage.setItem('sb-session',sid):sessionStorage.removeItem('sb-session')}catch{}},stayed=()=>{try{return sessionStorage.getItem('sb-session')}catch{return null}};
async function open_session(sid){try{const s=await api('session?sid='+sid);seq=s.seq;show_session(s);stay(sid)}catch(e){toast(e.message)}}
async function fresh(){const s=await go('new');if(s){seq=s.seq;show_session(s);stay(null)}}
async function send(text){follow=true;const r=await go('send',{sid:sess.id,text,images:pics});if(r){pics=[];paintPics()}if(r)stay(sess.id);return r}
$('form').onsubmit=async e=>{e.preventDefault();if(sess.busy)return go('stop',{sid:sess.id});const t=$('msg').value.trim();if((t||pics.length)&&await send(t))$('msg').value=''};
/* pictures: paste, drop or pick; shrunk in the page before they are sent */
let pics=[];function paintPics(){$('pics').hidden=!pics.length;$('pics').replaceChildren(...pics.map((u,i)=>{const b=btn('',()=>{pics.splice(i,1);paintPics()},'pic'),m=el('img');m.src=u;m.alt='';b.append(m);b.title='Remove this picture';b.setAttribute('aria-label','Remove picture '+(i+1));return b}))}
async function addPics(files){for(const f of files){if(!f.type.startsWith('image/'))continue;if(pics.length==4){toast('Up to 4 pictures fit in one message.');break}
  try{const b=await createImageBitmap(f),k=Math.min(1,1600/Math.max(b.width,b.height)),c=el('canvas');c.width=Math.max(1,b.width*k);c.height=Math.max(1,b.height*k);const g=c.getContext('2d');g.fillStyle='#fff';g.fillRect(0,0,c.width,c.height);g.drawImage(b,0,0,c.width,c.height);pics.push(c.toDataURL('image/jpeg',.9))}catch{toast('That picture could not be read.')}}paintPics()}
$('addpic').onclick=()=>$('picfile').click();$('picfile').onchange=e=>{addPics([...e.target.files]);e.target.value=''};
$('msg').addEventListener('paste',e=>{const f=[...e.clipboardData.files];if(f.length){e.preventDefault();addPics(f)}});
addEventListener('dragover',e=>e.preventDefault());addEventListener('drop',e=>{e.preventDefault();if(e.dataTransfer?.files.length)addPics([...e.dataTransfer.files])});
$('msg').onkeydown=e=>{if(e.key=='Tab'&&e.shiftKey){e.preventDefault();nextMode()}if(e.key=='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!sess.busy)$('form').requestSubmit()}};
$('fresh').onclick=async()=>{await fresh();show('chat');$('msg').focus()};$('log').addEventListener('click',e=>{if(e.target.matches('.copy-code')){navigator.clipboard.writeText(e.target.closest('.code').querySelector('pre').textContent);e.target.textContent='Copied'}});
function busy(b){sess.busy=b;$('send').textContent=b?'Stop':'Send';status()}
function status(){const w=sess?.items.some(i=>i.status=='ask');$('s-state').textContent=!sess?.busy?(running?'Working in another session':'Ready'):w?'Waiting for you':reading||'Working'}
function used(n){sess.used=n;const max=cfg.maxContext;$('s-ctx').textContent=K(n);$('s-max').textContent=Math.round(max/1024)+'K';$('m-ctx').textContent=`${n.toLocaleString()} of ${max.toLocaleString()} tokens used`;$('m-bar').style.width=Math.min(100,n/max*100)+'%'}
$('compact').onclick=()=>go('compact',{sid:sess.id});

/* sessions */
let all=[];
async function sessions(reload){if(reload)all=await api('sessions').catch(()=>all);
  $('sess').replaceChildren(...all.map(s=>{const li=el('li','sessrow'),b=btn(s.title,()=>open_session(s.id),s.id==sess?.id?'on':'');b.append(el('small','',new Date(s.updated*1000).toLocaleString([],{dateStyle:'medium',timeStyle:'short'})));
    const x=btn('×',async()=>{if(x.textContent=='×'){x.textContent='Delete?';setTimeout(()=>x.textContent='×',3000);return}if(await go('delete',{sid:s.id})&&s.id==sess.id)fresh()},'x');x.title='Delete session';x.setAttribute('aria-label','Delete session '+s.title);b.title=s.title;const h=el('span','clamp',s.title);b.firstChild.replaceWith(h);li.append(b,x);return li}));
  if(!all.length)$('sess').append(el('li','dim','Sessions you start are kept here.'))}

/* files */
async function branch(path,ul){try{const rows=await api(`tree?sid=${sess.id}&path=${encodeURIComponent(path)}`);
  ul.replaceChildren(...rows.map(f=>{const li=el('li'),b=btn(f.name+(f.dir?'/':''),()=>f.dir?toggle():view(f.path,b),f.dir?'dir':'');li.append(b);
    const toggle=()=>{const k=li.querySelector('ul');if(k)k.remove();else{const u=el('ul');li.append(u);branch(f.path,u)}};return li}));if(!rows.length)ul.append(el('li','dim','Empty folder'))}catch(e){ul.replaceChildren(el('li','dim',e.message))}}
function tree(){$('path').value=cfg.project;$('view').hidden=true;branch('.',$('tree'))}
async function view(p,b){try{const f=await api(`file?sid=${sess.id}&path=${encodeURIComponent(p)}`);$('view').textContent=f.text;$('view').hidden=false;$('tree').querySelectorAll('.on').forEach(x=>x.classList.remove('on'));b.classList.add('on')}catch(e){toast(e.message)}}
const moved=async()=>{cfg=(await api('state')).config;if(sess.items.length)toast('New sessions will use this folder.');else await fresh();term_cwd((await api('state')).cwd)};
$('projform').onsubmit=async e=>{e.preventDefault();if(await go('project',{path:$('path').value}))moved()};
$('pick').onclick=async()=>{if(await go('pick'))moved()};

/* changes */
function changes(list){const c=$('chg');c.replaceChildren();if(!list.length)return c.append(el('p','dim','No changes yet. Edits the agent makes are listed here so you can keep or undo each one.'));
  for(const f of list){const s=el('div','step'),h=el('header'),u=btn('Undo',async()=>{const force=u.textContent!='Undo',r=await go('undo',{sid:sess.id,path:f.path,force});if(r&&!r.ok){u.textContent='Undo anyway';toast('This file was changed again after the agent edited it. Undo anyway also discards those later changes.')}else tree()});
    h.append(el('b','',f.new?'New':'Edit'),el('span','',f.name),u,btn('Keep',()=>go('keep',{sid:sess.id,path:f.path}),'go'));u.classList.add('sp');s.append(h,diff(f.diff));c.append(s)}}

/* agent output */
const outs={};function outItem(it){let n=outs[it.id];if(!n?.isConnected){n=outs[it.id]=el('div');n.append(el('div','c','> '+it.arg),el('div'));$('out').append(n)}n.lastChild.textContent=(it.body||'').trimEnd();const p=$('p-output');p.scrollTop=1e7}

/* the user's terminal */
const past=load('cmds')||[];let at=past.length,line=null;
const term_cwd=p=>{$('cwd').textContent=p+' >'};
const term_busy=b=>{$('termstop').hidden=!b;$('termin').placeholder=b?'Input for the running command':'Type a command'};
$('termform').onsubmit=async e=>{e.preventDefault();const v=$('termin').value,free=$('termstop').hidden;if(free&&!v.trim())return;$('termin').value='';
  if(free&&/^(cls|clear)$/i.test(v.trim()))return $('term').replaceChildren();if(free){past.push(v);past.splice(0,past.length-200);save('cmds',past);at=past.length}go('term',{cmd:v})};
$('termin').onkeydown=e=>{const d={ArrowUp:-1,ArrowDown:1}[e.key];if(d){e.preventDefault();at=Math.max(0,Math.min(past.length,at+d));$('termin').value=past[at]||''}
  if(e.ctrlKey&&e.key=='c'&&!getSelection().toString()&&!$('termstop').hidden){e.preventDefault();go('termstop')}};
$('termstop').onclick=()=>go('termstop');$('term').onclick=()=>{if(!getSelection().toString())$('termin').focus()};
function onTerm(m){const t=$('term');if(m.cmd!=null){t.append(el('div','c',m.prompt+' > '+m.cmd));line=el('div');t.append(line);term_busy(true)}
  else if(m.done){if(line&&!line.textContent)line.remove();if(m.code)t.append(el('div','dim','exit code '+m.code));term_busy(false);term_cwd(m.cwd);tree()}
  else{if(!line)t.append(line=el('div'));line.append(m.text);if(line.textContent.length>200000)line.textContent=line.textContent.slice(-150000)}t.scrollTop=1e7}

/* modes, rules, tools, memory, settings */
const modes={ask:['Ask first','Asks before edits and commands'],edits:['Accept edits','Edits freely, asks before commands'],plan:['Plan only','Reads and plans, changes nothing'],auto:['Full auto','Asks only to leave the project folder. Deny rules still apply']};
const nextMode=()=>{const k=Object.keys(modes);go('mode',{mode:k[(k.indexOf(cfg.mode)+1)%4]})};$('mode').onclick=nextMode;
const row=(...n)=>{const d=el('div','rule');d.append(...n);return d},named=(t,s)=>{const x=el('span','',t);if(s)x.append(el('br'),el('small','dim',s));return x};
const about={Read:'Open, list and search files',Edit:'Change or create files',Run:'Run commands',Search:'Search the web in a browser window',Fetch:'Read public web pages',Browse:'Control a browser window',Remember:'Keep facts between sessions'};
const fields={sysPrompt:'system',effort:'effort',temp:'temperature',topP:'top_p',maxTokens:'max_tokens'};
function paint(){
  $('mode').textContent=modes[cfg.mode][0];$('mode').dataset.m=cfg.mode;$('modeHelp').textContent=modes[cfg.mode][1];
  $('rules').replaceChildren(...cfg.rules.map((r,i)=>row(el('b','',r[0]),el('span','',r[1]),btn('Remove',()=>go('rules',{rules:cfg.rules.filter((_,j)=>j!=i)})))));
  $('toolList').replaceChildren(...Object.entries(about).map(([t,d])=>{const on=!cfg.off.includes(t);return row(named(t,d),btn(on?'On':'Off',()=>go('tool',{name:t,on:!on})))}));
  $('mcp').replaceChildren(...cfg.mcp.map(m=>row(named(m.name,m.error||(m.on?m.tools?m.tools+' tools':'Starting':'Off')),btn(m.on?'Turn off':'Turn on',()=>go('mcp',{name:m.name,on:!m.on})),btn('Remove',()=>go('mcp',{name:m.name,remove:true})))));
  $('mem').replaceChildren(...cfg.memory.map((m,i)=>row(el('span','',m),btn('Forget',()=>go('forget',{index:i})))));if(!cfg.memory.length)$('mem').append(el('p','dim','Nothing remembered yet. Ask the agent to remember something.'));
  const s=cfg.settings;for(const[id,k]of Object.entries(fields))if(document.activeElement!=$(id)||$(id).type=='range')$(id).value=s[k];$('showThinking').checked=s.showThinking;
  $('tempOut').textContent=(+s.temperature).toFixed(2);$('topPOut').textContent=(+s.top_p).toFixed(2);$('p-chat').classList.toggle('nothink',!s.showThinking);
  $('ctxNote').textContent=`The model's context is ${cfg.maxContext.toLocaleString()} tokens, shared by the conversation and the answer.`}
for(const[id,k]of Object.entries(fields))$(id).onchange=e=>go('settings',{[k]:e.target.value});
$('temp').oninput=()=>$('tempOut').textContent=(+$('temp').value).toFixed(2);$('topP').oninput=()=>$('topPOut').textContent=(+$('topP').value).toFixed(2);
$('showThinking').onchange=e=>go('settings',{showThinking:e.target.checked});$('resetSettings').onclick=()=>{document.activeElement.blur();go('settings',{reset:true})};
$('addRule').onsubmit=async e=>{e.preventDefault();if(await go('rules',{rules:[...cfg.rules,[$('rk').value,$('rv').value]]}))$('rv').value=''};
$('addMcp').onsubmit=async e=>{e.preventDefault();if($('mc').value.trim()&&await go('mcp',{name:$('mn').value,command:$('mc').value}))$('mn').value=$('mc').value=''};

/* models */
function models(v){
  $('mlist').replaceChildren(...v.installed.map(m=>{const r=row(named(m.name,m.missing?'Its file is missing':m.running?'In use':m.current?'Starts next time':m.pictures?'Reads pictures':'Text only'));
    if(!m.current||m.missing){const b=btn('Use',()=>go('usemodel',{id:m.id}),'go');b.disabled=!!v.switching||m.missing;r.append(b)}return r}));
  if(v.switching)$('mlist').append(el('p','dim','Switching to '+v.switching+'. This can take a minute.'));job(v.job)}
function job(j){$('mjob').hidden=!j;if(!j)return;$('mj-title').textContent=j.title;$('mj-step').textContent=j.step+(j.state=='working'&&j.percent!=null?`: ${j.amount} (${j.percent}%)`:'');
  $('mj-bar').style.width=(j.state=='done'?100:j.percent||0)+'%';$('mj-stop').textContent=j.state=='working'?'Cancel':'Close';$('mj-log').textContent=j.log.join('\n')}
$('mj-stop').onclick=()=>go('modelcancel');
let cat=null;async function catalog(){if(!cat){$('mcat').replaceChildren(el('p','dim','Checking which models fit this PC.'));try{cat=await api('catalog')}catch(e){$('mcat').replaceChildren(el('p','',e.message));return}}
  const only=$('mfits').checked;$('mcat').replaceChildren(...cat.map(f=>{const sizes=f.sizes.filter(s=>!only||s.fits!==false);if(!sizes.length)return '';
    const d=el('details'),s=el('summary','',f.title);d.append(s,el('p','dim',[f.about,f.by&&'By '+f.by+'.',f.pictures?'Reads pictures.':'Text only.',f.license&&'License: '+f.license].filter(Boolean).join(' ')));
    for(const z of sizes){const b=btn('Add',async()=>{if(b.textContent=='Add'){b.textContent=`Download ${Math.round(z.gb)} GB?`;setTimeout(()=>b.textContent='Add',5000);return}b.textContent='Add';if(await go('addmodel',{family:f.family,size:z.size}))$('mjob').scrollIntoView({block:'nearest'})});
      d.append(row(named(`${z.size}, ${z.gb} GB`,z.about+(z.fits===false?' Too big to run well on this PC.':z.ram?` Uses about ${Math.round(z.ram)} GB of RAM.`:'')),b))}return d}))}
$('mload').onclick=catalog;$('mfits').onchange=()=>{if(cat)catalog()};$('modelset').onclick=()=>show('models');
$('mpick').onclick=async()=>{const r=await go('pickfile');if(r?.path)$('mpath').value=r.path};
$('mfile').onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;if(await go('addfile',{path:$('mpath').value}))$('mpath').value='';b.disabled=false};

/* live numbers */
const hist=Array(60).fill(0);let reading='';
function stats(d){
  const l=d.live||{},on=l.state&&l.state!='idle',tok=on&&l.tok_s||0;energy=tok?1:on?.4:0;lastTok=tok||0;hist.push(lastTok);hist.shift();
  reading=on&&l.prompt_total&&!l.generated?`Reading ${Math.round((l.prompt_read||0)/l.prompt_total*100)}%`:'';status();
  if(wasUp!==d.up){wasUp=d.up;api('models').then(models).catch(()=>{})}
  $('s-tok').textContent=$('m-tok').textContent=Math.round(lastTok);const top=Math.max(60,...hist);$('spark').replaceChildren(...hist.map(v=>{const i=el('i');i.style.height=Math.max(3,v/top*100)+'%';return i}));
  for(const[k,name,v]of[['gpu','GPU memory',d.gpu],['ram','RAM',d.ram]]){$('s-'+k).textContent=v?`${name} ${GB(v[0])} of ${GB(v[1])} GB`:'';$('m-'+k).textContent=v?`${name}, ${GB(v[0])} of ${GB(v[1])} GB`:name+': not reported';$('b-'+k).style.width=v?v[0]/v[1]*100+'%':0}
  $('s-model').textContent=d.switching?'Switching to '+d.switching:d.up?d.model:'Model is not running';$('modelup').hidden=d.up||!!d.switching;
  if(d.context&&d.context!=cfg.maxContext){cfg.maxContext=d.context;used(sess.used)}
  if(d.experts){onGpu=Math.max(.12,Math.min(1,d.slots/d.experts));$('m-exp').textContent=`${d.slots.toLocaleString()} of the model's ${d.experts.toLocaleString()} experts are kept on the GPU (bright rows). The rest are in RAM (dark rows).`}}
$('modelup').onclick=async()=>{const r=await go('model');if(r)toast(r.text)};let wasUp=null;

/* events */
function on(m){
  if(m.type=='stats')return stats(m.stats);if(m.type=='models')return models(m.models);if(m.type=='modeljob')return job(m.job);if(m.type=='notice')return toast(m.text);if(m.type=='term')return onTerm(m);
  if(m.type=='config'){cfg=m.config;return paint()}if(m.type=='sessions')return sessions(true);
  if(m.type=='page'){$('url').value=m.url;$('shot').src='data:image/jpeg;base64,'+m.shot;$('shot').hidden=false;$('shotnote').hidden=true;return ping('browser')}
  if(m.type=='state')running=m.busy?m.sid:null;
  if(m.sid!=sess?.id||m.seq<=seq){status();return}
  if(m.type=='item'){sess.items.push(m.item);paintItem(m.item);if(m.item.kind=='step'&&m.item.tool=='Run')ping('output')}
  else if(m.type=='state'){busy(m.busy);used(m.used);sess.title=m.title;const h=$('log').querySelector('.core h1');if(sess.items.length)h.textContent=m.title;if(!m.busy)tree()}
  else if(m.type=='changes'){changes(m.changes);if(m.changes.length)ping('changes')}
  else{const it=sess.items.find(i=>i.id==m.id);if(!it)return;if(m.type=='delta')it[m.field]=(it[m.field]||'')+m.text;else Object.assign(it,m.patch);
    if(it.tool=='Run')outItem(it);if(m.type=='delta')later(it);else{dirty.delete(it);paintItem(it);if(m.patch.status=='ask'){follow=true;stick()}}status()}}
let live;
async function boot(){
  const st=await api('state');cfg=st.config;all=st.sessions;running=st.busy;paint();term_cwd(st.cwd);term_busy(st.running);api('models').then(models).catch(e=>$('mlist').replaceChildren(el('p','dim',e.message)));
  const want=sess?.id||st.busy||stayed();sess=null;
  const s=want&&await api('session?sid='+want).catch(()=>null)||await api('new',{});seq=s.seq;show_session(s)}
function connect(){live=new EventSource('/api/events');let queue=[],ready=false;
  live.onopen=async()=>{ready=false;queue=[];try{await boot();ready=true;queue.forEach(on);queue=[]}catch(e){toast(e.message)}};
  live.onmessage=e=>{const m=JSON.parse(e.data);ready?on(m):queue.push(m)};
  live.onerror=()=>{$('s-state').textContent='Disconnected';if(live.readyState==2)setTimeout(connect,3000)}}
draw();connect();
{const b=$('boot'),bye=()=>{b.classList.add('bye');setTimeout(()=>b.remove(),still?0:520)};b.onclick=bye;if(still)b.remove();else{heat=1;setTimeout(bye,1900)}}
