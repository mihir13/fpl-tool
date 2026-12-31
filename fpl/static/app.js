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
      <div class="row"><button class="btn" id="s-refresh">Refresh prices &amp; news</button></div>
      <h3 style="font-size:14px;margin:16px 0 4px" id="alerts">Phone alerts</h3><div id="s-alerts"><p class="mut" style="margin:0">Loading…</p></div>`);
      alertBox(d.querySelector("#s-alerts"));
      const save=async(b,f)=>{const r=await fetch("/api/settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({bank:b,ft:f})});
        const x=await r.json().catch(()=>({}));if(r.ok){location.reload()}else d.querySelector("#s-msg").textContent=x.detail||"Failed"};
      d.querySelector("#s-save").onclick=()=>save(d.querySelector("#s-bank").value,d.querySelector("#s-ft").value);
      d.querySelector("#s-clear").onclick=()=>save(null,null);
      d.querySelector("#s-refresh").onclick=async e=>{e.target.textContent="Refreshing…";await fetch("/api/refresh",{method:"POST"});location.reload()};
    }).catch(()=>{d.innerHTML=modalHTML("Settings",'<p class="neg">Could not load settings.</p>')});
  }
  // phone alerts: sent by the server through ntfy, only once you switch them on
  async function alertBox(el,body,said){
    let j;
    try{const r=await fetch("/api/alerts",body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});j=await r.json();
      if(!r.ok){said=j.detail||"That did not work";j=await(await fetch("/api/alerts")).json()}}
    catch(e){el.innerHTML='<p class="neg" style="margin:0">Could not reach the app.</p>';return}
    const topic=j.url?j.url.split("/").pop():"";
    el.innerHTML=(j.on?`<ol class="al-s"><li>Install the free <b>ntfy</b> app on your phone (App Store or Google Play).</li><li>In it, add a subscription to this channel:<div class="al-t"><code>${esc(topic)}</code><button class="btn sm" data-al="copy">Copy</button></div></li><li>Send a test to check it arrives.</li></ol>
      <div class="row"><button class="btn pri" data-al="test">Send a test</button><button class="btn" data-al="off">Turn off</button></div>`
      :`<p class="mut" style="margin:0">Get a message when one of your players is injured or doubtful, and 3 hours and 1 hour before a deadline if your checklist is not finished. Messages go through ntfy.sh, a free outside service, and hold player names and the deadline only.</p>
      <div class="row"><button class="btn pri" data-al="on">Turn on</button></div>`)+(said?`<p class="mut" role="status" style="margin:0">${esc(said)}</p>`:"");
    el.onclick=async e=>{const b=e.target.closest("[data-al]");if(!b)return;const k=b.dataset.al;
      if(k==="copy"){const s=getSelection(),r=document.createRange();r.selectNodeContents(el.querySelector("code"));s.removeAllRanges();s.addRange(r);
        try{await navigator.clipboard.writeText(topic)}catch(x){document.execCommand("copy")}b.textContent="Copied";return}
      b.disabled=true;alertBox(el,k==="test"?{test:true}:{on:k==="on"},k==="test"?"Test sent. It should arrive within a few seconds.":"")};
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
  const FRESH=6*3600e3;
  async function swr(url,render){
    const key="fpl-c:"+url;let old=null,oldS=null;
    // an old copy can describe a gameweek that has gone (with buttons that act on it), so only a recent one is painted first
    try{if(Date.now()-Number(localStorage.getItem("fpl-t:"+url)||0)<FRESH){oldS=localStorage.getItem(key);old=oldS&&JSON.parse(oldS)}}catch(e){}
    if(old&&old.deadline&&new Date(old.deadline)<Date.now()){old=null;oldS=null}
    if(old)try{render(old,true)}catch(e){old=null;oldS=null}
    const r=await fetch(url),j=await r.json().catch(()=>({}));
    if(!r.ok){if(old)return;throw new Error(j.detail||r.statusText)}
    const sj=JSON.stringify(j);
    try{localStorage.setItem("fpl-t:"+url,String(Date.now()));if(sj!==oldS)localStorage.setItem(key,sj)}catch(e){}
    if(sj!==oldS)render(j,false);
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
    return `<${tagO} class="pc ${p.new?"new":""}" title="${esc(p.name)}">${p.captain?'<div class="c">C</div>':p.vice?'<div class="c v">V</div>':""}${flag?`<div class="w ${flag==="red"?"r":""}">!</div>`:""}${p.yc>0&&p.yc_to_ban!=null&&p.yc_to_ban<=2?`<div class="yb ${p.yc_to_ban===1?"r":""}" title="${p.yc} yellow cards: ${p.yc_to_ban===1?"one more":p.yc_to_ban+" more"} means a ban">🟨${p.yc}</div>`:""}${p.sub?`<div class="sb ${p.sub}">${p.sub==="in"?"▲":"▼"}</div>`:""}${ic}${av(p.id,"l")}<div class="n">${esc(p.name)}${o.after?o.after(p):""}</div>${bottom}</${tagC}>`;
  }
  function pitch(xi,bench,mode,o){
    const row=k=>`<div class="row">${xi.filter(p=>p.pos===k).map(p=>pcard(p,mode,o)).join("")}</div>`;
    return `<div class="pitchbox">${["GK","DEF","MID","FWD"].map(row).join("")}<div class="subs"><div class="lbl">Substitutes</div><div class="row">${bench.map(p=>pcard(p,mode,o)).join("")}</div></div></div>`;
  }
  // the one place a projections rebuild is offered: next to anything that shows projections
  // a quiet "updated X ago" note; the button only appears when newer data exists (projections rebuild on their own schedule)
  const recalcBtn=()=>`<span class="rcw" data-rcw></span>`;
  fetch("/api/projections").then(r=>r.json()).then(s=>{
    const paint=()=>document.querySelectorAll("[data-rcw]:not([data-f])").forEach(w=>{w.dataset.f=1;
      w.innerHTML=s.stale?`<button class="btn rc stale" data-recalc title="${s.news&&s.news.length?"Availability changed: "+esc(s.news.slice(0,12).join(", "))+". ":"Newer data is available. "}Last calculated ${ago(s.at)}">↻ ${s.news&&s.news.length?`Team news: ${esc(s.news[0])}${s.news.length>1?` +${s.news.length-1}`:""}`:"Newer data"} · recalculate</button>`
        :`<span class="mut" style="font-size:12px">Projections updated ${ago(s.at)}</span>`});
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
    <div class="big"><span class="k">Overall rank${d.provisional?" (provisional)":""}</span><b style="font-size:26px">${s.overall_rank?.toLocaleString()??"–"}</b>${arrow(orank)}</div></div>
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
    ${cell("Overall rank"+(d.provisional?" (provisional)":""),s.overall_rank?.toLocaleString()??"–",arrow(mv(s.prev_overall_rank,s.overall_rank)))}
    ${cell("GW rank",s.rank?.toLocaleString()??"–",arrow(mv(s.prev_rank,s.rank)))}</div>`;
  }
  // one decision per page: what to do, how sure, rank if it goes well or badly, what would change it (see fpl/decide.py)
  const places=n=>{const a=Math.abs(n);return (n<0?"−":"+")+(a>=1e6?(a/1e6).toFixed(2)+"M":a>=1e3?Math.round(a/1e3)+"k":Math.round(a))};
  function decision(d,{action="",extra="",open=false,id=""}={}){
    const outs=d.outcomes&&d.outcomes.length?`<div class="outs">${d.outcomes.map(o=>`<div><small>${esc(o.label)}</small><b class="${o.places>=0?"pos":"neg"}">${places(o.places)}</b> <i>places</i></div>`).join("")}</div>`:"";
    return `<div class="card dec"><div class="dh"><small>${esc(d.kicker)}</small><span class="sure ${d.sure.level}">${esc(d.sure.label)}</span></div><h3>${esc(d.title)}</h3>${outs}${action?`<div class="da">${action}</div>`:""}
    <details data-dec="${id}"${open?" open":""}><summary>Why, and what would change it</summary>${d.lines.map(l=>`<p>${esc(l)}</p>`).join("")}${d.outcome_note&&outs?`<p class="mut">${esc(d.outcome_note)}</p>`:""}<p><b>What would change it:</b> ${esc(d.change)}</p>${extra}</details></div>`;
  }
  const deciding=kicker=>`<div class="card dec"><div class="dh"><small>${esc(kicker)}</small></div><p class="mut" style="margin:6px 0 0"><span class="spin"></span> Working it out…</p></div>`;
  // "why does he project X?" - points by source and the match inputs behind them
  const WHY={appearance:"Appearance",goals:"Goals",assists:"Assists",clean_sheet:"Clean sheet",goals_conceded:"Goals conceded",saves:"Saves",bonus:"Bonus",defensive_actions:"Defensive actions",cards:"Cards"};
  function why(e){
    if(!e.fixtures.length)return `<p class="mut">No fixture this gameweek.</p>`;
    return e.fixtures.map(f=>{const rows=Object.entries(f.points).filter(([k,v])=>Math.abs(v)>=0.05).sort((a,b)=>b[1]-a[1]),mx=Math.max(...rows.map(r=>Math.abs(r[1])),0.1),i=f.inputs;
      return `<div class="why"><div class="wh"><b>${esc(e.name)} ${f.home?"vs":"at"} ${esc(f.opp)}</b><span><b>${f.total.toFixed(1)}</b> xP</span></div>
      ${rows.map(([k,v])=>`<div class="wr"><span>${WHY[k]||k}</span><span class="wb"><i class="${v<0?"neg":""}" style="width:${Math.abs(v)/mx*100}%"></i></span><b>${v>0?"+":""}${v.toFixed(2)}</b></div>`).join("")}
      <p class="mut" style="margin:8px 0 0;font-size:12px">Starts ${Math.round(i.p_start*100)}% (~${i.exp_minutes} min)${i.available<1?` · ${Math.round(i.available*100)}% fit`:""} · expected goals: ${i.team_xg} for, ${i.opp_xg} against → <b>${Math.round(i.p_clean_sheet*100)}%</b> clean sheet. Opponent attack ${i.opp_attack}× league average${i.opp_missing>.05?`, ${Math.round(i.opp_missing*100)}% of their minutes unavailable`:""}; own defence ${i.own_defence}× (lower is tighter).</p></div>`}).join("")+(e.news?`<p style="color:var(--warn)">${esc(e.news)}</p>`:"")}

  // ---- persistent context rail (wide screens): who you are, where you stand, what is available ----
  function buildRail(){
    const page=document.querySelector(".page");if(!page||document.getElementById("rail"))return;
    const shell=document.createElement("div");shell.className="shell";page.parentNode.insertBefore(shell,page);
    const rail=document.createElement("aside");rail.id="rail";rail.className="rail";rail.setAttribute("aria-label","Your team at a glance");
    rail.innerHTML='<div id="rl-main"></div><div id="rail-gwx"></div>';
    const line=document.createElement("div");line.id="sline";line.className="sline";line.hidden=true;page.prepend(line);
    shell.append(rail,page);document.body.classList.add("has-rail");
    const CH=[["wildcard","Wildcard"],["freehit","Free Hit"],["bboost","Bench Boost"],["3xc","Triple Captain"]];
    let H=null,R=null;
    const draw=()=>{if(!H)return;
      const ms=new Date(H.deadline)-Date.now(),urgent=ms<86400e3,sm=R&&R.summary,mv=(a,b)=>a&&b?a-b:0;
      const arrow=m=>m?`<span class="arrow ${m>0?"up":"down"}">${m>0?"▲":"▼"} ${Math.abs(m).toLocaleString()}</span>`:"";
      document.getElementById("rl-main").innerHTML=`<div class="rl-who"><b>${esc(H.manager||"My team")}</b></div>
      <div class="rl-card"><small>Overall rank</small><b>${sm&&sm.overall_rank?sm.overall_rank.toLocaleString():"–"}</b>${sm?arrow(mv(sm.prev_overall_rank,sm.overall_rank)):""}${sm&&R.gw?`<span class="mut">after GW${R.gw}${R.provisional?" (provisional)":""}</span>`:""}</div>
      <div class="rl-card ${urgent?"urgent":""}"><small>GW${H.next_gw} deadline</small><b id="rl-cd">${fmtLeft(ms)}</b><span class="mut">${new Date(H.deadline).toLocaleString([],{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}</span></div>
      <div class="rl-grid"><div><small>Free transfers</small><b>${H.free_transfers}</b></div><div><small>In the bank</small><b>£${H.bank.toFixed(1)}m</b></div></div>
      ${H.value?`<div class="rl-line"><span class="mut">Team value</span><b>£${H.value.toFixed(1)}m</b></div>`:""}
      <div class="rl-ch"><small>Chips</small>${CH.map(([k,n])=>`<span class="rl-pill ${H.chips_available.includes(k)?"on "+(k==="3xc"?"c3xc":k):"used"}" title="${H.chips_available.includes(k)?"Available":"Used"}">${n}</span>`).join("")}</div>`;
      line.hidden=false;
      line.innerHTML=`<span class="${urgent?"urgent":""}">GW${H.next_gw} deadline <b id="sl-cd">${fmtLeft(ms)}</b> <span class="mut">${new Date(H.deadline).toLocaleString([],{weekday:"short",hour:"2-digit",minute:"2-digit"})}</span></span><span class="money"><b>${H.free_transfers}</b> free transfer${H.free_transfers===1?"":"s"} · <b>£${H.bank.toFixed(1)}m</b> <span class="mut">on FPL now</span></span>${sm&&sm.overall_rank?`<a class="rank" href="/team">Rank <b>${sm.overall_rank.toLocaleString()}</b> ${arrow(mv(sm.prev_overall_rank,sm.overall_rank))}${R.provisional?' <span class="mut">provisional</span>':""}</a>`:""}`};
    swr("/api/home",d=>{H=d;draw();
      if(d.current_gw)fetch(`/api/pitch?gw=${d.current_gw}`).then(r=>r.ok?r.json():null).then(j=>{R=j;draw()}).catch(()=>{})}).catch(()=>{});
    setInterval(()=>{if(H)document.querySelectorAll("#rl-cd,#sl-cd").forEach(e=>e.textContent=fmtLeft(new Date(H.deadline)-Date.now()))},30000);
  }
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",buildRail);else buildRail();

  // ---- player card (shared by Home, Team and Transfers): same modal everywhere ----
  const PG={};   // pitch payloads by gw|team, so a second click is instant
  async function pitchFor(gw,team){
    const k=gw+"|"+team;if(PG[k]&&Date.now()-PG[k].t<60000)return PG[k].d;
    const r=await fetch(`/api/pitch?${gw?`gw=${gw}&`:""}${team?`team_id=${encodeURIComponent(team)}`:""}`);if(!r.ok)throw new Error("Could not load the player");
    const d=await r.json();PG[k]={t:Date.now(),d};return d}
  const ptsCls=v=>v>=9?"hi":v>=5?"mid":v<=2?"lo":"";
  function openPlayer(id,ctx){
    ctx=ctx||{};
    let dlg=document.getElementById("dlg");if(!dlg){dlg=document.createElement("dialog");dlg.id="dlg";dlg.className="modal wide";document.body.appendChild(dlg)}
    dlg.className="modal wide pm";
    dlg.innerHTML=`<div class="mh"><div class="t"><h3>Loading…</h3></div><form method="dialog"><button class="x" aria-label="Close">✕</button></form></div><div class="mb"><p class="mut"><span class="spin"></span> Loading player…</p></div>`;
    if(!dlg.open)dlg.showModal();
    const find=d=>[...(d.xi||[]),...(d.bench||[]),...(ctx.extra||[])].find(x=>x.id===id);
    const base=ctx.data?Promise.resolve(ctx.data):pitchFor(ctx.gw,ctx.team);
    Promise.all([base,fetch(`/api/player/${id}`).then(r=>r.ok?r.json():null).catch(()=>null)]).then(([d,x])=>{
      const p=find(d)||(ctx.data&&find(ctx.data));if(!p){dlg.querySelector(".mb").innerHTML='<p class="mut">Player not found in this squad.</p>';return}
      const proj=d.mode==="projected",gwn=d.gw,out=ctx.onOut&&proj&&p.starter!==undefined;
      const flag=p.status&&p.status!=="a"&&p.chance!=null?`${p.chance}% chance`:p.status&&p.status!=="a"?"Doubt":"";
      const tile=(k,v,sub,c)=>`<div class="pm-t ${c||""}"><small>${k}</small><b>${v}</b>${sub?`<span>${sub}</span>`:""}</div>`;
      const first=proj?tile(`GW${gwn} projected`,p.xp!=null?Number(p.xp).toFixed(1):"–","points","acc"):
        tile(`GW${gwn} points`,p.starter===false?(p.pts||0):(p.total!=null?p.total:(p.pts||0)),p.minutes!=null?p.minutes+" min":"",(p.total||p.pts||0)>=9?"acc":"");
      const sea=x&&x.season,pr=x&&x.price;
      const fx=(x&&x.next&&x.next.length?x.next.filter(f=>proj?f.gw>=gwn:f.gw>gwn).slice(0,6):null);
      const fxHTML=fx?fx.map(f=>{const[c,t]=FD[f.fdr]||FD[3];return `<span class="pm-fx" style="background:${c};color:${t}"><small>GW${f.gw}</small>${esc(f.opp)} (${f.home?"H":"A"})</span>`}).join(""):(p.fixtures||[]).map(f=>{const[c,t]=FD[f.fdr]||FD[3];return `<span class="pm-fx" style="background:${c};color:${t}">${esc(f.opp)} (${f.home?"H":"A"})${f.score?" "+esc(f.score):""}</span>`}).join("");
      const DCT={DEF:10,MID:12,FWD:12},SL={goals_scored:["⚽","Goals"],assists:["👟","Assists"],clean_sheets:["🧤","Clean sheet"],bonus:["⭐","Bonus"],saves:["🥅","Saves"],yellow_cards:["🟨","Yellow card"],red_cards:["🟥","Red card"],own_goals:["🥅","Own goal"],penalties_missed:["❌","Penalty missed"],penalties_saved:["🧤","Penalty saved"]};
      const chips=Object.entries(p.stats||{}).filter(([k])=>SL[k]).map(([k,v])=>`<span class="pm-chip"><i>${SL[k][0]}</i>${SL[k][1]}${["clean_sheets"].includes(k)?"":` <b>${v}</b>`}</span>`);
      const dc=(p.stats||{}).defensive_contribution,th=DCT[p.pos];
      if(dc&&th)chips.push(`<span class="pm-chip ${dc>=th?"hit":""}" title="Tackles, interceptions, clearances and blocks${p.pos==="DEF"?"":" (plus recoveries)"} in the match. Reach ${th} to earn 2 points."><i>🛡</i>Defensive actions <b>${dc}/${th}</b>${dc>=th?" · +2 pts":""}</span>`);
      if(p.yc>0)chips.push(`<span class="pm-chip ${p.yc_to_ban===1?"bad":p.yc_to_ban===2?"warn":""}"><i>🟨</i>Yellow cards <b>${p.yc}</b></span>`);
      const ycWarn=p.yc_to_ban!=null&&p.yc_to_ban<=2&&p.yc>0?`<div class="warnbox">🟨 ${p.yc_to_ban===1?"<b>One more yellow card</b> means":`<b>${p.yc_to_ban} more yellow cards</b> mean`} a ${p.yc_target===5?"one-match":p.yc_target===10?"two-match":"three-match"} ban (${p.yc_target} by his club's ${p.yc_target===5?"19th":p.yc_target===10?"32nd":"last"} league match, ${p.yc_left} left to play).</div>`:"";
      const st=chips.length?`<div class="pm-chips">${chips.join("")}</div>`:"";
      const BD=(()=>{ // where this gameweek's points came from, by FPL scoring rules
        if(proj||p.minutes==null)return null;
        const S=p.stats||{},m=p.minutes||0,gk=p.pos==="GK",df=p.pos==="DEF",mf=p.pos==="MID",rows=[];
        const add=(l,n,pts)=>{if(pts)rows.push([l,n,pts])};
        add("Minutes played",m+"′",m>=60?2:m>0?1:0);
        add("Goals",S.goals_scored,(S.goals_scored||0)*(gk?10:df?6:mf?5:4));
        add("Assists",S.assists,(S.assists||0)*3);
        add("Clean sheet","",S.clean_sheets?(gk||df?4:mf?1:0):0);
        add("Saves",S.saves,Math.floor((S.saves||0)/3));
        add("Penalty saved",S.penalties_saved,(S.penalties_saved||0)*5);
        add("Defensive actions",S.defensive_contribution,!gk&&S.defensive_contribution>=DCT[p.pos]?2:0);
        add("Bonus",S.bonus,S.bonus||0);
        add("Goals conceded",S.goals_conceded,(gk||df)?-Math.floor((S.goals_conceded||0)/2):0);
        add("Yellow card",S.yellow_cards,-(S.yellow_cards||0));
        add("Red card",S.red_cards,-3*(S.red_cards||0));
        add("Own goal",S.own_goals,-2*(S.own_goals||0));
        add("Penalty missed",S.penalties_missed,-2*(S.penalties_missed||0));
        const sum=rows.reduce((a,r)=>a+r[2],0),tot=p.pts!=null?p.pts:sum;
        if(tot!==sum)rows.push(["Other",""," "+(tot-sum)]);
        return {rows,tot};
      })();
      const bdHTML=BD?(BD.rows.length?`<div class="pm-bd">${BD.rows.map(r=>`<div><span>${r[0]}${r[1]!==""&&r[1]!=null?` <small>${r[1]}</small>`:""}</span><b class="${Number(r[2])<0?"neg":"pos"}">${Number(r[2])>0?"+":""}${r[2]}</b></div>`).join("")}</div>`:'<p class="mut" style="margin:0">No minutes recorded in this gameweek (yet to play, or unused).</p>'):"";
      dlg.innerHTML=`<div class="mh pm-h"><div class="who">${av(p.id,"l")}<div class="t"><h3>${esc(p.name)}${p.captain?' <span class="pm-c">C</span>':p.vice?' <span class="pm-c v">V</span>':""}</h3><span class="mut">${badgeShort(p.team)} ${esc(p.team)} · ${p.pos} · £${Number(p.price).toFixed(1)}m${p.sell!=null?` (sells £${Number(p.sell).toFixed(1)}m)`:""}</span></div></div><form method="dialog" style="margin-left:auto"><button class="x" aria-label="Close">✕</button></form></div>
      <div class="mb">
      ${p.news?`<div class="warnbox">⚠ ${esc(p.news)}${flag?` <b>${flag}</b>`:""}</div>`:""}${ycWarn}
      <div class="pm-gw"><h4 class="pm-s pm-gwh">${proj?`Gameweek ${gwn} · projection`:`Gameweek ${gwn} · ${p.minutes!=null?"points breakdown":"no data yet"}`}</h4>
      <div class="pm-gwtop">${first}<div class="pm-gwr">${proj?`<div class="pm-fxs">${fxHTML||'<span class="mut">Blank gameweek</span>'}</div>`:bdHTML}</div></div>
      ${proj&&st?st:""}
      ${proj?`<div id="whybox"><p class="mut">Loading projection breakdown…</p></div>`:""}</div>
      <h4 class="pm-s pm-sec">Season so far</h4>
      <div class="pm-tiles">${tile("Season points",sea?sea.points:"–",sea?sea.ppg+" per game":"")}${tile("Form",p.form??"–","avg, last 30 days")}${tile("Selected by",esc(String(p.selected??"–"))+"%","of managers")}${tile("Minutes",sea?sea.minutes.toLocaleString():"–",sea&&sea.starts!=null?sea.starts+" starts":"")}</div>
      ${sea?`<div class="pm-grid"><span>Goals</span><b>${sea.goals}</b><span>Assists</span><b>${sea.assists}</b><span>Clean sheets</span><b>${sea.clean_sheets}</b><span>Bonus</span><b>${sea.bonus}</b><span>xG / xA</span><b>${sea.xg.toFixed(1)} / ${sea.xa.toFixed(1)}</b><span>Yellow / red</span><b>${sea.yellow} / ${sea.red}</b></div>`:""}
      ${x&&x.last&&x.last.length?`<h4 class="pm-s">Recent results</h4><div class="pm-last">${x.last.map(g=>`<div class="pm-g"><small>GW${g.gw}</small><b class="${ptsCls(g.pts)}">${g.pts}</b><span>${g.opp.map(esc).join(" + ")}</span><small>${g.min}′${g.g?` · ${g.g}⚽`:""}${g.a?` · ${g.a}👟`:""}</small></div>`).join("")}</div>`:""}
      ${!proj&&fx?`<h4 class="pm-s">Upcoming fixtures</h4><div class="pm-fxs">${fxHTML}</div>`:""}
      ${pr?`<h4 class="pm-s">Price</h4><div class="pm-grid"><span>Now</span><b>£${pr.now.toFixed(1)}m</b><span>Since start</span><b class="${pr.since_start>0?"pos":pr.since_start<0?"neg":""}">${pr.since_start>0?"+":""}${pr.since_start.toFixed(1)}</b><span>Bought this GW</span><b>${pr.in.toLocaleString()}</b><span>Sold this GW</span><b>${pr.out.toLocaleString()}</b></div>`:""}
      </div>
      <div class="pm-f">${out?`<button class="btn pri" id="pm-out">Transfer out…</button>`:""}<a class="btn" href="/players#compare=${p.id},">Compare</a><a class="btn pri" href="/player/${p.id}${ctx.team?`?team_id=${encodeURIComponent(ctx.team)}`:""}">Full profile →</a></div>`;
      if(out)dlg.querySelector("#pm-out").onclick=()=>{dlg.close();ctx.onOut(id)};
      if(proj)fetch(`/api/explain/${p.id}?gw=${gwn}`).then(r=>r.json()).then(e=>{const b=dlg.querySelector("#whybox");if(b)b.innerHTML=`<h4 class="pm-s">Why this projection</h4>`+why(e)}).catch(()=>{const b=dlg.querySelector("#whybox");if(b)b.remove()});
    }).catch(e=>{dlg.querySelector(".mb").innerHTML=`<p class="neg">${esc(e.message)}</p>`});
  }
  window.FPL={decision,deciding,places,openPlayer,why,statsBar,stats,esc,fmtLeft,av,badge,badgeOf,badgeShort,shirt,swr,proj,pcard,pitch,recalcBtn,FD,ticker,modalHTML};
})();

