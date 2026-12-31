const Q=TEAM?`?team_id=${encodeURIComponent(TEAM)}`:"";
const esc=FPL.esc,FD=FPL.FD,f1=v=>Number(v).toFixed(1),f2=v=>Number(v).toFixed(2),nf=n=>Number(n).toLocaleString();
const ptc=v=>v>=9?"hi":v<=2?"lo":"";
const tile=(k,v,sub,c)=>`<div class="pm-t ${c||""}"><small>${k}</small><b>${v}</b>${sub?`<span>${sub}</span>`:""}</div>`;
const ord=n=>{const s=["th","st","nd","rd"],v=n%100;return n+(s[(v-20)%10]||s[v]||s[0])};
const STAT={ // what matters by position: [label, key, per90 key?, help]
  GK:[["Saves","saves"],["Clean sheets","cs"],["Goals conceded","gc"],["xGC","xgc","xgc90"],["Bonus","bonus"],["BPS","bps"]],
  DEF:[["Goals","goals"],["Assists","assists"],["Clean sheets","cs"],["xG","xg","xg90"],["xA","xa","xa90"],["xGI","xgi","xgi90"],["Defensive actions","dc","dc90"],["Bonus","bonus"],["BPS","bps"]],
  MID:[["Goals","goals"],["Assists","assists"],["xG","xg","xg90"],["xA","xa","xa90"],["xGI","xgi","xgi90"],["Clean sheets","cs"],["Defensive actions","dc","dc90"],["Bonus","bonus"],["BPS","bps"]],
  FWD:[["Goals","goals"],["Assists","assists"],["xG","xg","xg90"],["xA","xa","xa90"],["xGI","xgi","xgi90"],["Bonus","bonus"],["BPS","bps"]]};
const fmt=v=>typeof v==="number"&&!Number.isInteger(v)?f2(v):v;

