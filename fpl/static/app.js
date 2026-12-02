// Shared bits for every page: service worker + live deadline countdown in the top bar. Exposes window.FPL only.
(function(){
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
  window.FPL={esc,fmtLeft};
})();
