/* Look, rock-layer animation and movable panels. app.js uses what this file defines. */
'use strict';
const $=i=>document.getElementById(i), root=document.documentElement;
const el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
const save=(k,v)=>{try{localStorage.setItem('sb-'+k,JSON.stringify(v))}catch{}}, load=k=>{try{return JSON.parse(localStorage.getItem('sb-'+k))}catch{return null}};

/* look */
let still=load('still')??matchMedia('(prefers-reduced-motion:reduce)').matches;
const look=()=>{root.classList.toggle('still',still);$('motion').textContent=still?'Motion off':'Motion on';$('theme').textContent=root.dataset.theme=='dark'?'Light':'Dark'};
root.dataset.theme=load('theme')||'dark';root.classList.toggle('crt',load('crt')??true);look();
$('theme').onclick=()=>{root.dataset.theme=root.dataset.theme=='dark'?'light':'dark';save('theme',root.dataset.theme);look()};
$('motion').onclick=()=>{still=!still;save('still',still);look()};
$('crt').onclick=()=>save('crt',root.classList.toggle('crt'));

/* strata: a character-cell rock core that churns while the model works */
let energy=0,heat=0,onGpu=.35; // onGpu: share of the model's experts held on the GPU
const inks=['#f0587c','#b3234d','#55555e','#8a1538','#3a3a42','#6b1029','#2c2c32','#3d0919'],glyph='#%=+*:-.';
function core(cv,t){
  const w=cv.clientWidth,h=cv.clientHeight;if(!w||!h)return;
  if(cv.width!=w||cv.height!=h){cv.width=w;cv.height=h}
  const g=cv.getContext('2d'),W=10,H=14;g.fillStyle='#000';g.fillRect(0,0,w,h);g.font='14px "Cascadia Mono",Consolas,monospace';
  const rows=Math.ceil(h/H);
  for(let x=0;x*W<w;x++){
    const fold=Math.sin(x*.07+t*.25)*1.6+Math.sin(x*.023-t*.13)*2.2+Math.sin(x*.31)*.4;
    for(let y=0;y<rows;y++){
      const f=(y+fold)/rows,d=f<onGpu?f/onGpu*2:2+(f-onGpu)/(1-onGpu)*6,b=Math.max(0,Math.min(7,Math.floor(d))),r=Math.abs(Math.sin(x*127.1+y*311.7)*43758.5)%1;
      if(r<.12)continue;
      const flash=heat>.05&&(r*17+t*2.4)%1<heat*.16;
      g.fillStyle=flash?'#fff':inks[b];g.fillText(flash?'█':glyph[(b+(r>.7?1:0))%8],x*W,y*H+12)}}}
let last=0;
requestAnimationFrame(function tick(ms){
  if(ms-last>75){heat+=(energy-heat)*.15;if(!still||!last)document.querySelectorAll('canvas').forEach(c=>core(c,ms/1000));last=ms}
  requestAnimationFrame(tick)});

let follow=true;
/* tiling layout */
const names={sessions:'Sessions',chat:'Chat',files:'Files',changes:'Changes',terminal:'Terminal',output:'Agent output',browser:'Browser',monitor:'Monitor',rules:'Rules',tools:'Tools',settings:'Settings',models:'Models'};
const S=(h,...t)=>({h,t,a:t[0]}),C=(w,...s)=>({w,s});
const presets={code:()=>[C(16,S(42,'sessions'),S(58,'files')),C(46,S(100,'chat')),C(38,S(55,'changes','browser','rules','models','tools','settings'),S(45,'terminal','output','monitor'))],
  focus:()=>[C(72,S(100,'chat')),C(28,S(50,'changes','terminal','output','browser'),S(50,'sessions','files','monitor','rules','models','tools','settings'))],
  watch:()=>[C(45,S(100,'chat')),C(55,S(62,'monitor'),S(38,'terminal','output','changes','files','browser','sessions','rules','models','tools','settings'))]};
const valid=l=>Array.isArray(l)&&l.length&&Object.keys(names).every(n=>l.flatMap(c=>c.s.flatMap(s=>s.t)).filter(x=>x==n).length==1);
let lay=load('layout');
if(Array.isArray(lay))try{const all=lay.flatMap(c=>c.s);for(const n in names)if(!all.some(s=>s.t.includes(n)))(all.find(s=>s.t.includes('tools'))||all.at(-1)).t.push(n)}catch{lay=null} // a saved layout gains panels added later
if(!valid(lay))lay=presets.code();
const narrow=matchMedia('(max-width:760px)'),one=[C(100,S(100,'chat','changes','terminal','output','files','browser','monitor','sessions','rules','models','tools','settings'))];
const cur=()=>narrow.matches?one:lay;narrow.onchange=()=>draw();
function splitter(kind,a,b,key,box){
  const s=el('button','split '+kind);s.setAttribute('aria-label',kind=='v'?'Resize columns':'Resize rows');
  const move=(px,py)=>{const r=box().getBoundingClientRect(),tot=(kind=='v'?lay:lay.find(c=>c.s.includes(a)).s).reduce((n,x)=>n+x[key],0);
    let d=(kind=='v'?px/r.width:py/r.height)*tot;d=Math.max(8-a[key],Math.min(b[key]-8,d));a[key]+=d;b[key]-=d;a.el.style.flexGrow=a[key];b.el.style.flexGrow=b[key]};
  s.onpointerdown=e=>{s.setPointerCapture(e.pointerId);s.classList.add('on');s.onpointermove=m=>move(m.movementX,m.movementY)};
  s.onpointerup=s.onpointercancel=()=>{s.onpointermove=null;s.classList.remove('on');keep()};
  s.onkeydown=e=>{const d={ArrowLeft:-20,ArrowUp:-20,ArrowRight:20,ArrowDown:20}[e.key];if(d){e.preventDefault();move(d,d);keep()}};
  return s}