function chart(log){          // points per gameweek as bars, with a rolling average line
  if(!log.length)return "";
  const W=640,H=150,L=26,R=6,T=10,B=22,mx=Math.max(10,...log.map(g=>g.pts)),n=log.length,bw=(W-L-R)/n;
  const Y=v=>T+(1-v/mx)*(H-T-B);
  const bars=log.map((g,i)=>`<rect x="${L+i*bw+1.5}" y="${Y(Math.max(g.pts,0))}" width="${Math.max(bw-3,2)}" height="${Math.max(H-B-Y(Math.max(g.pts,0)),1)}" rx="2" fill="${g.pts>=9?"var(--acc)":g.pts>=5?"#ffc400":g.min?"var(--mut)":"var(--line)"}" opacity=".9"><title>GW${g.gw}: ${g.pts} pts · ${g.min} min · ${g.opp.join(" + ")}</title></rect>`).join("");
  const avg=log.map((g,i)=>{const w=log.slice(Math.max(0,i-4),i+1);return [L+i*bw+bw/2,Y(w.reduce((s,x)=>s+x.pts,0)/w.length)]});
  const step=Math.ceil(n/14);
  const xt=log.map((g,i)=>i%step===0||i===n-1?`<text x="${L+i*bw+bw/2}" y="${H-6}" text-anchor="middle" font-size="9" fill="var(--mut)">${g.gw}</text>`:"").join("");
  const grid=[0,5,10].filter(v=>v<=mx).map(v=>`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${L-4}" y="${Y(v)+3}" text-anchor="end" font-size="9" fill="var(--mut)">${v}</text>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" width="100%">${grid}${bars}<polyline fill="none" stroke="#6db3ff" stroke-width="2" points="${avg.map(a=>a.join(",")).join(" ")}"/>${xt}</svg>
  <div class="hlp"><span style="color:var(--acc)">■</span> 9+ <span style="color:#ffc400">■</span> 5–8 <span style="color:#6db3ff">━</span> 5-game average</div>`}

function metric(label,v,max,rk,pos){
  return `<div class="metric"><span>${label}</span><span class="bar"><i style="width:${Math.min(v/max*100,100)}%"></i></span><b>${f1(v)}</b><span class="r">${rk?`${ord(rk.rank)} of ${rk.of} ${pos}`:""}</span></div>`
}

function render(p){
  document.title=`${p.name} · FPL Dugout`;
  const s=p.season,pj=p.proj,pr=p.price_info,o=p.ownership,c=p.cards||{};
  const flag=p.status!=="a"?(p.chance!=null?`${p.chance}% chance`:"Doubt"):"";
  const ycWarn=c.yc_to_ban!=null&&c.yc_to_ban<=2&&c.yc>0?`<div class="warnbox">🟨 ${c.yc_to_ban===1?"<b>One more yellow card</b> means":`<b>${c.yc_to_ban} more yellow cards</b> mean`} a ${c.yc_target===5?"one-match":c.yc_target===10?"two-match":"three-match"} ban (${c.yc_target} by his club's ${c.yc_target===5?"19th":c.yc_target===10?"32nd":"last"} league match, ${c.yc_left} left to play).</div>`:"";
  const fxs=p.fixtures,mxp=Math.max(...fxs.map(f=>f.xp||0),1);
  const rk=p.ranks,pos=p.pos;
  const stats=(STAT[pos]||[]).map(([l,k,k90])=>`<span>${l}</span><b>${fmt(s[k])}</b>${k90!==undefined?`<span class="mut">per 90</span><b>${f2(s[k90])}</b>`:`<span></span><b></b>`}`).join("");
  document.getElementById("body").innerHTML=`
  <div class="card hero"><span>${FPL.av(p.id,"l")}</span>
    <div class="nm"><h1>${esc(p.name)}</h1><div class="mut">${esc(p.full)}</div>
      <div style="margin-top:6px"><span class="pill2">${FPL.badgeShort(p.team)} ${esc(p.team_name)}</span><span class="pill2">${p.pos}</span><span class="pill2">£${f1(p.price)}m</span>${p.status!=="a"?`<span class="pill2 ${p.status==="u"||p.status==="i"||p.status==="s"?"bad":"warn"}">${p.status==="i"?"Injured":p.status==="s"?"Suspended":p.status==="u"?"Unavailable":p.status==="d"?"Doubtful":"Flagged"}${flag?" · "+flag:""}</span>`:""}</div></div>
    <div class="acts"><button class="btn pri" id="addplan">Add to plan (transfer in)</button><button class="btn" onclick="history.length>1?history.back():location.href='/players'">← Back</button></div></div>
  ${p.news?`<div class="warnbox">⚠ ${esc(p.news)}</div>`:""}${ycWarn}
  <div class="pm-tiles six">
    ${tile(`GW${p.next_gw} projected`,pj.xp1!=null?f1(pj.xp1):"–","points","acc")}
    ${tile("Next 5 GWs",pj.xp5!=null?f1(pj.xp5):"–","projected")}
    ${tile("Form",f1(s.form),"FPL, 30 days")}
    ${tile("Season",s.points,f2(s.ppg)+" per game")}
    ${tile("Selected by",f1(o.selected)+"%","of managers")}
    ${tile("Price",`£${f1(pr.now)}`,(pr.since_start>0?"+":"")+f1(pr.since_start)+" since start")}
  </div>
  <div class="cols"><div class="stack">
    <div class="card"><h2>Upcoming fixtures & projection</h2>
      ${fxs.length?fxs.map(f=>{
        const[bg,tx]=FD[f.fdr]||FD[3];
        return `<div class="fxr"><span class="gw">GW${f.gw}</span><span class="op" style="background:${bg};color:${tx}">${esc(f.opp)} (${f.home?"H":"A"})</span><span class="bar">${f.xp!=null?`<i style="width:${f.xp/mxp*100}%"></i>`:""}</span><b>${f.xp!=null?f1(f.xp):"–"}</b></div>`
      }).join(""):'<p class="mut">No fixtures left.</p>'}
      <p class="hlp">xP is our projection (minutes, fixture, form, team strength). Chance to play: <b>${pj.p_play!=null?Math.round(pj.p_play*100)+"%":"–"}</b> · FPL's own next-GW estimate <b>${f1(pj.fpl_ep_next)}</b>.</p>
      <div id="whybox"></div></div>
    <div class="card"><h2>Season stats</h2>
      <div class="pm-grid" style="margin-bottom:12px"><span>Minutes</span><b>${nf(s.minutes)}</b><span>Starts</span><b>${s.starts}</b><span>Appearances</span><b>${s.apps}</b><span>Mins / start</span><b>${s.mins_per_start||"–"}</b></div>
      <div class="pm-grid">${stats}</div>
      <div class="pm-chips" style="margin-top:12px">${s.yc?`<span class="pm-chip"><i>🟨</i>Yellow cards <b>${s.yc}</b></span>`:""}${s.rc?`<span class="pm-chip bad"><i>🟥</i>Red cards <b>${s.rc}</b></span>`:""}${s.og?`<span class="pm-chip"><i>🥅</i>Own goals <b>${s.og}</b></span>`:""}${s.pen_miss?`<span class="pm-chip"><i>❌</i>Pens missed <b>${s.pen_miss}</b></span>`:""}${s.pen_save?`<span class="pm-chip"><i>🧤</i>Pens saved <b>${s.pen_save}</b></span>`:""}${s.dream?`<span class="pm-chip hit"><i>⭐</i>Team of the week <b>${s.dream}</b></span>`:""}</div></div>
    <div class="card"><h2>Rank among ${p.pos}s</h2><div class="kv2">
      <span>Total points</span><b>${ord(rk.points.rank)} of ${rk.points.of}</b><span>Form</span><b>${ord(rk.form.rank)}</b><span>Points per game</span><b>${ord(rk.ppg.rank)}</b>
      <span>Expected goal involvements</span><b>${ord(rk.xgi.rank)}</b><span>Bonus points system</span><b>${ord(rk.bonus.rank)}</b><span>Value for money</span><b>${ord(rk.value.rank)}</b><span>Most selected</span><b>${ord(rk.selected.rank)}</b></div></div>
  </div><div class="stack">
    <div class="card"><h2>Recent form</h2>${chart(p.log)}
      <div class="kv2"><span>Last 5 average</span><b>${f1(p.form5.avg)} pts</b><span>Minutes in last 5</span><b>${p.form5.mins}</b><span>Points per 90</span><b>${f1(s.pts90)}</b><span>Value (pts per £m)</span><b>${f1(s.value_season)}</b></div></div>
    <div class="card"><h2>ICT index</h2><p class="hlp">FPL's measure of influence on a match: Influence (decisive actions), Creativity (chances made) and Threat (shots and box presence). Ranked among ${p.pos}s.</p>
      ${metric("Influence",s.infl,Math.max(s.infl,s.creat,s.threat,100),null)}${metric("Creativity",s.creat,Math.max(s.infl,s.creat,s.threat,100),null)}${metric("Threat",s.threat,Math.max(s.infl,s.creat,s.threat,100),null)}
      <div class="kv2" style="margin-top:8px"><span>ICT index</span><b>${f1(s.ict)} · ${ord(rk.ict.rank)} of ${rk.ict.of}</b></div></div>
    <div class="card"><h2>Price & transfers</h2><div class="kv2">
      <span>Price now</span><b>£${f1(pr.now)}m</b><span>Change since start</span><b class="${pr.since_start>0?"pos":pr.since_start<0?"neg":""}">${pr.since_start>0?"+":""}${f1(pr.since_start)}</b>
      <span>Change this GW</span><b>${pr.this_gw>0?"+":""}${f1(pr.this_gw)}</b><span>Progress to next move</span><b class="${pr.pct>=0?"pos":"neg"}">${f1(pr.pct)}%</b>
      <span>Bought this GW</span><b>${nf(o.in_event)}</b><span>Sold this GW</span><b>${nf(o.out_event)}</b><span>Net this GW</span><b class="${o.in_event>=o.out_event?"pos":"neg"}">${o.in_event>=o.out_event?"+":""}${nf(o.in_event-o.out_event)}</b>
      <span>Bought this season</span><b>${nf(o.in_total)}</b><span>Sold this season</span><b>${nf(o.out_total)}</b></div>
      <div id="hist" class="mut" style="margin-top:10px">Loading price history…</div></div>
    ${p.set_pieces.length?`<div class="card"><h2>Set pieces</h2>${p.set_pieces.map(x=>`<div class="sp"><span>${x.label}</span><b>${x.n===1?"First choice":"Taker #"+x.n}</b></div>`).join("")}</div>`:""}
  </div></div>
  <div class="card"><h2>Gameweek log</h2><div class="logt"><table class="tbl"><tr><th>GW</th><th>Opponent</th><th class="num">Pts</th><th class="num">Min</th><th class="num">G</th><th class="num">A</th><th class="num">CS</th><th class="num">GC</th><th class="num">Bonus</th><th class="num">BPS</th><th class="num">xG</th><th class="num">xA</th><th class="num">DC</th><th class="num">YC</th><th class="num">Price</th></tr>
  ${[...p.log].reverse().map(g=>`<tr><td>${g.gw}</td><td>${g.opp.map(esc).join(" + ")}</td><td class="num p ${ptc(g.pts)}">${g.pts}</td><td class="num">${g.min}</td><td class="num">${g.g||""}</td><td class="num">${g.a||""}</td><td class="num">${g.cs||""}</td><td class="num">${g.gc||""}</td><td class="num">${g.bonus||""}</td><td class="num">${g.bps}</td><td class="num">${g.xg?f2(g.xg):""}</td><td class="num">${g.xa?f2(g.xa):""}</td><td class="num">${g.dc||""}</td><td class="num">${g.yc?"🟨":""}${g.rc?"🟥":""}</td><td class="num">£${f1(g.cost)}</td></tr>`).join("")}</table></div></div>`;
  document.getElementById("addplan").onclick=async()=>{
    localStorage.setItem("fpl-pick",JSON.stringify({id:p.id,pos:p.pos,name:p.name}));
    location.href=`/transfers#gw=${p.next_gw}`};
  fetch(`/api/explain/${p.id}?gw=${p.next_gw}`).then(r=>r.ok?r.json():null).then(e=>{
    const b=document.getElementById("whybox");
    if(b&&e)b.innerHTML=`<h4 class="pm-s">Why GW${p.next_gw} projects ${f1(pj.xp1||0)}</h4>`+FPL.why(e)
  }).catch(()=>{});
  priceChart(p.id);
}
async function priceChart(id){
  try{const r=await fetch(`/api/prices/history?element=${id}`);const h=await r.json();const g=h.by_gw;
    const cs=g.map(x=>x.cost),lo=Math.min(...cs)-.1,hi=Math.max(...cs)+.1,W=400,H=130,L=34,R=8,T=10,B=22;
    const X=i=>L+i*(W-L-R)/Math.max(g.length-1,1),Y=c=>T+(hi-c)/(hi-lo||1)*(H-T-B),step=g.length>16?Math.ceil(g.length/10):1;
    const yt=[hi-.1,(hi+lo)/2,lo+.1].map(v=>`<text x="${L-4}" y="${Y(v)+3}" text-anchor="end" font-size="9" fill="var(--mut)">${v.toFixed(1)}</text><line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/>`).join("");
    const xt=g.map((x,i)=>i%step===0||i===g.length-1?`<text x="${X(i)}" y="${H-6}" text-anchor="middle" font-size="9" fill="var(--mut)">${x.gw}</text>`:"").join("");
    const dots=g.map((x,i)=>`<circle cx="${X(i)}" cy="${Y(x.cost)}" r="${i&&x.cost!==g[i-1].cost||i===g.length-1?3.5:1.8}" fill="var(--acc)"><title>GW${x.gw}: £${x.cost.toFixed(1)}m</title></circle>`).join("");
    document.getElementById("hist").innerHTML=`<div>Price by gameweek: £${g[0].cost.toFixed(1)}m (GW1) → <b style="color:var(--fg)">£${h.now.toFixed(1)}m</b> now</div><svg viewBox="0 0 ${W} ${H}" width="100%">${yt}${xt}<polyline fill="none" stroke="var(--acc)" stroke-width="2" points="${g.map((x,i)=>X(i)+","+Y(x.cost)).join(" ")}"/>${dots}</svg>`
  }catch(e){const b=document.getElementById("hist");if(b)b.textContent=""}
}
FPL.swr(`/api/profile/${PID}`,render).catch(e=>{document.getElementById("body").innerHTML=`<div class="card err">${esc(e.message)}</div>`});
