/* Local, static night scene. No data, model, remote assets or animation. */
function night() {
  const sky = document.getElementById('horizon');
  if (!sky) return;
  const w = sky.clientWidth, h = sky.clientHeight;
  if (!w || !h) return;
  const scale = Math.min(2, window.devicePixelRatio || 1);
  sky.width = w * scale; sky.height = h * scale;
  const ctx = sky.getContext('2d');
  ctx.scale(scale,scale);
  let seed = 34;
  function noise() { seed = seed * 16807 % 2147483647; return seed / 2147483647; }
  const glow = ctx.createRadialGradient(w*.41,h*.84,0,w*.41,h*.84,w*.53);
  glow.addColorStop(0,'#1d3549'); glow.addColorStop(.45,'#0b1929'); glow.addColorStop(1,'#040811');
  ctx.fillStyle=glow; ctx.fillRect(0,0,w,h);
  for (let i=0; i<w*4; i++) {
    const x=noise()*w, y=noise()*h;
    ctx.fillStyle='rgba(192,211,230,'+noise()*.12+')'; ctx.fillRect(x,y,1,1);
  }
  for (let i=0;i<5;i++){
    ctx.fillStyle=['#102337','#0e1d2d','#091421','#07101a','#040913'][i];
    ctx.beginPath();ctx.moveTo(0,h);
    for(let x=0;x<=w+2;x+=2){
      const y=h*(.735+i*.029)+Math.sin(x*.008+i*3)*6+Math.cos(x*.017+i)*3+noise();
      ctx.lineTo(x,y);
    }
    ctx.lineTo(w,h);ctx.fill();
  }
  ctx.shadowColor='#ffb873';ctx.shadowBlur=6;
  for(let i=0;i<52;i++){
    const x=w*.34+i*3.3;
    ctx.fillStyle='rgba(255,207,149,'+noise()*.85+')';
    ctx.fillRect(x,h*.798+Math.sin(i*.16)*1.3,1.9,1.5);
  }
}
night();
window.addEventListener('resize',night);
const sections=[...document.querySelectorAll('details[data-sec]')];
const steps=[...document.querySelectorAll('[data-step]')];
const find=document.getElementById('catalog-search');
function openSection(key) {
  const target=sections.find(d=>d.dataset.sec===key);
  if (!target) return;
  target.open=true;
  steps.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.step===key)));
  target.scrollIntoView({block:'start'});
  (key==='completed' && find ? find : target.querySelector('summary')).focus({preventScroll:true});
}
steps.forEach(b=>b.onclick=()=>openSection(b.dataset.step));
sections.forEach(d=>{
  if(d.querySelector('.current'))d.open=true;
  d.addEventListener('toggle',()=>{
    if(!d.open)steps.find(b=>b.dataset.step===d.dataset.sec)?.setAttribute('aria-pressed','false');
  });
});
if(find){
  const rows=[...find.closest('details').querySelectorAll('.row')];
  const names=rows.map(r=>r.querySelector('.nm').textContent.toLowerCase());
  find.oninput=()=>{
    const terms=find.value.trim().toLowerCase().split(/\s+/);
    let count=0;
    rows.forEach((row,i)=>{
      row.hidden=!terms.every(term=>names[i].includes(term));
      if(!row.hidden)count++;
    });
    document.getElementById('found').textContent=find.value ? '符合 '+count+' 份' : '';
  };
}
if(location.hash==='#catalog')openSection('completed');
document.querySelectorAll('a[href="#catalog"]').forEach(a=>a.onclick=e=>{
  e.preventDefault();openSection('completed');
});
document.querySelectorAll('.count.f').forEach(b=>{
  b.tabIndex=0;b.setAttribute('role','button');
  b.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();b.click();}};
});
const form=document.getElementById('model-form');
if(form){
  const out=document.getElementById('model-result');
  const selects=[...form.querySelectorAll('select')];
  form.onsubmit=async e=>{
    e.preventDefault();
    const changes=Object.fromEntries(selects.filter(s=>s.value!==s.dataset.current).map(s=>[s.name,s.value]));
    if(!Object.keys(changes).length){out.textContent='模型沒有變更，不會送出測試。';return;}
    if(!confirm('只測試有變更的模型，可能產生少量費用。'+(changes.read?'更換讀論文模型會短暫重啟 LightRAG。':'')+'確定繼續？'))return;
    const body={changes,original:Object.fromEntries(selects.map(s=>[s.name,s.dataset.current]))};
    const controls=[...form.querySelectorAll('button:enabled,select:enabled')];
    controls.forEach(el=>el.disabled=true);
    out.textContent='正在測試，通過後才會套用。';
    try{
      const response=await fetch('/api/models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const result=await response.json();
      out.textContent=result.message||result.error||'無法取得結果，請重新整理。';
      if(response.ok)selects.forEach(s=>s.dataset.current=s.value);
      else selects.forEach(s=>s.value=s.dataset.current);
    }catch{out.textContent='連線中斷，請重新整理，核對目前設定。';}
    finally{controls.forEach(el=>el.disabled=false);}
  };
}
