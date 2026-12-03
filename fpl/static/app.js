// Shared bits for every page: service worker + live deadline countdown in the top bar. Exposes window.FPL only.
(function(){
  // Retry transient server hiccups (5xx except 503 "no data yet", or a dropped connection) on read-only API calls.
  const _fetch=window.fetch.bind(window);
  window.fetch=async function(input,init){
    const url=typeof input==="string"?input:(input&&input.url)||"",m=((init&&init.method)||"GET").toUpperCase();
    const safe=url.startsWith("/api/")&&(m==="GET"||/^\/api\/(pitch|strategies|candidates)/.test(url));
    for(let i=0;;i++){
      try{const r=await _fetch(input,init);
        if(!safe||i>=2||r.status<500||r.status===503)return r;
      }catch(e){if(!safe||i>=2)throw e}
      await new Promise(res=>setTimeout(res,400*(i+1)));
    }
  };
  const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const fmtLeft=ms=>{
    if(ms<=0)return "passed";
    const m=Math.floor(ms/60000),d=Math.floor(m/1440),h=Math.floor(m%1440/60),mm=m%60;
    return d?`${d}d ${h}h`:h?`${h}h ${mm}m`:`${mm}m`;
  };
  function tick(el,gw,dl){
    const ms=new Date(dl)-Date.now();
    el.className="dl"+(ms<3600e3?" now":ms<86400e3?" soon":"");
    el.innerHTML=`GW${gw} deadline in <b>${fmtLeft(ms)}</b>`;
    el.title=new Date(dl).toLocaleString([],{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
  }
  fetch("/api/status").then(r=>r.ok?r.json():null).then(s=>{
    const el=document.getElementById("dl");if(!el||!s||!s.deadline)return;
    tick(el,s.next_gw,s.deadline);setInterval(()=>tick(el,s.next_gw,s.deadline),30000);
  }).catch(()=>{});
  if("serviceWorker" in navigator)navigator.serviceWorker.register("/sw.js").catch(()=>{});
  // ---- settings drawer (⚙ in the top bar; also opens on #settings) ----
  const modalHTML=(title,body)=>`<div class="mh"><div class="t"><h2>${title}</h2></div><form method="dialog"><button class="x" aria-label="Close">✕</button></form></div><div class="mb">${body}</div>`;
  document.addEventListener("click",e=>{const d=e.target;if(d&&d.tagName==="DIALOG"&&d.classList.contains("modal")){const r=d.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)d.close()}});
  function drawer(){
    let d=document.getElementById("settings");
    if(!d){d=document.createElement("dialog");d.id="settings";d.className="modal";document.body.appendChild(d);}
    const q=new URLSearchParams(location.search).get("team_id");
    const url="/api/settings"+(q?`?team_id=${encodeURIComponent(q)}`:"");
    d.innerHTML=modalHTML("Settings","<p class=\"mut\">Loading…</p>");d.showModal();
    fetch(url).then(r=>r.json()).then(j=>{
      const ov=j.overrides,dv=j.derived,li=j.last_ingest;
      d.innerHTML=modalHTML("Settings",`<div class="kv"><span class="mut">Team ID</span><span>${esc(j.team_id||"not set")}</span><span class="mut">Data up to</span><span>GW${j.ready_gw}</span></div>
      <h3 style="font-size:14px;margin:16px 0 4px">Bank and free transfers</h3>
      <p class="mut" style="margin:0">Worked out automatically${dv?` (now £${dv.bank.toFixed(1)}m, ${dv.ft} free)`:""}. Override only if they look wrong.</p>
      <div class="row"><label>Bank £m<input id="s-bank" type="number" step="0.1" min="0" value="${ov.bank??""}"></label><label>Free transfers<input id="s-ft" type="number" min="0" max="5" value="${ov.ft??""}"></label></div>
      <div class="row"><button class="btn pri" id="s-save">Save</button><button class="btn" id="s-clear">Use automatic</button><span id="s-msg" class="mut"></span></div>
      <h3 style="font-size:14px;margin:16px 0 4px">Data</h3>
      <p class="mut" style="margin:0 0 8px">${li?`${li.summaries} player histories loaded.`:"No full ingest yet."} Prices and news refresh every 30 minutes; the rest daily at 06:30.</p>
      <div class="row"><button class="btn" id="s-refresh">Refresh prices &amp; news</button></div>`);
      const save=async(b,f)=>{const r=await fetch("/api/settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({bank:b,ft:f})});
        const x=await r.json().catch(()=>({}));if(r.ok){location.reload()}else d.querySelector("#s-msg").textContent=x.detail||"Failed"};
      d.querySelector("#s-save").onclick=()=>save(d.querySelector("#s-bank").value,d.querySelector("#s-ft").value);
      d.querySelector("#s-clear").onclick=()=>save(null,null);
      d.querySelector("#s-refresh").onclick=async e=>{e.target.textContent="Refreshing…";await fetch("/api/refresh",{method:"POST"});location.reload()};
    }).catch(()=>{d.innerHTML=modalHTML("Settings",'<p class="neg">Could not load settings.</p>')});
  }
  document.addEventListener("click",e=>{if(e.target.closest("#gear"))drawer()});
  if(location.hash==="#settings"){history.replaceState(null,"",location.pathname+location.search);addEventListener("DOMContentLoaded",drawer)}
  // ---- player photos / club badges (official Premier League CDN; falls back to a shirt silhouette) ----
  const PH="/img/p/",BD="/img/b/";
  const M=window.META||{p:{},t:{}};
  const shirt=`data:image/svg+xml;utf8,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"><path d="M16 6 6 12l4 10 5-2v22h18V20l5 2 4-10-10-6c-1 4-4 6-8 6s-7-2-8-6z" fill="#7b8494"/></svg>')}`;
  const fb="this.onerror=null;this.src='"+shirt+"'";
  // size: s = 40px thumbnail, l = 110x140 portrait
  const av=(id,size,cls)=>{const m=M.p[id];if(!m||!m[0])return `<img class="av ${size||"s"} ${cls||""}" src="${shirt}" alt="">`;
    return `<img class="av ${size||"s"} ${cls||""}" src="${PH}${m[0]}" alt="" loading="lazy" onerror="${fb}">`};
  const badge=(code,cls)=>code==null?"":`<img class="bd ${cls||""}" src="${BD}${code}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`;
  const badgeOf=id=>{const m=M.p[id];return m?badge(m[1]):""};
  const badgeShort=s=>badge(M.t[s]);
  // stale-while-revalidate for page data: paint the last good copy instantly, then refresh from the server
  async function swr(url,render){
    const key="fpl-c:"+url;let old=null,oldS=null;
    try{oldS=localStorage.getItem(key);old=oldS&&JSON.parse(oldS)}catch(e){}
    if(old)try{render(old,true)}catch(e){old=null;oldS=null}
    const r=await fetch(url),j=await r.json().catch(()=>({}));
    if(!r.ok){if(old)return;throw new Error(j.detail||r.statusText)}
    const sj=JSON.stringify(j);
    if(sj!==oldS){render(j,false);try{localStorage.setItem(key,sj)}catch(e){}}
  }
  // projections are saved, not recomputed on every request: show when they were made and let the user rebuild them
  const ago=iso=>{if(!iso)return "not calculated yet";const m=Math.round((Date.now()-new Date(iso))/6e4);
    return m<2?"just now":m<60?m+" min ago":m<1440?Math.round(m/60)+" h ago":Math.round(m/1440)+" d ago"};
  function proj(el){
    if(typeof el==="string")el=document.getElementById(el);if(!el)return;
    fetch("/api/projections").then(r=>r.json()).then(s=>{
      el.innerHTML=`Projections updated ${ago(s.at)}${s.stale?' · <b style="color:var(--warn)">newer data available</b>':""} <button class="btn" data-recalc style="padding:2px 10px;margin-left:6px">Recalculate</button>`}).catch(()=>{});
  }
  document.addEventListener("click",async e=>{const b=e.target.closest("[data-recalc]");if(!b)return;
    b.disabled=true;b.textContent="Calculating…";
    try{await fetch("/api/projections/refresh",{method:"POST"})}catch(x){}
    Object.keys(localStorage).filter(k=>k.startsWith("fpl-c:")).forEach(k=>localStorage.removeItem(k));location.reload()});
  // ---- player card + pitch (shared by Home and Team) ----
  const FD={1:["#375523","#fff"],2:["#00fc7a","#000"],3:["#e7e7e7","#000"],4:["#ff1751","#fff"],5:["#80072d","#fff"]};
  const rep=(n,e)=>n?(n>3?`<span>${e}×${n}</span>`:e.repeat(n)):"";
  // mode "points": current/past GW, points in a navy strip under the name (0 until a player has points)
  // mode "projected": opponent strip, then projected points
  function pcard(p,mode,o){
    o=o||{};const st=p.stats||{};
    const tagO=o.href?`a href="${o.href(p)}"`:`button data-id="${p.id}"`,tagC=o.href?"a":"button";
    const flag=p.flag||(p.status&&(p.status!=="a"||(p.chance!=null&&p.chance<100))?(p.chance===0||["i","s","u"].includes(p.status)?"red":"amber"):null);
    let bottom;
    if(mode==="projected"){
      const fx=(p.fixtures||[]).map(f=>{const[c,t]=FD[f.fdr]||FD[3];return `<span style="background:${c};color:${t}">${esc(f.opp)} (${f.home?"H":"A"})</span>`}).join("")||`<span style="background:#444;color:#ddd">BLANK</span>`;
      bottom=`<div class="fxs">${fx}</div><div class="s last">${p.xp!=null?Number(p.xp).toFixed(1):"–"}</div>`;
    }else{
      const v=p.starter===false?(p.pts||0):(p.total!=null?p.total:(p.pts||0));
      bottom=`<div class="s last ${v>=9?"hi":""}">${v}</div>`;
    }
    const ic=mode==="projected"?"":`<div class="ic">${rep(st.goals_scored,"⚽")}${rep(st.assists,"👟")}</div>`;
    return `<${tagO} class="pc ${p.new?"new":""}" title="${esc(p.name)}">${p.captain?'<div class="c">C</div>':p.vice?'<div class="c v">V</div>':""}${flag?`<div class="w ${flag==="red"?"r":""}">!</div>`:""}${p.sub?`<div class="sb ${p.sub}">${p.sub==="in"?"▲":"▼"}</div>`:""}${ic}${av(p.id,"l")}<div class="n">${esc(p.name)}${o.after?o.after(p):""}</div>${bottom}</${tagC}>`;
  }
  function pitch(xi,bench,mode,o){
    const row=k=>`<div class="row">${xi.filter(p=>p.pos===k).map(p=>pcard(p,mode,o)).join("")}</div>`;
    return `<div class="pitchbox">${["GK","DEF","MID","FWD"].map(row).join("")}<div class="subs"><div class="lbl">Substitutes</div><div class="row">${bench.map(p=>pcard(p,mode,o)).join("")}</div></div></div>`;
  }
  // the one place a projections rebuild is offered: next to anything that shows projections
  const recalcBtn=()=>`<button class="btn rc" data-recalc title="Rebuild the projections from the latest data">↻ Recalculate projections</button>`;
  fetch("/api/projections").then(r=>r.json()).then(s=>{
    const paint=()=>document.querySelectorAll("[data-recalc]").forEach(b=>{b.classList.toggle("stale",!!s.stale);
      b.title=(s.stale?"Newer data is available. ":"")+"Last calculated "+ago(s.at)});
    paint();new MutationObserver(paint).observe(document.body,{childList:true,subtree:true});
  }).catch(()=>{});
  // fixture difficulty grid from /api/ticker data; opts: mine (only my clubs), sort (by average), sel (highlight a GW)
  function ticker(TK,o){
    o=o||{};let rows=TK.rows.slice();
    if(o.mine)rows=rows.filter(r=>r.mine);if(o.sort)rows.sort((a,b)=>((o.model?a.mavg:a.avg)??9)-((o.model?b.mavg:b.avg)??9));
    const R=f=>o.model&&f.mdr?f.mdr:f.fdr,cell=c=>c.length?`<div class="dbl">${c.map(f=>{const[bg,t]=FD[R(f)]||FD[3];return `<span class="c" style="background:${bg};color:${t}" title="${o.model&&f.xgf!=null?"Expected goals "+f.xgf+" for, "+f.xga+" against":"FPL rating "+f.fdr}">${esc(f.opp)} ${f.home?"(H)":"(A)"}</span>`}).join("")}</div>`:`<span class="c" style="background:#444;color:#ddd">–</span>`;
    return `<div class="tk"><table><tr><th style="text-align:left">Club</th>${TK.gws.map(g=>`<th data-gw="${g.gw}" class="${g.gw===o.sel?"selc":""}">GW${g.gw}</th>`).join("")}<th>Avg</th></tr>`+
      rows.map(r=>`<tr class="${r.mine?"mine":""}"><td class="t">${esc(r.short)}${r.mine?` <span class="mut">×${r.mine}</span>`:""}</td>${r.cells.map(c=>`<td>${cell(c)}</td>`).join("")}<td class="mut">${(o.model?r.mavg:r.avg)??"–"}</td></tr>`).join("")+`</table></div>`;
  }
  // headline stats above a played / live pitch (Team and Home share this)
  function stats(d){
    const s=d.summary,avg=d.average||null,low=avg!=null&&s.points<avg,live=d.mode==="live",L=d.live||{};
    const mv=(a,b)=>a&&b?a-b:0,arrow=m=>m?` <span class="arrow ${m>0?"up":"down"}">${m>0?"▲":"▼"} ${Math.abs(m).toLocaleString()}</span>`:"";
    const orank=mv(s.prev_overall_rank,s.overall_rank),grank=mv(s.prev_rank,s.rank);
    const bar=live?`<div class="livebar"><span class="lv">LIVE</span>${L.in_play?`<b style="color:var(--acc)">${L.in_play} playing now</b>`:""}${L.yet_to_play?`<span class="mut">${L.yet_to_play} yet to play</span>`:""}${!L.to_play?'<span class="mut">All matches done</span>':""}${L.bonus_pending?'<span class="mut">provisional bonus</span>':""}</div>`:"";
    return `${bar}<div class="hs">
    <div class="big main ${low?"low":""}"><span class="k">Points${live?" so far":""}</span><b>${s.points}</b>${avg!=null?`<small>${s.points>=avg?"+":""}${s.points-avg} vs average</small>`:""}</div>
    <div class="big avg"><span class="k">Average</span><b>${avg??"–"}</b></div>
    <div class="big hi"><span class="k">Highest</span><b>${d.highest??"–"}</b></div>
    <div class="big"><span class="k">Overall rank</span><b style="font-size:26px">${s.overall_rank?.toLocaleString()??"–"}</b>${arrow(orank)}</div></div>
  <div class="sec2"><div class="card"><h3>Points</h3><div class="kv2"><span class="mut">GW rank</span><b>${s.rank?.toLocaleString()??"–"}${arrow(grank)}</b><span class="mut">Total points</span><b>${s.total_points}</b><span class="mut">Bench points</span><b>${s.bench_points}</b></div></div>
  <div class="card"><h3>Squad</h3><div class="kv2"><span class="mut">Transfers used</span><b>${s.transfers}${s.hit?` <span class="neg">(−${s.hit})</span>`:""}</b><span class="mut">In the bank</span><b>£${s.bank.toFixed(1)}m</b><span class="mut">Squad value</span><b>£${s.value.toFixed(1)}m</b></div></div></div>`;
  }
  // compact full-width version of the stats (Home)
  function statsBar(d){
    const s=d.summary,avg=d.average||null,low=avg!=null&&s.points<avg,live=d.mode==="live",L=d.live||{};
    const mv=(a,b)=>a&&b?a-b:0,arrow=m=>m?` <span class="arrow ${m>0?"up":"down"}">${m>0?"▲":"▼"} ${Math.abs(m).toLocaleString()}</span>`:"";
    const cell=(k,v,x)=>`<div class="sc"><span class="k">${k}</span><b>${v}</b>${x?`<small>${x}</small>`:""}</div>`;
    const pills=live?`<div class="pills">${L.in_play?`<span class="pill on">${L.in_play} playing now</span>`:""}${L.yet_to_play?`<span class="pill">${L.yet_to_play} yet to play</span>`:""}${!L.to_play?'<span class="pill">All matches done</span>':""}</div>`:"";
    return `<div class="card sbar"><div class="sc main ${low?"low":""}"><div class="mh2"><span class="k">Gameweek ${d.gw}</span>${live?'<span class="lv">LIVE</span>':'<span class="k">Final</span>'}</div><div class="pts"><b>${s.points}<i>pts</i></b>${avg!=null?`<small>${s.points>=avg?"+":""}${s.points-avg} vs average</small>`:""}</div>${pills}</div>
    ${cell("Average",avg??"–")}${cell("Highest",d.highest??"–")}
    ${cell("Overall rank",s.overall_rank?.toLocaleString()??"–",arrow(mv(s.prev_overall_rank,s.overall_rank)))}
    ${cell("GW rank",s.rank?.toLocaleString()??"–",arrow(mv(s.prev_rank,s.rank)))}</div>`;
  }
  // "why does he project X?" - points by source and the match inputs behind them
  const WHY={appearance:"Appearance",goals:"Goals",assists:"Assists",clean_sheet:"Clean sheet",goals_conceded:"Goals conceded",saves:"Saves",bonus:"Bonus",defensive_actions:"Defensive actions",cards:"Cards"};
  function why(e){
    if(!e.fixtures.length)return `<p class="mut">No fixture this gameweek.</p>`;
    return e.fixtures.map(f=>{const rows=Object.entries(f.points).filter(([k,v])=>Math.abs(v)>=0.05).sort((a,b)=>b[1]-a[1]),mx=Math.max(...rows.map(r=>Math.abs(r[1])),0.1),i=f.inputs;
      return `<div class="why"><div class="wh"><b>${esc(e.name)} ${f.home?"vs":"at"} ${esc(f.opp)}</b><span><b>${f.total.toFixed(1)}</b> xP</span></div>
      ${rows.map(([k,v])=>`<div class="wr"><span>${WHY[k]||k}</span><span class="wb"><i class="${v<0?"neg":""}" style="width:${Math.abs(v)/mx*100}%"></i></span><b>${v>0?"+":""}${v.toFixed(2)}</b></div>`).join("")}
      <p class="mut" style="margin:8px 0 0;font-size:12px">Starts ${Math.round(i.p_start*100)}% (~${i.exp_minutes} min)${i.available<1?` · ${Math.round(i.available*100)}% fit`:""} · expected goals: ${i.team_xg} for, ${i.opp_xg} against → <b>${Math.round(i.p_clean_sheet*100)}%</b> clean sheet. Opponent attack ${i.opp_attack}× league average${i.opp_missing>.05?`, ${Math.round(i.opp_missing*100)}% of their minutes unavailable`:""}; own defence ${i.own_defence}× (lower is tighter).</p></div>`}).join("")+(e.news?`<p style="color:var(--warn)">${esc(e.news)}</p>`:"")}
  window.FPL={why,statsBar,stats,esc,fmtLeft,av,badge,badgeOf,badgeShort,shirt,swr,proj,pcard,pitch,recalcBtn,FD,ticker,modalHTML};
})();