const keep=()=>save('layout',lay.map(c=>({w:c.w,s:c.s.map(({h,t,a})=>({h,t,a}))})));
function draw(hit){
  const L=cur(),pos={},was=document.activeElement,f=follow;for(const n in names)pos[n]=[$('p-'+n).scrollTop,n=='chat'?$('log').scrollTop:0];
  for(const n in names)$('store').append($('p-'+n));
  $('desk').replaceChildren();
  L.forEach((c,i)=>{
    if(i)$('desk').append(splitter('v',L[i-1],c,'w',()=>$('desk')));
    const ce=c.el=el('div','col');ce.style.flexGrow=c.w;$('desk').append(ce);
    c.s.forEach((s,j)=>{
      if(j)ce.append(splitter('h',c.s[j-1],s,'h',()=>ce));
      const se=s.el=el('div','stack');se.style.flexGrow=s.h;se.stack=s;
      const tb=el('div','tabs');tb.setAttribute('role','tablist');
      for(const n of s.t){const b=el('button','',names[n]);b.id='t-'+n;b.setAttribute('role','tab');b.setAttribute('aria-selected',n==s.a);b.onclick=()=>show(n);b.onpointerdown=e=>grab(e,n,s);tb.append(b)}
      se.append(tb,$('p-'+s.a));if(s.t.includes(hit))se.classList.add('settle');ce.append(se)})});
  for(const n in names){$('p-'+n).scrollTop=pos[n][0];if(n=='chat')$('log').scrollTop=f?1e6:pos[n][1]}
  if(was?.isConnected&&was!=document.body)was.focus({preventScroll:true});keep()}
const find=n=>{for(const c of cur())for(const s of c.s)if(s.t.includes(n))return s};
function show(n){const s=find(n);if(s.a!=n){s.a=n;draw(n)}}
function ping(n){ // bring a tool's panel forward, unless that would hide the chat
  const s=find(n);if(s.a==n)return;if(s.a=='chat'||s.el.contains(document.activeElement)){$('t-'+n).classList.add('ping');return}show(n)}
function grab(e,n,src){
  if(narrow.matches||e.button)return;const x0=e.clientX,y0=e.clientY;let on=false,to=null;
  const mv=m=>{
    if(!on&&Math.hypot(m.clientX-x0,m.clientY-y0)<8)return;on=true;
    const g=$('ghost');g.hidden=false;g.textContent=names[n];g.style.left=m.clientX+12+'px';g.style.top=m.clientY+12+'px';
    const t=document.elementFromPoint(m.clientX,m.clientY)?.closest('.stack');to=null;$('drop').hidden=!t;if(!t)return;
    const r=t.getBoundingClientRect(),x=(m.clientX-r.left)/r.width,y=(m.clientY-r.top)/r.height;
    const z=m.clientY-r.top<34?'mid':x<.22?'left':x>.78?'right':y<.28?'top':y>.72?'bottom':'mid';to={s:t.stack,z};
    const d=$('drop').style,half=(a,b)=>a+b/2;
    d.left=(z=='right'?half(r.left,r.width):r.left)+'px';d.top=(z=='bottom'?half(r.top,r.height):r.top)+'px';
    d.width=(z=='left'||z=='right'?r.width/2:r.width)+'px';d.height=(z=='top'||z=='bottom'?r.height/2:r.height)+'px'};
  const up=ev=>{removeEventListener('pointermove',mv);removeEventListener('pointerup',up);removeEventListener('pointercancel',up);
    $('ghost').hidden=$('drop').hidden=true;if(ev.type=='pointerup'&&on&&to)place(n,src,to)};
  addEventListener('pointermove',mv);addEventListener('pointerup',up);addEventListener('pointercancel',up)}
function place(n,src,{s:dst,z}){
  if(src==dst&&(z=='mid'||src.t.length==1))return;
  const dc=lay.find(c=>c.s.includes(dst));
  src.t=src.t.filter(x=>x!=n);if(src.a==n)src.a=src.t[0];
  if(z=='mid'){dst.t.push(n);dst.a=n}
  else if(z=='top'||z=='bottom'){dst.h/=2;dc.s.splice(dc.s.indexOf(dst)+(z=='bottom'),0,S(dst.h,n))}
  else{dc.w/=2;lay.splice(lay.indexOf(dc)+(z=='right'),0,C(dc.w,S(100,n)))}
  for(const c of lay)c.s=c.s.filter(s=>s.t.length);lay=lay.filter(c=>c.s.length);draw(n)}
$('preset').onchange=e=>{if(presets[e.target.value]){lay=presets[e.target.value]();draw('chat')}e.target.value=''};

