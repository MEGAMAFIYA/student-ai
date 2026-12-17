'use strict';
const tg=window.Telegram?.WebApp;try{tg?.ready();tg?.expand();tg?.disableVerticalSwipes?.()}catch(e){}
const q=new URLSearchParams(location.search),$=id=>document.getElementById(id);
function hashParams(){try{return new URLSearchParams(location.hash.replace(/^#/,''))}catch(e){return new URLSearchParams()}}
// Xona ID: `?room=` (Main Mini App router orqali) yoki Telegram start_param (`puzzle_<xona>`).
// Shu tufayli BotFather'dagi Main App URL router bo'lsa ham, puzzle sahifasi bo'lsa ham ishlaydi.
function readRoom(){
 const r=q.get('room');if(r)return r;
 let sp='';try{sp=tg?.initDataUnsafe?.start_param||''}catch(e){}
 sp=sp||q.get('startapp')||q.get('tgWebAppStartParam')||hashParams().get('tgWebAppStartParam')||hashParams().get('startapp')||'';
 return sp.startsWith('puzzle_')?sp.slice(7):'';
}
const rid=readRoom();
let data=null,cols=0,rows=0,image=null,order=[],startedAt=0,tick=null,drag=null;
function readInitData(){
 try{if(tg&&tg.initData)return tg.initData}catch(e){}
 try{const h=hashParams().get('tgWebAppData');if(h)return h}catch(e){}
 try{const h=q.get('tgWebAppData');if(h)return h}catch(e){}
 try{const v=sessionStorage.getItem('student_ai_tg_init_data');if(v)return v}catch(e){}
 try{const p=JSON.parse(sessionStorage.getItem('__telegram__initParams')||'null');if(p&&p.tgWebAppData)return p.tgWebAppData}catch(e){}
 return '';
}
// Ba'zi klientlarda initData sahifa ochilgach biroz kechroq paydo bo'ladi — darhol
// "Telegram orqali oching" demasdan ~2 soniya kutamiz.
async function waitInitData(ms=2000){
 let v=readInitData();const t0=Date.now();
 while(!v&&Date.now()-t0<ms){await new Promise(r=>setTimeout(r,150));v=readInitData()}
 if(v){try{sessionStorage.setItem('student_ai_tg_init_data',v)}catch(e){}}
 return v;
}
function diagText(){
 let sp='';try{sp=tg?.initDataUnsafe?.start_param||''}catch(e){}
 return ['tg='+(tg?'bor':'yo‘q'),'platforma='+(tg?.platform||'?'),'versiya='+(tg?.version||'?'),
  'initData='+(readInitData().length||0)+' belgi','start_param='+(sp||'yo‘q'),'xona='+(rid||'yo‘q'),
  'iframe='+(window.parent!==window?'ha':'yo‘q')].join(' • ');
}
let initData='';
const getInitData=()=>initData,qs=s=>document.querySelector(s);
async function api(method='GET',body={}){const url='/api/puzzle/'+encodeURIComponent(rid);const r=await fetch(url,{method,cache:'no-store',headers:{'Content-Type':'application/json','X-Telegram-Init-Data':getInitData()},...(method==='POST'?{body:JSON.stringify({...body,init_data:getInitData()})}:{})});let d={};try{d=await r.json()}catch(e){}if(r.status===401)showDiag();if(!r.ok)throw Error((d.error||'Server xatosi')+(d.reason?' ['+d.reason+']':''));return d}

/* ===================== 🧩 JIGSAW (Puzzle Master uslubi) ===================== */
const cv=$('cv'),cx=cv.getContext('2d');
let G=null,W=0,H=0,B={x:0,y:8,w:0,h:0},cell=0,pan=null,gameImg=null;
function fmt(ms){let t=Math.max(0,ms)/1000;return String(Math.floor(t/60)).padStart(2,'0')+':'+String(Math.floor(t%60)).padStart(2,'0')+'.'+Math.floor(t%1*10)}
function rng(s){return()=>(s=(s*16807)%2147483647)/2147483647}
function seedOf(str){let h=7;for(const c of String(str))h=(h*31+c.charCodeAt(0))%2147483647;return h||1}
let ac;function beep(...f){try{ac=ac||new(window.AudioContext||webkitAudioContext)();ac.resume();f.forEach((v,i)=>{const o=ac.createOscillator(),g=ac.createGain(),t=ac.currentTime+i*.09;o.type='triangle';o.frequency.value=v;g.gain.setValueAtTime(.12,t);g.gain.exponentialRampToValueAtTime(.001,t+.18);o.connect(g).connect(ac.destination);o.start(t);o.stop(t+.2)})}catch(e){}}

// Rasmni cols:rows nisbatiga markazdan qirqadi (bo'laklar kvadrat bo'lishi uchun).
function cropImage(im){
 const U=100,c=document.createElement('canvas');c.width=cols*U;c.height=rows*U;const x=c.getContext('2d');
 const iw=im.naturalWidth||600,ih=im.naturalHeight||600,ar=c.width/c.height,ir=iw/ih;
 let sw=iw,sh=ih,sx=0,sy=0;if(ir>ar){sw=ih*ar;sx=(iw-sw)/2}else{sh=iw/ar;sy=(ih-sh)/2}
 x.drawImage(im,sx,sy,sw,sh,0,0,c.width,c.height);return c;
}
function startPlay(elapsedMs=0){
 const r=rng(seedOf(rid)),E=()=>r()<.5?1:-1;
 const h=[...Array(rows+1)].map((_,y)=>[...Array(cols)].map(()=>y&&y<rows?E():0));
 const v=[...Array(rows)].map(()=>[...Array(cols+1)].map((_,x)=>x&&x<cols?E():0));
 const P=[];for(let y=0;y<rows;y++)for(let x=0;x<cols;x++)P.push({x,y,e:[-h[y][x],v[y][x+1],h[y+1][x],-v[y][x]],ok:false});
 G={P,peek:0,over:false,z:1,ox:0,oy:0,t0:performance.now()-elapsedMs};
 $('intro').hidden=true;$('result').hidden=true;$('result').classList.remove('ov');$('status').hidden=true;$('game').style.display='flex';document.body.classList.add('playing');
 shuffle();resize();
}
const K=6; // bir qatorda ko'rinadigan bo'laklar soni
function shuffle(){const a=G.P.filter(p=>!p.ok);for(let j=a.length-1;j>0;j--){const k=Math.random()*(j+1)|0;[a[j],a[k]]=[a[k],a[j]]}G.queue=a}
// Navbat: bo'lak olinsa, uning o'rniga navbatdagi keyingi bo'lak qatorga kiradi (1 2 3 4 5 6 -> 3 olinsa -> 1 2 4 5 6 7)
function visible(){return G.queue.filter(p=>!p.ok&&(!drag||drag.p!==p)).slice(0,K)}
function resize(){
 if(!G)return;const d=Math.min(devicePixelRatio||1,2);W=cv.clientWidth;H=cv.clientHeight;if(!W||!H)return;
 cv.width=W*d;cv.height=H*d;cx.setTransform(d,0,0,d,0,0);
 const u0=W/K,trayH=u0*1.05+8,avail=H-trayH-16;
 cell=Math.min((W-16)/cols,avail/rows);
 B={x:(W-cell*cols)/2,y:Math.max(10,(avail-cell*rows)*.5+10),w:cell*cols,h:cell*rows};
 G.u=Math.min(u0,cell*1.4);G.ty=H-u0*1.05/2-6;G.ox=G.oy=0;G.z=1;
}
addEventListener('resize',()=>{resize();positionResult()});
// Qatordagi bo'laklar silliq suriladi (yangi bo'lak o'ng tomondan kiradi)
function layoutTray(){
 const v=visible(),x0=(W-K*G.u)/2;
 v.forEach((p,i)=>{const tx=x0+(i+.5)*G.u;if(p.ax===undefined){p.ax=tx+G.u;p.ay=G.ty}p.ax+=(tx-p.ax)*.25;p.ay+=(G.ty-p.ay)*.25});
 return v;
}
// Jigsaw bo'lak shakli: har tomonda tutqich (tab) yoki o'yiq (blank)
function shape(p,s){
 cx.beginPath();cx.moveTo(-s/2,-s/2);
 p.e.forEach((e,k)=>{cx.save();cx.rotate(k*Math.PI/2);
  if(e){const X=t=>(t-.5)*s,Y=d=>-s/2-e*d*s,C=(a,b,c,d,x,y)=>cx.bezierCurveTo(X(a),Y(b),X(c),Y(d),X(x),Y(y));
   cx.lineTo(X(.35),Y(0));C(.43,0,.44,.04,.40,.10);C(.31,.20,.37,.30,.5,.30);C(.63,.30,.69,.20,.60,.10);C(.56,.04,.57,0,.65,0)}
  cx.lineTo(s/2,-s/2);cx.restore()});
 cx.closePath();
}
function piece(p,px,py,s,lift,la=1){
 cx.save();cx.translate(px,py);shape(p,s);
 if(!p.ok){cx.shadowColor='#000b';cx.shadowBlur=lift?18:6;cx.shadowOffsetY=lift?10:3;cx.fillStyle='#222';cx.fill();cx.shadowColor='transparent'}
 cx.save();cx.clip();cx.drawImage(gameImg,-s/2-p.x*s,-s/2-p.y*s,s*cols,s*rows);
 if(!p.ok){const w=Math.max(1.5,s*.035);cx.lineWidth=w;for(const [d,c] of [[w/2,'#fffa'],[-w/2,'#0008']]){cx.save();cx.translate(d,d);shape(p,s);cx.strokeStyle=c;cx.stroke();cx.restore()}shape(p,s)}
 cx.restore();
 const fl=p.flash>Date.now();cx.strokeStyle=fl?'#ffe866':p.ok?`rgba(0,0,0,${.4*la})`:'#0009';cx.lineWidth=fl?4:1;cx.stroke();cx.restore();
}
function draw(){
 if(G.win)return drawWin();
 cx.clearRect(0,0,W,H);
 cx.save();cx.beginPath();cx.rect(B.x,B.y,B.w,B.h);cx.fillStyle='#ffffff14';cx.fill();cx.clip();
 cx.translate(B.x+G.ox,B.y+G.oy);cx.scale(G.z,G.z);
 cx.strokeStyle='#fff4';cx.lineWidth=1;G.P.forEach(p=>{cx.save();cx.translate((p.x+.5)*cell,(p.y+.5)*cell);shape(p,cell);cx.stroke();cx.restore()});
 G.P.forEach(p=>p.ok&&piece(p,(p.x+.5)*cell,(p.y+.5)*cell,cell));
 cx.restore();
 layoutTray().forEach(p=>piece(p,p.ax,p.ay,G.u*.64));
 if(G.peek>Date.now())cx.drawImage(gameImg,B.x,B.y,B.w,B.h);
 if(drag)piece(drag.p,drag.x,drag.y,cell*G.z,1);
}
const xy=e=>{const r=cv.getBoundingClientRect();return{x:e.clientX-r.left,y:e.clientY-r.top}};
cv.onpointerdown=e=>{
 if(!G||G.over||drag||pan)return;const m=xy(e);
 const p=visible().find(p=>p.ax!==undefined&&Math.abs(m.x-p.ax)<G.u/2&&Math.abs(m.y-p.ay)<G.u*.7);
 if(p){drag={p,id:e.pointerId,x:m.x,y:m.y};beep(440)}
 else if(G.z>1&&m.y<B.y+B.h)pan={id:e.pointerId,x:m.x-G.ox,y:m.y-G.oy};
 else return;
 cv.setPointerCapture(e.pointerId);
};
cv.onpointermove=e=>{
 const m=xy(e);
 if(drag&&e.pointerId===drag.id){drag.x=m.x;drag.y=m.y}
 if(pan&&e.pointerId===pan.id){G.ox=Math.min(0,Math.max(B.w*(1-G.z),m.x-pan.x));G.oy=Math.min(0,Math.max(B.h*(1-G.z),m.y-pan.y))}
};
cv.onpointerup=e=>{
 if(pan&&e.pointerId===pan.id)pan=null;
 if(!drag||e.pointerId!==drag.id)return;
 const {p,x,y}=drag;drag=null;p.ax=x;p.ay=y;
 if(x<B.x||x>B.x+B.w||y<B.y||y>B.y+B.h)return;
 const bx=(x-B.x-G.ox)/G.z,by=(y-B.y-G.oy)/G.z;
 if(Math.hypot(bx-(p.x+.5)*cell,by-(p.y+.5)*cell)<cell*.45){
  p.ok=true;p.flash=Date.now()+500;beep(660,990);try{tg.HapticFeedback.impactOccurred('light')}catch(_){}
  if(G.P.every(q=>q.ok))win(p);
 }else beep(180);
};
cv.onpointercancel=()=>{drag=pan=null};
$('peek').onclick=()=>{if(G)G.peek=Date.now()+2000};
$('mix').onclick=()=>{if(G&&!G.over)shuffle()};
$('zoom').onclick=()=>{if(!G)return;G.z=G.z===1?1.8:1;G.ox=G.oy=G.z===1?0:-B.w*.4};

function renderRanking(){const el=$('ranking');el.innerHTML='';if(!data.ranking.length){el.textContent='Hozircha tugatganlar yo‘q';return}data.ranking.forEach((p,i)=>{const d=document.createElement('div');d.className='row'+(tg?.initDataUnsafe?.user?.id===p.user_id?' me':'');const a=document.createElement('b'),b=document.createElement('span'),c=document.createElement('strong');a.textContent=['🥇','🥈','🥉'][i]||`${i+1}.`;b.textContent=p.name;c.textContent=fmt(p.time_ms);d.append(a,b,c);el.append(d)})}
/* ===== 🏁 G'alaba animatsiyasi: oxirgi bo'lakdan to'lqin (suv tomchisi) tarqalib, qora chiziqlar yo'qoladi ===== */
const WIN_DUR=2.6;
function win(p){
 if(!G||G.over)return;G.over=true;drag=pan=null;G.z=1;G.ox=G.oy=0;G.peek=0;
 G.endMs=performance.now()-G.t0;
 G.P.forEach(q=>q.flash=0);
 const lx=p.x+.5,ly=p.y+.5;let max=0;
 G.P.forEach(q=>max=Math.max(max,Math.hypot(q.x+.5-lx,q.y+.5-ly)));
 G.win={t0:performance.now(),lx,ly,max:max+1.6};
 G.fin=api('POST',{action:'finish'}).then(d=>{data=d;G.finOk=true}).catch(e=>{G.finErr=e.message;G.finOk=true});
 beep(523,659,784,1047);
}
function drawWin(){
 const w=G.win,t=(performance.now()-w.t0)/1000,R=Math.min(1,t/WIN_DUR)*w.max;
 cx.clearRect(0,0,W,H);
 cx.save();cx.beginPath();cx.rect(B.x,B.y,B.w,B.h);cx.clip();
 cx.drawImage(gameImg,B.x,B.y,B.w,B.h);            // toza rasm pastda
 cx.translate(B.x,B.y);
 G.P.forEach(p=>{
  const d=Math.hypot(p.x+.5-w.lx,p.y+.5-w.ly),k=Math.max(0,Math.min(1,(R-d)/1.6));
  if(k>=1)return;                                   // chiziqlari yo'qolgan bo'lak — toza rasm ko'rinadi
  const bulge=1+.09*Math.sin(Math.PI*k);            // to'lqin o'tayotganda bo'lak biroz "qalqiydi"
  piece(p,(p.x+.5)*cell,(p.y+.5)*cell,cell*bulge,0,1-k);
 });
 if(R<w.max){                                        // tomchi halqalari
  const a=Math.max(0,1-R/w.max);cx.lineWidth=3;
  [[0,.55],[.7,.3],[1.4,.18]].forEach(([off,al])=>{const r=(R-off)*cell;if(r>0){cx.strokeStyle=`rgba(255,255,255,${al*a})`;cx.beginPath();cx.arc(w.lx*cell,w.ly*cell,r,0,7);cx.stroke()}});
 }
 cx.restore();
 const fade=Math.max(0,Math.min(1,(t-WIN_DUR)/.6));
 if(fade>0){                                         // natija rasm ustida
  cx.save();cx.globalAlpha=fade;const cy=B.y+B.h/2,bw=Math.min(B.w*.8,260),bh=64;
  cx.fillStyle='#0b0630aa';cx.beginPath();cx.roundRect?cx.roundRect(B.x+B.w/2-bw/2,cy-bh/2,bw,bh,18):cx.rect(B.x+B.w/2-bw/2,cy-bh/2,bw,bh);cx.fill();
  cx.fillStyle='#fff';cx.textAlign='center';cx.textBaseline='middle';cx.shadowColor='#000a';cx.shadowBlur=8;
  cx.font='700 13px system-ui';cx.fillText('🏁 Yig‘ildi!',B.x+B.w/2,cy-16);
  cx.font='800 28px system-ui';cx.fillText(fmt(G.endMs),B.x+B.w/2,cy+10);cx.restore();
 }
}
function positionResult(){const r=$('result');if(r.classList.contains('ov')&&B)r.style.top=(cv.getBoundingClientRect().top+B.y+B.h+12)+'px'}
function showResult(){
 G.shown=true;const r=$('result');
 if(G.finErr){$('mytime').textContent='Natija yuborilmadi: '+G.finErr}else $('mytime').textContent='Sizning vaqtingiz: '+fmt(data.elapsed_ms);
 if(data&&data.ranking)renderRanking();
 r.hidden=false;r.classList.add('ov');positionResult();
}
async function refresh(){try{data=await api();if(!$('result').hidden)renderRanking()}catch(e){}}
function showDiag(){let d=$('diag');if(!d){d=document.createElement('small');d.id='diag';d.style.cssText='display:block;margin-top:12px;opacity:.6;font-size:11px;word-break:break-word';$('app').append(d)}d.textContent=diagText()}
async function initApp(){
 if(!rid){$('status').textContent='Xona havolasi noto‘g‘ri';showDiag();return}
 initData=await waitInitData();
 if(!getInitData()){$('status').textContent='Telegram ma’lumoti topilmadi. Puzzle’ni chatdagi “🧩 O‘yinni boshlash” tugmasi orqali, Telegram ichida oching (brauzerda emas).';showDiag();return}
 try{
  data=await api();cols=data.cols;rows=data.rows;image=data.image;
  const im=new Image();
  im.onload=()=>{
   gameImg=cropImage(im);
   $('status').textContent='Do‘stlaringiz bilan bir xil suratni yig‘ing';
   $('preview').src=image;$('size').textContent=`${cols} × ${rows} — ${cols*rows} bo‘lak`;
   if(data.finished){$('intro').hidden=true;$('result').hidden=false;$('mytime').textContent='Eng yaxshi vaqtingiz: '+fmt(data.elapsed_ms);renderRanking()}
   else if(data.started){startPlay(data.elapsed_ms)}
   else $('intro').hidden=false;
  };
  im.onerror=()=>$('status').textContent='Rasmni yuklab bo‘lmadi';
  im.src=image;setInterval(refresh,5000);
 }catch(e){$('status').textContent=e.message}
}
$('begin').onclick=async()=>{try{data=await api('POST',{action:'start'});startPlay(0)}catch(e){$('status').textContent=e.message}};
$('again').onclick=async()=>{try{await api('POST',{action:'replay'});data=await api('POST',{action:'start'});startPlay(0)}catch(e){$('status').hidden=false;$('status').textContent=e.message}};
(function loop(){
 if(G){
  const ms=G.over?G.endMs:performance.now()-G.t0;
  $('timer').textContent='⏱ '+fmt(ms);$('progress').textContent=G.P.filter(p=>p.ok).length+'/'+G.P.length;
  if(G.win&&!G.shown&&G.finOk&&performance.now()-G.win.t0>(WIN_DUR+.7)*1000)showResult();
  if(W)draw();
 }
 requestAnimationFrame(loop);
})();
initApp();
