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
 G={P,peek:0,over:false,z:1,ox:0,oy:0,t0:performance.now()-elapsedMs};drag=pan=null;initTray();
 $('intro').hidden=true;$('result').hidden=true;$('result').classList.remove('ov');$('status').hidden=true;$('game').style.display='flex';document.body.classList.add('playing');
 shuffle();resize();
}
const K=6; // bir qatorda turadigan pingvinlar (bo'laklar) soni
function shuffle(){const a=G.P.filter(p=>!p.ok);for(let j=a.length-1;j>0;j--){const k=Math.random()*(j+1)|0;[a[j],a[k]]=[a[k],a[j]]}G.queue=a}
function resize(){
 if(!G)return;const d=Math.min(devicePixelRatio||1,2);W=cv.clientWidth;H=cv.clientHeight;if(!W||!H)return;
 cv.width=W*d;cv.height=H*d;cx.setTransform(d,0,0,d,0,0);
 const gm=trayGeom(W,H),avail=H-gm.TH-14;
 cell=Math.min((W-16)/cols,avail/rows);
 B={x:(W-cell*cols)/2,y:Math.max(10,(avail-cell*rows)*.5+10),w:cell*cols,h:cell*rows};
 G.geo=gm;G.ox=G.oy=0;G.z=1;snapTray();
}
addEventListener('resize',()=>{resize();positionResult()});

/* ===================== 🐧 PINGVIN KURYERLAR =====================
   O'ng eshik ochiladi → pingvin bo'lakni qanotlarida ko'tarib kirib keladi → o'z o'rnida kutib turadi.
   Bo'lak olinsa pingvin bo'sh qo'l bilan kutadi. Noto'g'ri qo'yilsa bo'lak pingvinga qaytadi.
   To'g'ri bo'lsa tepasidan stiker (😘😍🥰😉) chiqadi va pingvin chap eshikni ochib chiqib ketadi. */
