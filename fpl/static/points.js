/* Points: how your side did in the current and past gameweeks. Upcoming ones live on Pick Team and Transfers. */
let data=null,TH=null,LIVEPTS=null;
const fxChips=p=>(p.fixtures||[]).map(f=>{
  const[c,t]=FDR[f.fdr]||FDR[3];
  return `<span style="background:${c};color:${t}">${esc(f.opp)} (${f.home?"H":"A"})</span>`
}).join("")||`<span style="background:#444;color:#ddd">–</span>`;

/* ---------- right-hand player list ---------- */
function listHTML(d){
  const past=d.mode==="played";
  const val=p=>p.starter===false?(p.pts||0):(p.total!=null?p.total:(p.pts||0));
  const row=(p,bn)=>`<button class="pr ${bn?"bn":""}" data-id="${p.id}"><span class="who">${FPL.av(p.id,"s")}<span><b>${esc(p.name)}</b>${p.captain?" (C)":p.vice?" (V)":""}${pfl(p.price_flag)}</span></span><span class="pts ${val(p)>=9?"hi":""}">${val(p)}</span><span class="fx">${past?"":fxChips(p)}</span></button>`;
  return `<h3>Starting XI</h3>${d.xi.map(p=>row(p,false)).join("")}<h3>Substitutes</h3>${d.bench.map(p=>row(p,true)).join("")}`;
}
async function loadGwTransfers(){
  const el=$("gwx");if(!el)return;
  const rl0=document.getElementById("rail-gwx");
  if(!data||data.mode==="projected"){el.innerHTML="";if(rl0)rl0.innerHTML="";return}
  if(!TH){try{const r=await fetch("/api/transfers"+(TEAM?`?team_id=${encodeURIComponent(TEAM)}`:""));TH=r.ok?await r.json():null}catch(e){TH=null}}
  if(!TH){el.innerHTML="";if(rl0)rl0.innerHTML="";return}
  if(!data||data.mode==="projected")return;
  const g=(TH.groups||[]).find(x=>x.gw===data.gw);
  const head=`<div class="ctl" style="margin:0 0 6px"><b>Transfers in GW${data.gw}</b>${g?`<span class="tag ${g.gain>=0?"good":"bad"}" >${g.gain>=0?"+":""}${g.gain} pts</span>${g.hit?`<span class="tag bad">−${g.hit} hit</span>`:""}`:""}<span class="sp"></span><a class="btn go" href="/transfers#tab=history">History ›</a></div>`;
  const rl=document.getElementById("rail-gwx");
  if(rl)rl.innerHTML=`<div class="rl-tx"><div class="h"><b>Transfers in GW${data.gw}</b>${g?`<span class="tag ${g.gain>=0?"good":"bad"}" >${g.gain>=0?"+":""}${g.gain}</span>${g.hit?`<span class="tag bad">−${g.hit}</span>`:""}`:""}</div>${g?g.moves.map(m=>`<div class="m"><span class="p o">${FPL.av(m.out.id,"s")}<span class="t">${esc(m.out.name)}</span></span><b class="g ${m.gain>=0?"pos":"neg"}">${m.gain>=0?"+":""}${m.gain}</b><span class="p n">${FPL.av(m.in.id,"s")}<span class="t">${esc(m.in.name)}</span></span></div>`).join(""):'<p class="mut" style="margin:0;font-size:12px">None this gameweek.</p>'}<a href="/transfers#tab=history">All history ›</a></div>`;
  el.innerHTML=g?`<div class="card">${head}${g.moves.map(m=>`<div class="optmv"><span class="who">${FPL.av(m.out.id,"s")}<span>${esc(m.out.name)} <span class="mut">${esc(m.out.team)}</span></span></span><span class="arr">→</span><span class="who">${FPL.av(m.in.id,"s")}<b>${esc(m.in.name)}</b> <span class="mut">${esc(m.in.team)}</span></span><b class="${m.gain>=0?"pos":"neg"}">${m.gain>=0?"+":""}${m.gain}</b></div>`).join("")}<p class="mut" style="margin:6px 0 0;font-size:12px">${g.made>g.moves.length?`The changes that counted, from ${g.made} moves made before the deadline. `:""}Gain = points the new player scored minus the one sold, over the weeks you held them.</p></div>`:`<div class="card">${head}<p class="mut" style="margin:0">No transfers were made this gameweek.</p></div>`}
