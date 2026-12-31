/* Transfer history tab on the Transfers page. */
let TH=null;
const hs=n=>(n>0?"+":"")+n;
const hwhen=t=>new Date(t).toLocaleString([],{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const hside=(p,label)=>`<a class="who" href="/players?q=${encodeURIComponent(p.name)}" style="text-decoration:none;color:inherit">${FPL.av(p.id,"s")}<span><b>${esc(p.name)}</b><span class="mut" style="display:block">${FPL.badgeOf(p.id)} ${esc(p.team)} ${p.pos} · ${label} £${p.price.toFixed(1)}m</span></span></a>`;
function hspot(title,m,g){
  if(!m)return "";
  return `<div class="card spot"><h3>${title}</h3><div class="hmv" style="border:0;padding:0">${hside(m.out,"sold")}<span class="arr">→</span>${hside(m.in,"bought")}<span></span></div><div class="big ${m.gain>=0?"pos":"neg"}" style="margin-top:6px">${hs(m.gain)} pts <span class="mut" style="font-size:13px;font-weight:500">GW${g}</span></div></div>`}
function histRender(d){
  const t=d.totals,gs=d.groups.slice().sort((a,b)=>a.gw-b.gw);
  const all=gs.flatMap(g=>g.moves.map(m=>({...m,gw:g.gw,chip:g.chip})));
  const best=all.slice().sort((a,b)=>b.gain-a.gain)[0],worst=all.slice().sort((a,b)=>a.gain-b.gain)[0];
  const good=all.filter(m=>m.gain>0).length,net=t.gain-t.hits,chips=gs.filter(g=>g.chip).length;
  const kept=all.filter(m=>m.chip!=="freehit");            // Free Hit signings go back the week after
  const spend=kept.reduce((a,m)=>a+(m.in.price-m.out.price),0);
  const price=kept.reduce((a,m)=>a+((m.in.now-m.in.price)-(m.out.now-m.out.price)),0);
  const avgGW=gs.length?(t.transfers/gs.length).toFixed(1):"0";
  $("hltiles").innerHTML=`<div class="tiles t4">
   <div class="tile blue"><span class="ic">🔄</span><div class="k">Transfers made</div><div class="v">${t.transfers}</div><small>${gs.length} gameweek${gs.length===1?"":"s"} · ${avgGW} per GW${chips?` · ${chips} chip week${chips>1?"s":""}`:""}</small></div>
   <div class="tile ${net>=0?"green":"red"}"><span class="ic">📈</span><div class="k">Net points gained</div><div class="v">${hs(net)}</div><small>${hs(t.gain)} from moves${t.hits?`, −${t.hits} in hits`:", no hits"}</small></div>
   <div class="tile amber"><span class="ic">🎯</span><div class="k">Hit rate</div><div class="v">${all.length?Math.round(good/all.length*100):0}%</div><small>${good} of ${all.length} moves paid off</small></div>
   <div class="tile ${price>=0?"green":"red"}"><span class="ic">💷</span><div class="k">Value change</div><div class="v">${price>=0?"+":"−"}£${Math.abs(price).toFixed(1)}m</div><small>${spend>=0?"spent":"freed"} £${Math.abs(spend).toFixed(1)}m on swaps</small></div></div>`;
  const mx=Math.max(1,...gs.map(g=>Math.abs(g.gain)));
  const chart=gs.length?`<div class="card"><h3 style="margin:0 0 8px;font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.5px">Points gained per gameweek</h3><div class="hchart"><div class="x"></div>${gs.map(g=>`<div class="col" title="GW${g.gw}: ${hs(g.gain)} pts (${g.moves.length} transfers)"><div class="up">${g.gain>0?`<div class="b p" style="height:${g.gain/mx*100}%"></div>`:""}</div><div class="dn">${g.gain<0?`<div class="b n" style="height:${-g.gain/mx*100}%"></div>`:""}</div></div>`).join("")}</div><div class="axis">${gs.map(g=>`<span>${g.gw}</span>`).join("")}</div></div>`:"";
  $("hlhigh").innerHTML=all.length?`<div class="two">${hspot("Best transfer",best,best.gw)}${hspot("Worst transfer",worst,worst.gw)}</div>${chart}`:"";
  const groups=gs.slice().reverse().map(g=>{const gn=g.gain-g.hit;return `<div class="card hgw"><div class="gwh"><h2>GW${g.gw}</h2>${g.chip?`<span class="tag good">${esc(g.chip)}</span>`:""}${g.hit?`<span class="tag bad">−${g.hit} hit</span>`:""}<span class="mut">${g.moves.length} transfer${g.moves.length>1?"s":""}</span><span style="flex:1"></span><span class="hnet ${gn>=0?"pos":"neg"}">${hs(gn)} pts</span></div>${g.moves.map(m=>`<div class="hmv">${hside(m.out,"sold")}<span class="arr">→</span>${hside(m.in,"bought")}<span class="g ${m.gain>=0?"pos":"neg"}" title="${hwhen(m.time)}">${hs(m.gain)}</span></div>`).join("")}</div>`}).join("");
  const start=d.start?`<div class="card"><div class="gwh"><h2>GW1 · starting squad</h2></div><div class="start">${d.start.map(p=>`<a class="who" href="/players?q=${encodeURIComponent(p.name)}" style="text-decoration:none;color:inherit;width:150px">${FPL.av(p.id,"s")}<span><b>${esc(p.name)}</b><span class="mut">${esc(p.team)} ${p.pos}</span></span></a>`).join("")}</div></div>`:"";
  $("hllist").innerHTML=(groups||`<div class="card"><p class="empty" style="margin:0">No transfers yet.</p></div>`)+start}
async function loadHistory(){
  if(!TH){$("hllist").innerHTML='<div class="card"><span class="spin"></span> Loading your transfers…</div>';
    try{const r=await fetch("/api/transfers"+(TEAM?`?team_id=${encodeURIComponent(TEAM)}`:""));if(!r.ok)throw new Error((await r.json().catch(()=>({}))).detail||r.statusText);TH=await r.json()}
    catch(e){$("hllist").innerHTML=`<div class="card err">${esc(e.message)}</div>`;return}}
  histRender(TH)}

