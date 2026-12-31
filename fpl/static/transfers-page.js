/* Transfers: who is in your 15 for an upcoming gameweek. The lineup itself is set on Pick Team. */
if(/tab=pitch/.test(location.hash))location.replace("/pick"+(hashGw()?"#gw="+hashGw():""));   // old links
let data=null,BASE=null,LEDGER={};
let TAB=/tab=history/.test(location.hash)?"history":"suggest";
function showTab(t){
  TAB=t;const hist=t==="history";
  ["stripw","gwbar","gwtags","made"].forEach(i=>$(i).style.display=hist?"none":"");
  $("pane-hist").hidden=!hist;$("pane-suggest").hidden=hist;
  document.querySelectorAll("#tabs .tab").forEach(b=>b.classList.toggle("on",b.dataset.tab===t));
  history.replaceState(null,"",hist?"#tab=history":data?`#gw=${data.gw}`:location.pathname);
  if(hist)loadHistory();else if(data)render()}
function render(){
  if(data.plan)LEDGER=Object.fromEntries(data.plan.ledger.map(r=>[r.gw,r]));
  drawStrip(data,true,LEDGER);TX.render();decisions()}
/* ---------- this week's two calls: a transfer or not, and the Free Hit ---------- */
const DEC={},OPEN={};let decWait=0;
const decKey=()=>data.gw+"|"+JSON.stringify([P.transfers,P.chips]);
function decisions(){
  const el=$("decs");
  if(!data||data.mode!=="projected"||data.gw!==data.current_gw+1){el.innerHTML="";return}
  const k=data.gw,key=decKey(),d=DEC[key];
  const ch=(P.chips.find(c=>c.gw===k)||{}).chip;
  if(ch==="freehit"||ch==="wildcard"){el.innerHTML="";return}       // the chip is chosen: advice about one normal transfer would contradict it
  if(d===undefined){                     // judged with your plan and chip as they are now; wait for you to stop changing them
    clearTimeout(decWait);decWait=setTimeout(()=>{if(!data||key!==decKey()||DEC[key]!==undefined)return;DEC[key]=null;
      post("/api/decision/transfers",{gw:k,transfers:P.transfers,chips:P.chips}).then(j=>{
        DEC[key]=j;
        decisions()
      }).catch(e=>{
        DEC[key]={error:e.message};
        decisions()
      })},Object.keys(DEC).length?1200:0)}
  if(!d){el.innerHTML=FPL.deciding(`Transfers · GW${k}`);return}
  if(d.error){el.innerHTML=`<div class="card err">${esc(d.error)}</div>`;return}
  const t=d.transfer,planned=P.transfers.some(x=>x.gw===k);
  const add=t.has_moves&&!planned?'<button class="btn pri" data-dec-apply>Add to my plan</button>':t.verdict==="change"&&t.has_moves?'<button class="btn" data-dec-apply>Use this instead</button>':"";
  el.innerHTML=FPL.decision(t,{action:add,open:OPEN.tr,id:"tr"})+(d.freehit?FPL.decision(d.freehit,{action:'<a class="btn" href="/strategy">Chips</a>',open:OPEN.fh,id:"fh"}):"");
}
document.addEventListener("toggle",e=>{if(e.target.dataset&&e.target.dataset.dec)OPEN[e.target.dataset.dec]=e.target.open},true);
document.addEventListener("click",e=>{
  if(!e.target.closest("[data-dec-apply]"))return;
  const d=DEC[decKey()],n=P.transfers.filter(t=>t.gw===data.gw).length;if(n&&!confirm(`This replaces the ${n} transfer${n>1?"s":""} you planned for GW${data.gw}. Continue?`))return;P.transfers=P.transfers.filter(t=>t.gw!==data.gw).concat(d.transfer.apply.transfers);savePlan();TX.reset();load(data.gw);
});
/* ---------- transfers already confirmed on FPL (FPL publishes them only after the deadline) ---------- */
async function loadMade(){
  const el=$("made");
  if(!data||data.mode!=="projected"||data.gw!==data.current_gw+1){el.innerHTML="";return}
  const r=await fetch("/api/made"+(TEAM?`?team_id=${encodeURIComponent(TEAM)}`:"")).then(r=>r.ok?r.json():null).catch(()=>null);
  if(!r||!data||data.gw!==r.gw){el.innerHTML="";return}
  el.innerHTML=r.moves.length?`<div class="card" style="padding:10px 14px;margin-bottom:12px;font-size:13px">✓ <b>Made on FPL for GW${r.gw}:</b> ${r.moves.map(m=>`${esc(m.out_name)} → ${esc(m.in_name)}`).join(", ")} <button class="btn sm" id="made-clear">Undo</button></div>`:"";
}
async function markMade(body){
  try{
    if(!body.clear&&!confirm(`Only do this once you have confirmed ${body.transfers.length>1?"these transfers":"this transfer"} on the FPL site. Continue?`))return;
    const r=await post("/api/made",body);
    if(!body.clear)P.transfers=P.transfers.filter(t=>t.gw!==body.gw);
    else P.transfers.push(...(r.undone||[]).filter(u=>!P.transfers.some(t=>t.gw===r.gw&&t.out===u.out)).map(u=>({gw:r.gw,out:u.out,in:u.in})));     // undo: back to planned
    savePlan();
    TR={};Object.keys(DEC).forEach(k=>delete DEC[k]);await load(data.gw)
  }catch(e){$("err").innerHTML=`<div class="card err">${esc(e.message)}</div>`}
}
document.addEventListener("click",e=>{
  if(e.target.closest("#made-clear"))return markMade({clear:true});
});
async function load(g){
  $("err").innerHTML="";document.body.style.cursor="progress";
  try{
    const d=await getPitch(g);
    if(d.mode!=="projected"){if(g)return location.replace("/team#gw="+g);return load(d.current_gw+1)}
    data=d;BASE=null;
    if(P.transfers.some(t=>t.gw===d.gw)||P.chips.some(c=>c.gw===d.gw))
      BASE=await post("/api/pitch",{gw:d.gw,transfers:P.transfers.filter(t=>t.gw!==d.gw),chips:P.chips.filter(c=>c.gw!==d.gw)}).catch(()=>null);
    showTab(TAB);loadMade();
    return true;
  }catch(e){
    if(!data)$("sugtab").innerHTML="";
    $("err").innerHTML=`<div class="card err">${esc(e.message)}${hasPlan()?' <button class="btn sm" id="reset">Reset plan</button>':""}</div>`;
    return false
  }
  finally{document.body.style.cursor=""}
}
wireStrip(load,()=>data,d=>d.current_gw+1);
document.addEventListener("click",e=>{
  const tb2=e.target.closest("#tiers button");if(tb2){
    TIER=Number(tb2.dataset.tier);
    localStorage.setItem("fpl-tier",TIER);
    loadTier();
    return TX.refresh()
  }
  const rk=e.target.closest("#risk button");if(rk){RISK=rk.dataset.risk;return TX.render()}
  const tb=e.target.closest("#tabs .tab");if(tb)return showTab(tb.dataset.tab);
  const rm=e.target.closest("[data-rm]");if(rm){P.transfers.splice(Number(rm.dataset.rm),1);savePlan();TX.reset();return load(data.gw)}
  const cb=e.target.closest("[data-chip]");if(cb&&!cb.disabled)return TX.toggleChip(cb.dataset.chip);
  const th=e.target.closest(".tk th[data-gw]");if(th)return load(Number(th.dataset.gw));
  if(e.target.closest("#reset")){P={transfers:[],chips:[]};savePlan();TX.reset();load(data&&data.gw)}
});
addEventListener("hashchange",()=>{
  if(/tab=history/.test(location.hash))return showTab("history");
  const g=hashGw();
  if(TAB==="history")showTab("suggest");
  if(g&&data&&g!==data.gw)load(g)
});
if(TAB==="history")showTab("history");
boot().then(()=>load(hashGw()));