const EMO=['😘','😍','🥰','😉'];
const EASE={out:k=>1-Math.pow(1-k,3),io:k=>k<.5?4*k*k*k:1-Math.pow(-2*k+2,3)/2,back:k=>1+2.70158*Math.pow(k-1,3)+1.70158*Math.pow(k-1,2)};
const clamp01=v=>Math.max(0,Math.min(1,v)),lerp=(a,b,t)=>a+(b-a)*t;
function trayGeom(W,H){
 const us=W/(K+1),hp=us*1.4,dw=us*.56,dh=hp*.96,floorH=Math.max(15,hp*.2),fl=H-2,wb=fl-floorH,wallH=hp*1.12;
 return{us,hp,dw,dh,floorH,fl,wb,wt:wb-wallH,TH:wallH+floorH+2,x0:(W-K*us)/2,lx:dw/2+3,rx:W-dw/2-3,fy:wb+floorH*.5,fy2:wb+floorH*.86,ps:us*.64};
}
const slotX=i=>G.geo.x0+(i+.5)*G.geo.us;
function initTray(){G.pen=[];G.out=[];G.emo=[];G.dL={open:0};G.dR={open:0};G.lastSpawn=0;G.tickT=0;G.geo=null}
// Ekran o'lchami o'zgarganda pingvinlar to'g'ridan-to'g'ri o'z joyiga turadi
function snapTray(){
 if(!G.pen)return;const g=G.geo;G.out=[];G.dL.open=G.dR.open=0;
 G.pen.forEach((q,i)=>{if(q.state==='wait'||q.state==='emerge')q.state='hold';q.x=slotX(i);q.y=g.fy;q.sc=1;q.al=1;q.useR=false});
}
function nextPiece(){const held=new Set(G.pen.map(q=>q.p).filter(Boolean));return G.queue.find(p=>!p.ok&&!held.has(p))}
function newPenguin(p,g,now){
 return{p,x:g.rx,y:g.wb+2,sc:.6,al:0,state:'wait',st:now,ph:Math.random()*6,look:-.5,tilt:0,walkI:0,mv:0,blink:now+1500+Math.random()*2500,blinkT:-1e9,useR:true,seed:Math.random()*10,pop:0,shake:0,xs:0};
}
function penguinCheer(q,now){
 q.state='cheer';q.st=now;q.p=null;const g=G.geo;
 G.emo.push({x:q.x,y:q.y-g.hp*q.sc*1.04,ch:EMO[Math.random()*EMO.length|0],t0:now,r:Math.random()*6});
}
function penguinReturn(q,x,y,wrong){
 const now=performance.now();q.state='retrieve';q.st=now;q.ret={x0:x,y0:y,t0:now,dur:520,s0:cell*G.z};
 if(wrong)q.shake=now+700;
}
// 🔀 Aralash: kutib turgan pingvinlar bo'laklarini almashtiradi
function reassignPieces(){
 const now=performance.now(),locked=G.pen.filter(q=>q.state!=='hold'),lockedSet=new Set(locked.map(q=>q.p).filter(Boolean));
 const pool=G.queue.filter(p=>!p.ok&&!lockedSet.has(p));
 G.pen.filter(q=>q.state==='hold').forEach(q=>{q.p=pool.shift()||q.p;q.pop=now});
}
function hitPenguin(m){
 const g=G.geo;if(!g)return null;
 for(let i=G.pen.length-1;i>=0;i--){const q=G.pen[i];
  if(q.state==='hold'&&q.p&&q.al>.9&&Math.abs(m.x-q.x)<g.us*.52&&Math.abs(m.y-(q.y-g.hp*.42))<g.hp*.56)return q}
 return null;
}
function updTray(now,dt){
 const g=G.geo,sp=g.us*4.4;
 // yangi pingvin: o'ng eshik ochilgach kirib keladi
 if(G.pen.length<K&&now-G.lastSpawn>650&&!G.pen.some(q=>q.state==='wait'||q.state==='emerge')){
  const p=nextPiece();if(p){G.pen.push(newPenguin(p,g,now));G.lastSpawn=now}
 }
 for(let i=G.pen.length-1;i>=0;i--){
  const q=G.pen[i],tx=slotX(i);
  if(q.state==='wait'){q.walkI=0;if(G.dR.open>.85){q.state='emerge';q.st=now}}
  else if(q.state==='emerge'){
   const k=clamp01((now-q.st)/700);q.walkI=Math.min(1,q.walkI+dt*6);
   q.y=lerp(g.wb+2,g.fy,EASE.out(k));q.sc=lerp(.6,1,EASE.out(k));q.al=clamp01(k*3);q.x=g.rx-k*g.us*.4;q.mv=-1;
   if(k>=1)q.state='hold';
  }else{
   const dx=tx-q.x;
   if(Math.abs(dx)>1.2){q.x+=Math.min(Math.abs(dx),sp*dt)*Math.sign(dx);q.mv=Math.sign(dx);q.walkI=Math.min(1,q.walkI+dt*6)}
   else{q.mv=0;q.walkI=Math.max(0,q.walkI-dt*6);q.useR=false}
   q.y+=(g.fy-q.y)*Math.min(1,dt*10);q.sc+=(1-q.sc)*Math.min(1,dt*10);q.al=1;
   if(q.x<g.rx-g.us*.95)q.useR=false;
   if(q.state==='retrieve'&&now-q.ret.t0>=q.ret.dur){q.state='hold';q.pop=now}
   if(q.state==='cheer'&&now-q.st>1150){ // chap eshik tomon chiqib ketadi
    G.pen.splice(i,1);q.state='leave';q.p=null;q.useR=false;G.out.push(q);continue;
   }
  }
  if(q.walkI>.02)q.ph+=dt*(10+q.walkI*2);
  // qarash: yurganda yo'nalish tomon, kutganda atrofga
  let tl=q.mv?q.mv*.85:Math.sin(now/1700+q.seed)*.35;
  if(now<q.shake)tl=Math.sin((now-(q.shake-700))/42)*.95*clamp01((q.shake-now)/500);
  q.look+=(tl-q.look)*Math.min(1,dt*9);
  if(now>q.blink){q.blinkT=now;q.blink=now+1800+Math.random()*3200}
 }
 for(let i=G.out.length-1;i>=0;i--){
  const q=G.out[i];
  if(q.state==='leave'){
   q.y+=(g.fy2-q.y)*Math.min(1,dt*8);q.sc+=(1.07-q.sc)*Math.min(1,dt*8);q.x-=sp*1.1*dt;q.mv=-1;
   q.walkI=Math.min(1,q.walkI+dt*6);q.ph+=dt*(10+q.walkI*2);q.look+=(-.85-q.look)*Math.min(1,dt*9);
   if(q.x<=g.lx+g.us*.12){q.state='enter';q.st=now;q.xs=q.x;q.ys=q.y;q.ss=q.sc}
  }else{ // chap eshikdan ichkariga kirib ketadi
   const k=clamp01((now-q.st)/650);q.ph+=dt*10;
   q.x=lerp(q.xs,g.lx,EASE.io(k));q.y=lerp(q.ys,g.wb+2,EASE.io(k));q.sc=lerp(q.ss,.6,EASE.io(k));q.al=1-clamp01((k-.45)/.55);
   if(k>=1)G.out.splice(i,1);
  }
 }
 // eshiklar: kimdir yaqinlashsa ochiladi, o'tib bo'lgach yopiladi
 const wantL=G.out.some(q=>q.x<g.lx+g.us*3.2),wantR=G.pen.some(q=>q.useR);
 G.dL.open=clamp01(G.dL.open+(wantL?1:-1)*dt/.35);G.dR.open=clamp01(G.dR.open+(wantR?1:-1)*dt/.35);
 G.emo=G.emo.filter(e=>now-e.t0<1500);
}
function rr(x,y,w,h,r,top=true,bot=true){
 const a=top?r:0,b=bot?r:0;cx.beginPath();cx.moveTo(x+a,y);cx.lineTo(x+w-a,y);if(a)cx.arcTo(x+w,y,x+w,y+a,a);else cx.lineTo(x+w,y);
 cx.lineTo(x+w,y+h-b);if(b)cx.arcTo(x+w,y+h,x+w-b,y+h,b);else cx.lineTo(x+w,y+h);cx.lineTo(x+b,y+h);if(b)cx.arcTo(x,y+h,x,y+h-b,b);else cx.lineTo(x,y+h);
 cx.lineTo(x,y+a);if(a)cx.arcTo(x,y,x+a,y,a);else cx.lineTo(x,y);cx.closePath();
}
function drawRoom(g){
 const x=2,w=W-4;
 let gr=cx.createLinearGradient(0,g.wt,0,g.wb);gr.addColorStop(0,'#2d4aa0');gr.addColorStop(1,'#14255f');
 cx.fillStyle=gr;rr(x,g.wt,w,g.wb-g.wt,16,true,false);cx.fill();
 cx.save();rr(x,g.wt,w,g.wb-g.wt,16,true,false);cx.clip();
 cx.fillStyle='rgba(255,255,255,.045)';for(let i=1;i<K+1;i++)cx.fillRect(g.x0+i*g.us-1,g.wt,2,g.wb-g.wt);
 cx.fillStyle='rgba(255,255,255,.10)';cx.fillRect(x,g.wt,w,2);
 gr=cx.createLinearGradient(0,g.wb-g.hp*.32,0,g.wb);gr.addColorStop(0,'rgba(0,0,0,.0)');gr.addColorStop(1,'rgba(0,0,0,.28)');cx.fillStyle=gr;cx.fillRect(x,g.wb-g.hp*.32,w,g.hp*.32);
 cx.fillStyle='rgba(255,255,255,.12)';cx.fillRect(x,g.wb-g.hp*.32,w,2);
 cx.restore();
 // qor/muz pol
 gr=cx.createLinearGradient(0,g.wb,0,g.fl);gr.addColorStop(0,'#f4f9ff');gr.addColorStop(1,'#a9c3ee');
 cx.fillStyle=gr;rr(x,g.wb,w,g.floorH,12,false,true);cx.fill();
 cx.fillStyle='rgba(60,90,160,.25)';cx.fillRect(x,g.wb,w,2);
 cx.strokeStyle='rgba(255,255,255,.55)';cx.lineWidth=1;
 for(let i=0;i<=K*2;i++){const px=g.x0+i*g.us/2;cx.beginPath();cx.moveTo(px,g.wb+2);cx.lineTo(px+(px-W/2)*.12,g.fl-1);cx.stroke()}
}
function doorBack(g,cxm,d){
 const w=g.dw,h=g.dh,y=g.wb-h,o=EASE.io(d.open);
 let gr=cx.createLinearGradient(0,y-5,0,g.wb);gr.addColorStop(0,'#d9ab70');gr.addColorStop(1,'#8d6236');
 cx.fillStyle=gr;rr(cxm-w/2-4,y-5,w+8,h+5,6,true,false);cx.fill();
 cx.save();cx.beginPath();cx.rect(cxm-w/2,y,w,h);cx.clip();
 cx.fillStyle='#0c0706';cx.fillRect(cxm-w/2,y,w,h);
 gr=cx.createRadialGradient(cxm,g.wb-h*.12,2,cxm,g.wb-h*.12,h*.95);gr.addColorStop(0,`rgba(255,226,160,${.95*o})`);gr.addColorStop(.55,`rgba(255,170,80,${.45*o})`);gr.addColorStop(1,'rgba(255,170,80,0)');
 cx.fillStyle=gr;cx.fillRect(cxm-w/2,y,w,h);cx.restore();
 // chiroq: ochiq — yashil, yopiq — qizil
 cx.fillStyle=o>.5?'#7dffa0':'#ff6b6b';cx.shadowColor=cx.fillStyle;cx.shadowBlur=6;cx.beginPath();cx.arc(cxm,y-12,2.6,0,7);cx.fill();cx.shadowBlur=0;cx.shadowColor='transparent';
 // eshik oldidagi issiq nur (pol ustida)
 if(o>0){gr=cx.createRadialGradient(cxm,g.wb+g.floorH*.4,2,cxm,g.wb+g.floorH*.4,g.us*1.3);gr.addColorStop(0,`rgba(255,225,150,${.55*o})`);gr.addColorStop(1,'rgba(255,225,150,0)');
  cx.save();cx.beginPath();cx.rect(2,g.wb,W-4,g.floorH);cx.clip();cx.fillStyle=gr;cx.fillRect(cxm-g.us*1.4,g.wb,g.us*2.8,g.floorH);cx.restore()}
}
function doorLeaf(g,cxm,d,side){
 const w=g.dw,h=g.dh,top=g.wb-h,bot=g.wb,o=EASE.io(d.open),a=o*1.48,dir=side==='L'?1:-1;
 const hx=cxm-dir*w/2,fx=hx+dir*w*Math.cos(a),sa=Math.sin(a),tf=top-h*.1*sa,bf=bot+h*.04*sa;
 const P=(t,u)=>[hx+(fx-hx)*t,(top+(tf-top)*t)+((bot+(bf-bot)*t)-(top+(tf-top)*t))*u];
 const poly=(t0,t1,u0,u1)=>{cx.beginPath();[[t0,u0],[t1,u0],[t1,u1],[t0,u1]].forEach(([t,u],i)=>{const[X,Y]=P(t,u);i?cx.lineTo(X,Y):cx.moveTo(X,Y)});cx.closePath()};
 let gr=cx.createLinearGradient(hx,0,fx+(Math.abs(fx-hx)<1?dir:0),0);gr.addColorStop(0,'#a8733f');gr.addColorStop(1,'#7a4f29');
 poly(0,1,0,1);cx.fillStyle=gr;cx.fill();
 cx.fillStyle=`rgba(0,0,0,${.38*o})`;cx.fill();
 cx.strokeStyle='rgba(0,0,0,.45)';cx.lineWidth=1.2;cx.stroke();
 cx.strokeStyle='rgba(0,0,0,.22)';cx.lineWidth=1;
 for(const t of [1/3,2/3]){const[x1,y1]=P(t,0),[x2,y2]=P(t,1);cx.beginPath();cx.moveTo(x1,y1);cx.lineTo(x2,y2);cx.stroke()}
 poly(.12,.88,.1,.9);cx.fillStyle='rgba(255,255,255,.06)';cx.fill();cx.strokeStyle='rgba(0,0,0,.3)';cx.stroke();
 if(o<.92){const[X,Y]=P(.84,.52),rg=cx.createRadialGradient(X-1,Y-1,.5,X,Y,3.4);rg.addColorStop(0,'#fff2b0');rg.addColorStop(1,'#b8861f');cx.fillStyle=rg;cx.beginPath();cx.arc(X,Y,3,0,7);cx.fill()}
 // petlalar
 cx.fillStyle='#3a2a18';for(const u of [.14,.84]){const[X,Y]=P(0,u);cx.fillRect(X-1.5,Y-3,3,6)}
}
/* Pingvin: kadrdagi birlik = pingvin bo'yi. Tana, qorin, bosh, ko'z, tumshuq, qanot, oyoq — hammasi gradient bilan. */
function flipper(d,ang,L){
 cx.save();cx.translate(d*.285,-.6);cx.rotate(d*ang);
 const gr=cx.createLinearGradient(-.06,0,.06,0);gr.addColorStop(0,'#0b1018');gr.addColorStop(.5,'#2c3d55');gr.addColorStop(1,'#0b1018');
 cx.beginPath();cx.moveTo(-.04,-.01);cx.bezierCurveTo(-.07,.1,-.06,L*.72,0,L);cx.bezierCurveTo(.06,L*.72,.07,.1,.04,-.01);cx.closePath();
 cx.fillStyle=gr;cx.fill();cx.strokeStyle='rgba(0,0,0,.55)';cx.lineWidth=.007;cx.stroke();
 cx.strokeStyle='rgba(150,190,240,.22)';cx.lineWidth=.008;cx.beginPath();cx.moveTo(-d*.02,.03);cx.quadraticCurveTo(-d*.035,L*.5,-d*.004,L*.9);cx.stroke();
 cx.restore();
}
function foot(dx,lift){
 cx.save();cx.translate(dx,-.014-lift);cx.rotate(dx*.5);
 const gr=cx.createLinearGradient(0,-.04,0,.045);gr.addColorStop(0,'#ffb347');gr.addColorStop(1,'#d9560f');
 cx.fillStyle=gr;cx.beginPath();cx.ellipse(0,0,.105,.042,0,0,7);cx.fill();cx.strokeStyle='rgba(110,40,0,.55)';cx.lineWidth=.007;cx.stroke();
 cx.beginPath();for(const t of [-.04,0,.04]){cx.moveTo(t,-.002);cx.lineTo(t+.012*Math.sign(t||1),.038)}cx.stroke();cx.restore();
}
function drawPenguin(q,now){
 if(q.al<=.01)return;
 const g=G.geo,s=g.hp*q.sc,wI=q.walkI,sw=Math.sin(q.ph),t=(now-q.st)/1000;
 const cheer=q.state==='cheer',hasP=!!q.p&&(q.state==='hold'||q.state==='wait'||q.state==='emerge');
 const hop=cheer?Math.abs(Math.sin(t*9.5))*.1*Math.max(.3,1-t/1.2):0,bob=Math.abs(sw)*.03*wI;
 cx.save();cx.globalAlpha=q.al;
 const sh=1-hop*1.5;cx.fillStyle='rgba(6,10,30,.34)';cx.beginPath();cx.ellipse(q.x,q.y+s*.012,s*.3*sh,s*.062*sh,0,0,7);cx.fill();
 cx.translate(q.x,q.y-(bob+hop)*s);cx.rotate(sw*.085*wI);
 const br=1+Math.sin(now/620+q.seed)*.011*(1-wI);
 // qanot burchaklari: [chap, o'ng] ichkariga musbat
 let aL,aR,L=.34;
 if(hasP){aL=aR=.37;L=.3}
 else if(cheer){const f=Math.sin(t*22)*.32;aL=-(2.35+f);aR=-(2.35-f)}
 else if(q.state==='retrieve'){aL=aR=.55;L=.32}
 else if(q.state==='empty'){const f=Math.sin(now/330+q.seed)*.06;aL=aR=-.42+f}
 else {aL=-.22+sw*.34*(wI||.2);aR=-.22-sw*.34*(wI||.2)}
 if(hasP&&wI>.05){aL+=sw*.05;aR-=sw*.05}
 cx.save();cx.scale(s,s*br);
 // oyoqlar
 foot(-.11,Math.max(0,sw)*.04*wI);foot(.11,Math.max(0,-sw)*.04*wI);
 // tana
 const body=()=>{cx.beginPath();cx.moveTo(0,-1);
  cx.bezierCurveTo(.13,-1,.2,-.93,.2,-.84);cx.bezierCurveTo(.2,-.76,.17,-.72,.2,-.66);cx.bezierCurveTo(.3,-.58,.34,-.36,.28,-.17);cx.bezierCurveTo(.25,-.07,.14,-.03,0,-.03);
  cx.bezierCurveTo(-.14,-.03,-.25,-.07,-.28,-.17);cx.bezierCurveTo(-.34,-.36,-.3,-.58,-.2,-.66);cx.bezierCurveTo(-.17,-.72,-.2,-.76,-.2,-.84);cx.bezierCurveTo(-.2,-.93,-.13,-1,0,-1);cx.closePath()};
 body();let gr=cx.createLinearGradient(-.32,0,.32,0);gr.addColorStop(0,'#090d14');gr.addColorStop(.38,'#27364c');gr.addColorStop(.7,'#18222f');gr.addColorStop(1,'#080b11');
 cx.fillStyle=gr;cx.fill();
 cx.save();body();cx.clip();
 gr=cx.createRadialGradient(-.09,-.93,.01,-.09,-.93,.34);gr.addColorStop(0,'rgba(140,180,240,.42)');gr.addColorStop(1,'rgba(140,180,240,0)');cx.fillStyle=gr;cx.fillRect(-.4,-1.05,.8,.6);
 // qorin
 cx.beginPath();cx.ellipse(0,-.37,.2,.3,0,0,7);
 gr=cx.createLinearGradient(0,-.68,0,-.07);gr.addColorStop(0,'#ffe3a4');gr.addColorStop(.2,'#fffaf0');gr.addColorStop(.7,'#e5ecf5');gr.addColorStop(1,'#a8b8cc');cx.fillStyle=gr;cx.fill();
 gr=cx.createRadialGradient(-.07,-.48,.01,-.07,-.48,.3);gr.addColorStop(0,'rgba(255,255,255,.7)');gr.addColorStop(1,'rgba(255,255,255,0)');cx.fillStyle=gr;cx.fill();
 cx.strokeStyle='rgba(0,0,0,.28)';cx.lineWidth=.008;cx.stroke();
 cx.restore();
 body();cx.strokeStyle='rgba(0,0,0,.6)';cx.lineWidth=.009;cx.stroke();
 // bosh: yuz qismi qarashga qarab biroz buriladi
 const lk=q.look,tilt=(q.state==='empty'?Math.sin(now/700+q.seed)*.07:0)+lk*.05,happy=cheer;
 cx.save();cx.translate(lk*.034,-.83);cx.rotate(tilt);
 for(const d of [-1,1]){cx.save();cx.translate(d*.14,.045);cx.rotate(d*.3);gr=cx.createLinearGradient(0,-.08,0,.08);gr.addColorStop(0,'#ffe27a');gr.addColorStop(1,'#ff9a2e');cx.fillStyle=gr;cx.globalAlpha=q.al*.92;cx.beginPath();cx.ellipse(0,0,.048,.078,0,0,7);cx.fill();cx.restore()}
 cx.globalAlpha=q.al;
 if(happy){cx.fillStyle='rgba(255,105,150,.5)';for(const d of [-1,1]){cx.beginPath();cx.arc(d*.125,.065,.034,0,7);cx.fill()}}
 // ko'zlar
 const bl=Math.max(0,1-Math.abs(now-q.blinkT-85)/85),dy=hasP?.013:(q.state==='empty'?-.012:0);
 for(const d of [-1,1]){const ex=d*.085;
  if(happy){cx.strokeStyle='#fff';cx.lineWidth=.017;cx.lineCap='round';cx.beginPath();cx.arc(ex,.022,.034,Math.PI*1.05,Math.PI*1.95);cx.stroke()}
  else{
   cx.fillStyle='#fdfdff';cx.beginPath();cx.ellipse(ex,0,.049,.053*(1-bl*.92)+.002,0,0,7);cx.fill();
   if(bl<.6){const px=ex+lk*.014,py=dy;cx.fillStyle='#07090d';cx.beginPath();cx.arc(px,py,.029,0,7);cx.fill();
    cx.fillStyle='#fff';cx.beginPath();cx.arc(px-.009,py-.011,.0105,0,7);cx.fill();cx.globalAlpha=q.al*.7;cx.beginPath();cx.arc(px+.01,py+.011,.005,0,7);cx.fill();cx.globalAlpha=q.al}
  }
 }
 // tumshuq
 const op=happy?clamp01(Math.sin(t*14)*.5+.7):0;
 if(op>0){cx.fillStyle='#4a0d12';cx.beginPath();cx.ellipse(0,.085+op*.012,.042,.03*op+.008,0,0,7);cx.fill();cx.fillStyle='#ff7d8a';cx.beginPath();cx.ellipse(0,.1+op*.012,.022,.012*op+.003,0,0,7);cx.fill()}
 cx.save();cx.translate(0,-op*.012);
 gr=cx.createLinearGradient(0,.0,0,.13);gr.addColorStop(0,'#ffc766');gr.addColorStop(1,'#e2601a');cx.fillStyle=gr;
 cx.beginPath();cx.moveTo(-.058,.035);cx.quadraticCurveTo(0,.0,.058,.035);cx.quadraticCurveTo(.037,.105,0,.122);cx.quadraticCurveTo(-.037,.105,-.058,.035);cx.closePath();cx.fill();
 cx.strokeStyle='rgba(110,40,0,.55)';cx.lineWidth=.006;cx.stroke();
 cx.fillStyle='rgba(255,255,255,.5)';cx.beginPath();cx.ellipse(-.014,.04,.02,.008,-.3,0,7);cx.fill();
 cx.fillStyle='rgba(90,30,0,.6)';for(const d of [-1,1]){cx.beginPath();cx.arc(d*.017,.052,.0055,0,7);cx.fill()}
 cx.restore();cx.restore();
 cx.restore(); // s-masshtab
 // bo'lak qanotlarda — qorin oldida
 if(hasP){
  const k=q.pop?clamp01((now-q.pop)/420):1,pk=k<1?Math.max(.01,EASE.back(k)):1;
  cx.save();cx.translate(0,-s*.4);if(k<1)cx.translate(0,-Math.sin(Math.PI*k)*s*.08);
  piece(q.p,0,0,g.ps*q.sc*pk,0);cx.restore();
 }
 cx.save();cx.scale(s,s);flipper(-1,aL,L);flipper(1,aR,L);cx.restore();
 cx.restore();
}
function drawEmoji(e,now){
 const g=G.geo,k=(now-e.t0)/1500,t=(now-e.t0)/1000;
 const pop=EASE.back(clamp01(t/.35)),rise=EASE.out(clamp01(k))*g.hp*.55,al=k<.65?1:1-(k-.65)/.35,sz=g.hp*.62*pop;
 cx.save();cx.globalAlpha=Math.max(0,al);
 // yaltiroq yulduzchalar
 cx.fillStyle='#ffe98a';for(let i=0;i<7;i++){const a=e.r+i*Math.PI*2/7,rad=g.hp*(.18+.5*EASE.out(clamp01(t/.9))),sx=e.x+Math.cos(a)*rad,sy=e.y-rise*.6+Math.sin(a)*rad*.8,z=g.hp*.045*(1-clamp01(t/1.1));
  cx.beginPath();cx.moveTo(sx,sy-z*1.6);cx.lineTo(sx+z*.5,sy-z*.5);cx.lineTo(sx+z*1.6,sy);cx.lineTo(sx+z*.5,sy+z*.5);cx.lineTo(sx,sy+z*1.6);cx.lineTo(sx-z*.5,sy+z*.5);cx.lineTo(sx-z*1.6,sy);cx.lineTo(sx-z*.5,sy-z*.5);cx.closePath();cx.fill()}
 cx.translate(e.x,e.y-rise);cx.rotate(Math.sin(t*5)*.12);
 cx.font=`${Math.max(1,sz)}px "Apple Color Emoji","Segoe UI Emoji","Noto Color Emoji",system-ui,sans-serif`;cx.textAlign='center';cx.textBaseline='middle';cx.shadowColor='rgba(0,0,0,.35)';cx.shadowBlur=8;cx.fillText(e.ch,0,0);
 cx.restore();
}
function drawTray(){
 const now=performance.now(),dt=Math.min(.05,G.tickT?(now-G.tickT)/1000:0);G.tickT=now;
 const g=G.geo;if(!g)return;
 updTray(now,dt);
 drawRoom(g);doorBack(g,g.lx,G.dL);doorBack(g,g.rx,G.dR);doorLeaf(g,g.lx,G.dL,'L');doorLeaf(g,g.rx,G.dR,'R');
 [...G.pen,...G.out.filter(q=>q.state==='enter')].forEach(q=>drawPenguin(q,now));
 G.out.filter(q=>q.state==='leave').forEach(q=>drawPenguin(q,now));
 // noto'g'ri qo'yilgan bo'lak pingvin qo'liga uchib qaytadi
 G.pen.forEach(q=>{if(q.state!=='retrieve')return;
  const r=q.ret,k=clamp01((now-r.t0)/r.dur),e=EASE.io(k),hx=q.x,hy=q.y-g.hp*.4*q.sc;
  piece(q.p,lerp(r.x0,hx,e),lerp(r.y0,hy,e)-Math.sin(Math.PI*k)*g.hp*.35,lerp(r.s0,g.ps*q.sc,e),1-k)});
 G.emo.forEach(e=>drawEmoji(e,now));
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
 drawTray();
 if(G.peek>Date.now())cx.drawImage(gameImg,B.x,B.y,B.w,B.h);
 if(drag)piece(drag.p,drag.x,drag.y,cell*G.z,1);
}
const xy=e=>{const r=cv.getBoundingClientRect();return{x:e.clientX-r.left,y:e.clientY-r.top}};
cv.onpointerdown=e=>{
 if(!G||G.over||drag||pan)return;const m=xy(e);
 const pn=hitPenguin(m);
 if(pn){drag={pn,p:pn.p,id:e.pointerId,x:m.x,y:m.y};pn.state='empty';pn.st=performance.now();beep(440)}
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
 const {pn,p,x,y}=drag;drag=null;
 if(x>=B.x&&x<=B.x+B.w&&y>=B.y&&y<=B.y+B.h){
  const bx=(x-B.x-G.ox)/G.z,by=(y-B.y-G.oy)/G.z;
  if(Math.hypot(bx-(p.x+.5)*cell,by-(p.y+.5)*cell)<cell*.45){
   // to'g'ri: bo'lak joyiga o'tiradi, pingvin tepasidan stiker chiqadi va u chap eshikdan chiqib ketadi
   p.ok=true;p.flash=Date.now()+500;beep(660,990);try{tg.HapticFeedback.impactOccurred('light')}catch(_){}
   penguinCheer(pn,performance.now());
   if(G.P.every(q=>q.ok))win(p);
   return;
  }
  beep(180);try{tg.HapticFeedback.notificationOccurred('error')}catch(_){}
  penguinReturn(pn,x,y,true);return; // xato: bo'lak pingvinga qaytadi
 }
 penguinReturn(pn,x,y,false);
};
cv.onpointercancel=()=>{if(drag)penguinReturn(drag.pn,drag.x,drag.y,false);drag=pan=null};
$('peek').onclick=()=>{if(G)G.peek=Date.now()+2000};
$('mix').onclick=()=>{if(G&&!G.over){shuffle();reassignPieces()}};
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
 drawTray();                                         // oxirgi pingvin ham stiker bilan chiqib ketadi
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