function render(){
  const d=data;
  if(d.mode==="live"&&d.summary)LIVEPTS={gw:d.gw,points:d.summary.points};
  drawStrip(d,false,{},LIVEPTS);
  $("stats").innerHTML=FPL.stats(d);
  $("pitchwrap").innerHTML=FPL.pitch(d.xi,d.bench,"points",{after:p=>pfl(p.price_flag)});
  $("plist").innerHTML=listHTML(d);
  loadGwTransfers();
}
async function load(g){
  $("err").innerHTML="";document.body.style.cursor="progress";
  try{
    const d=await getJSON(`/api/pitch?${g?`gw=${g}&`:""}${teamQ("")}`);
    if(d.mode==="projected"){if(g&&location.hash)return location.replace("/pick#gw="+g);return load(d.current_gw)}
    data=d;history.replaceState(null,"",`#gw=${d.gw}`);render();
  }catch(e){if(!data)$("stats").innerHTML="";$("err").innerHTML=`<div class="card err">${esc(e.message)}</div>`}
  finally{document.body.style.cursor=""}
}
/* ---------- the weekly review against the top 10k (written by the server after each gameweek) ---------- */
function reviewCard(r){
  const t=r.totals,d=v=>`<b class="${v>=0?"pos":"neg"}">${v>=0?"+":"−"}${Math.abs(Math.round(v))}</b>`;
  const kv=(k,v)=>`<span class="mut">${k}</span>${d(v)}`;
  const rows=list=>list.map(x=>`<div class="rv"><span><b>${esc(x.name)}</b> <small class="mut">${x.note}</small></span><b>${x.val}</b></div>`).join("");
  const cost=r.cost.slice(0,5).map(x=>({name:x.name,note:`you started ${x.your_weeks} wk · top 10k ${x.top_share}%`,val:d(x.diff)}));
  const miss=r.now.missing.slice(0,5).map(x=>({name:x.name,note:`£${x.price}m · next five ${x.next5}`,val:`${x.top_share}%`}));
  return `<div class="card"><div class="ctl" style="margin:0 0 6px"><b>Season review to GW${r.gw}</b><span class="sp"></span><span class="mut" style="font-size:12px">against ${r.managers} top-10k managers</span></div>
  <p style="margin:0 0 8px">Total points: you <b>${t.points.you}</b>, they average <b>${Math.round(t.points.top)}</b> (${d(t.points.you-t.points.top)}).</p>
  <div class="kv2">${kv("Starting eleven",t.xi.you-t.xi.top)}${kv("Captain",t.captain.you-t.captain.top)}${kv("Chips",t.chip.you-t.chip.top)}${kv("Hits",t.hits.top-t.hits.you)}${Object.entries(r.positions).map(([p,v])=>kv(`${p} in your eleven`,v.you-v.top)).join("")}</div>
  <div class="obh">Cost you most</div>${rows(cost)}
  <div class="obh">They hold, you don't (share of the top 10k)</div>${rows(miss)||'<p class="mut">None.</p>'}
  <p class="mut" style="margin:8px 0 0;font-size:12px">Managers at the top got there partly by luck, so read single players with care.</p></div>`;
}
FPL.swr("/api/review",r=>{$("review").innerHTML=r&&r.totals?reviewCard(r):""}).catch(()=>{});
wireStrip(load,()=>data,d=>d.current_gw);
document.addEventListener("click",e=>{const b=e.target.closest(".pc,.pr");if(b&&b.dataset.id)FPL.openPlayer(Number(b.dataset.id),{data,team:TEAM})});
addEventListener("hashchange",()=>{const g=hashGw();if(g&&data&&g!==data.gw)load(g)});
setInterval(async()=>{          // current GW: keep points fresh without a reload
  if(document.hidden||!data||data.mode!=="live"||document.querySelector("dialog[open]"))return;
  try{const d=await getJSON(`/api/pitch?gw=${data.gw}${teamQ("&")}`);if(d.gw===data.gw&&d.mode==="live"){data=d;render()}}catch(e){}
},60000);
load(hashGw());
