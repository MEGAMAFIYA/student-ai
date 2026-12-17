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
function fmt(ms){let t=Math.max(0,ms)/1000;return String(Math.floor(t/60)).padStart(2,'0')+':'+String(Math.floor(t%60)).padStart(2,'0')+'.'+Math.floor(t%1*10)}
function renderRanking(){const el=$('ranking');el.innerHTML='';if(!data.ranking.length){el.textContent='Hozircha tugatganlar yo‘q';return}data.ranking.forEach((p,i)=>{const d=document.createElement('div');d.className='row'+(tg?.initDataUnsafe?.user?.id===p.user_id?' me':'');const a=document.createElement('b'),b=document.createElement('span'),c=document.createElement('strong');a.textContent=['🥇','🥈','🥉'][i]||`${i+1}.`;b.textContent=p.name;c.textContent=fmt(p.time_ms);d.append(a,b,c);el.append(d)})}
function updateProgress(){const done=document.querySelectorAll('.cell[data-done="1"]').length;$('progress').textContent=`${done}/${cols*rows}`}
function makeGame(){order=Array.from({length:cols*rows},(_,i)=>i);for(let i=order.length-1;i>0;i--){let j=Math.random()*(i+1)|0;[order[i],order[j]]=[order[j],order[i]]}const board=$('board'),tray=$('tray');board.innerHTML='';tray.innerHTML='';board.style.gridTemplateColumns=`repeat(${cols},1fr)`;for(let i=0;i<cols*rows;i++){const c=document.createElement('div');c.className='cell';c.dataset.slot=i;c.addEventListener('pointerup',()=>{if(drag!==null)place(drag,i)});board.append(c)}order.forEach((piece,index)=>{const el=document.createElement('div');el.className='piece';el.dataset.piece=piece;el.style.backgroundImage=`url("${image}")`;el.style.backgroundSize=`${cols*100}% ${rows*100}%`;const x=piece%cols,y=Math.floor(piece/cols);el.style.backgroundPosition=`${cols===1?0:x/(cols-1)*100}% ${rows===1?0:y/(rows-1)*100}%`;el.addEventListener('pointerdown',e=>{drag=piece;el.style.opacity='.45'});el.addEventListener('pointerup',()=>{el.style.opacity='1'});tray.append(el)});updateProgress()}
function place(piece,slot){const cell=qs(`.cell[data-slot="${slot}"]`);if(!cell||cell.dataset.done==='1')return;if(piece!==slot)return;cell.style.backgroundImage=`url("${image}")`;cell.style.backgroundSize=`${cols*100}% ${rows*100}%`;const x=piece%cols,y=Math.floor(piece/cols);cell.style.backgroundPosition=`${cols===1?0:x/(cols-1)*100}% ${rows===1?0:y/(rows-1)*100}%`;cell.dataset.done='1';const el=qs(`.piece[data-piece="${piece}"]`);el?.remove();drag=null;updateProgress();if(document.querySelectorAll('.cell[data-done="1"]').length===cols*rows)finish()}
function startClock(ms=0){startedAt=Date.now()-ms;clearInterval(tick);tick=setInterval(()=>$('timer').textContent=fmt(Date.now()-startedAt),100)}
async function finish(){clearInterval(tick);try{data=await api('POST',{action:'finish'});$('play').hidden=true;$('result').hidden=false;$('mytime').textContent='Sizning vaqtingiz: '+fmt(data.elapsed_ms);renderRanking()}catch(e){$('status').textContent=e.message}}
async function refresh(){try{data=await api();renderRanking()}catch(e){}}
function showDiag(){let d=$('diag');if(!d){d=document.createElement('small');d.id='diag';d.style.cssText='display:block;margin-top:12px;opacity:.6;font-size:11px;word-break:break-word';$('app').append(d)}d.textContent=diagText()}
async function initApp(){if(!rid){$('status').textContent='Xona havolasi noto‘g‘ri';showDiag();return}initData=await waitInitData();if(!getInitData()){ $('status').textContent='Telegram ma’lumoti topilmadi. Puzzle’ni chatdagi “🧩 O‘yinni boshlash” tugmasi orqali, Telegram ichida oching (brauzerda emas).';showDiag();return}try{data=await api();cols=data.cols;rows=data.rows;image=data.image;const im=new Image();im.onload=()=>{$('status').textContent='Do‘stlaringiz bilan bir xil suratni yig‘ing';$('intro').hidden=false;$('preview').src=image;$('size').textContent=`${cols} × ${rows} — ${cols*rows} bo‘lak`;if(data.finished){$('intro').hidden=true;$('result').hidden=false;$('mytime').textContent='Eng yaxshi vaqtingiz: '+fmt(data.elapsed_ms);renderRanking()}else if(data.started){$('intro').hidden=true;$('play').hidden=false;makeGame();startClock(data.elapsed_ms)}};im.onerror=()=>$('status').textContent='Rasmni yuklab bo‘lmadi';im.src=image;setInterval(refresh,5000)}catch(e){$('status').textContent=e.message}}
$('begin').onclick=async()=>{try{data=await api('POST',{action:'start'});$('intro').hidden=true;$('play').hidden=false;makeGame();startClock(0)}catch(e){$('status').textContent=e.message}};
$('again').onclick=async()=>{try{data=await api('POST',{action:'replay'});$('result').hidden=true;$('play').hidden=false;makeGame();data=await api('POST',{action:'start'});startClock(0)}catch(e){$('status').textContent=e.message}};
initApp();