/* ---------- your transfer plan and lineups, shared between your devices through the server ----------
   The browser copy (fpl-plan2, fpl-lineup) is what pages read; fpl-sync remembers the server version it matches.
   Newest save wins; a change made on stale data is dropped and the page reloads with the server's copy. */
(() => {
  const off = new URLSearchParams(location.search).has("team_id");       // looking at someone else's team: stay local
  const get = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) || d } catch (e) { return d } };
  const read = () => ({ plan: get("fpl-plan2", { transfers: [], chips: [] }), lineup: get("fpl-lineup", {}) });
  const canon = s => JSON.stringify([s.plan.transfers || [], s.plan.chips || [], s.lineup || {}]);
  const empty = s => canon(s) === canon({ plan: {}, lineup: {} });
  const adopt = s => { localStorage.setItem("fpl-plan2", JSON.stringify(s.plan)); localStorage.setItem("fpl-lineup", JSON.stringify(s.lineup)); mark(s.rev, s) };
  const mark = (rev, s) => localStorage.setItem("fpl-sync", JSON.stringify({ rev, snap: canon(s) }));
  let chain = Promise.resolve();
  const queued = fn => (chain = chain.then(fn).catch(() => false));        // offline: keep the local copy, retry next time
  async function send(rev) {
    const body = read();
    const r = await fetch("/api/state", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rev, ...body }) });
    if (r.ok) mark((await r.json()).rev, body);
    else if (r.status === 409) { adopt((await r.json()).detail); location.reload() }
  }
  const pull = () => off ? Promise.resolve(false) : queued(async () => {
    const r = await fetch("/api/state", { cache: "no-store" }); if (!r.ok) return false;
    const s = await r.json(), m = get("fpl-sync", null), mine = read();
    const unsent = s.rev === 0 ? !empty(mine) : m && m.rev === s.rev && canon(mine) !== m.snap;
    if (unsent) { await send(s.rev); return false }
    if (s.rev === 0) { mark(0, mine); return false }
    const changed = canon(s) !== canon(mine); adopt(s); return changed;
  });
  const changed = () => off ? Promise.resolve() : queued(async () => {
    const m = get("fpl-sync", null); if (m && canon(read()) !== m.snap) await send(m.rev);
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pull().then(c => { if (c) location.reload() }) });
  // the server just stored a new plan and lineup for this team: take them as they are
  const adoptServer = () => queued(async () => { const r = await fetch("/api/state", { cache: "no-store" }); if (r.ok) adopt(await r.json()) });
  window.FPL.state = { pull, changed, adoptServer };

  /* the lineup for an upcoming gameweek: the recommended one, or yours carried over to the current squad */
  const POS = ["GK", "DEF", "MID", "FWD"], LIMITS = { GK: [1, 1], DEF: [3, 5], MID: [2, 5], FWD: [1, 3] };
  const byId = d => new Map([...d.xi, ...d.bench].map(p => [p.id, p]));
  const recommended = d => ({
    xi: d.xi.map(p => p.id), bench: d.bench.map(p => p.id),
    c: (d.xi.find(p => p.captain) || d.xi[0]).id, v: (d.xi.find(p => p.vice) || d.xi[1]).id
  });
  const legal = (ids, m) => ids.length === 11 && POS.every(k => { const n = ids.filter(i => m.get(i).pos === k).length; return n >= LIMITS[k][0] && n <= LIMITS[k][1] });
  function restore(d) {                     // a signing takes the place of the player sold in his position
    const rec = recommended(d), saved = get("fpl-lineup", {})[d.gw], m = byId(d);
    if (!saved) return rec;
    const had = [...saved.xi, ...saved.bench], fresh = [...m.keys()].filter(i => !had.includes(i)), swap = new Map();
    for (const old of had.filter(i => !m.has(i))) {
      const k = fresh.findIndex(i => m.get(i).pos === (saved.pos || {})[old]);
      if (k < 0) return rec;
      swap.set(old, fresh.splice(k, 1)[0]);
    }
    const to = i => swap.get(i) ?? i, l = { xi: saved.xi.map(to), bench: saved.bench.map(to), c: to(saved.c), v: to(saved.v) };
    return l.bench.length === 4 && l.bench.every(i => m.has(i)) && legal(l.xi, m) && l.xi.includes(l.c) && l.xi.includes(l.v) && m.get(l.bench[0]).pos === "GK" ? l : rec;
  }
  const same = (a, b) => a.c === b.c && a.v === b.v && a.bench.join() === b.bench.join() && [...a.xi].sort().join() === [...b.xi].sort().join();
  const points = (d, l) => {
    const m = byId(d), xp = i => m.get(i).xp;
    return l.xi.reduce((a, i) => a + xp(i), 0) + (d.chip === "3xc" ? 2 : 1) * xp(l.c) + (d.chip === "bboost" ? l.bench.reduce((a, i) => a + xp(i), 0) : 0);
  };
  window.FPL.lineup = { POS, byId, recommended, legal, restore, same, points };
})();
