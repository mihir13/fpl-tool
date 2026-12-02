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
  function drawer(){
    let d=document.getElementById("settings");
    if(!d){d=document.createElement("dialog");d.id="settings";d.className="drawer";document.body.appendChild(d);}
    const q=new URLSearchParams(location.search).get("team_id");
    const url="/api/settings"+(q?`?team_id=${encodeURIComponent(q)}`:"");
    d.innerHTML=`<h2>Settings</h2><p class="mut">Loading…</p>`;d.showModal();
    fetch(url).then(r=>r.json()).then(j=>{
      const ov=j.overrides,dv=j.derived,li=j.last_ingest;
      d.innerHTML=`<form method="dialog" style="float:right"><button class="btn">Close</button></form><h2>Settings</h2>
      <div class="kv"><span class="mut">Team ID</span><span>${esc(j.team_id||"not set")}</span><span class="mut">Data up to</span><span>GW${j.ready_gw}</span></div>
      <h3 style="font-size:14px;margin:16px 0 4px">Bank and free transfers</h3>
      <p class="mut" style="margin:0">Worked out automatically${dv?` (now £${dv.bank.toFixed(1)}m, ${dv.ft} free)`:""}. Override only if they look wrong.</p>
      <div class="row"><label>Bank £m<input id="s-bank" type="number" step="0.1" min="0" value="${ov.bank??""}"></label><label>Free transfers<input id="s-ft" type="number" min="0" max="5" value="${ov.ft??""}"></label></div>
      <div class="row"><button class="btn pri" id="s-save">Save</button><button class="btn" id="s-clear">Use automatic</button><span id="s-msg" class="mut"></span></div>
      <h3 style="font-size:14px;margin:16px 0 4px">Projections</h3>
      <p class="mut" style="margin:0 0 8px">Player projections are saved and only recalculated when you press the button, to keep the server light. <span id="s-proj"></span></p>
      <h3 style="font-size:14px;margin:16px 0 4px">Data</h3>
      <p class="mut" style="margin:0 0 8px">${li?`${li.summaries} player histories loaded.`:"No full ingest yet."} Prices and news refresh every 30 minutes; the rest daily at 06:30.</p>
      <div class="row"><button class="btn" id="s-refresh">Refresh prices &amp; news</button></div>`;
      const save=async(b,f)=>{const r=await fetch("/api/settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({bank:b,ft:f})});
        const x=await r.json().catch(()=>({}));if(r.ok){location.reload()}else d.querySelector("#s-msg").textContent=x.detail||"Failed"};
      FPL.proj(d.querySelector("#s-proj"));
      d.querySelector("#s-save").onclick=()=>save(d.querySelector("#s-bank").value,d.querySelector("#s-ft").value);
      d.querySelector("#s-clear").onclick=()=>save(null,null);
      d.querySelector("#s-refresh").onclick=async e=>{e.target.textContent="Refreshing…";await fetch("/api/refresh",{method:"POST"});location.reload()};
    }).catch(()=>{d.innerHTML=`<h2>Settings</h2><p class="neg">Could not load settings.</p>`});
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
  window.FPL={esc,fmtLeft,av,badge,badgeOf,badgeShort,shirt,swr,proj};
})();
