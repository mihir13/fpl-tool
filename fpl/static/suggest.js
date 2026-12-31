/* Suggestions, insights and the team score shown beside the Transfers player list. */
let SUG={},TK=null,RK=null,TR={};
let TIER=[1000,10000].includes(Number(localStorage.getItem('fpl-tier')))?Number(localStorage.getItem('fpl-tier')):10000;
const MODES={safe:["Safe","Stay close to the template (what most managers own)"],balanced:["Balanced","Points first; risk only breaks ties"],differential:["Differential","Back low-owned players with upside"],punt:["Punt","Chase variance: big swings, accepts fewer expected points"]};
let RISK="balanced";                 // never remembered: every visit starts from the answer the other pages give
const kfmt=n=>{const a=Math.abs(n);return (n<0?"−":"+")+(a>=1e6?(a/1e6).toFixed(2)+"M":a>=1e3?Math.round(a/1e3)+"k":a)};
const obar=(name,pct,mark,txt,cls)=>`<div class="ob"><span class="nm" title="${esc(name)}">${esc(name)}</span><span class="tr"><i class="${cls||""}" style="width:${Math.max(1,Math.min(100,pct))}%"></i>${mark!=null?`<u style="left:calc(${Math.max(0,Math.min(100,mark))}% - 1px)" title="Overall ownership ${mark}%"></u>`:""}</span><span class="v">${txt}</span></div>`;
function flowBlock(t){const f=t.flow;if(!f||!(f.buys.length||f.sells.length))return "";
  const r=(x,c)=>obar(x.name+(x.you?" ✓":""),x.own,null,`${x.own}% · ${x.d1>0?"+":""}${x.d1} wk${x.d3!=null?` · ${x.d3>0?"+":""}${x.d3} 3wk`:""}`,c);
  const note=f.source==="livefpl"&&f.d1_source==="sample"?'<p class="mut" style="margin:2px 0;font-size:12px">The changes below come from our own smaller sample, until LiveFPL has two gameweeks saved.</p>':"";
  return `${note}<div class="obh">${esc(t.label)} buying <span style="text-transform:none">· ✓ you hold</span></div>${f.buys.map(x=>r(x)).join("")}<div class="obh">${esc(t.label)} selling</div>${f.sells.map(x=>r(x,"g")).join("")}`}
function tierCard(){
  const seg=`<div class="seg" id="tiers">${[[1000,"Top 1k"],[10000,"Top 10k"]].map(([v,l])=>`<button data-tier="${v}" class="${v===TIER?"on":""}">${l}</button>`).join("")}</div>`;
  const t=TR[TIER],head=`<div class="ctl" style="margin:0 0 6px"><b>Top managers</b><span class="sp"></span>${seg}</div>`;
  if(t==="loading"||t===undefined)return `<div class="card">${head}<p class="mut" style="margin:0"><span class="spin"></span> Reading the top squads…</p></div>`;
  if(!t||t.error)return `<div class="card">${head}<p class="mut" style="margin:0">${esc(t&&t.error||"Not available yet.")}</p></div>`;
  const none='<p class="mut" style="margin:2px 0">None</p>',tx=x=>`${x.tier!=null?x.tier:x.share}%${x.xp!=null?` · ${x.xp} xP`:""}`;
  const lack=t.you_lack.slice(0,2);
  return `<div class="card">${head}
  ${lack.length?`<div class="take">You're light on <b>${lack.map(x=>esc(x.name)).join("</b> and <b>")}</b>: ${lack.map(x=>x.tier+"%").join(" and ")} of the ${esc(t.label)} own them.</div>`:""}
  <p style="margin:0 0 4px">Your squad matches the ${esc(t.label)} by <b>${t.match}%</b></p>
  <p class="mut" style="margin:0;font-size:12px">Bar = share of the ${esc(t.label)} holding the player · white tick = overall ownership</p>
  <div class="obh">They hold, you don't</div>${t.you_lack.map(x=>obar(x.name,x.tier,x.overall,tx(x))).join("")||none}
  <div class="obh">You hold, they rarely do</div>${t.you_hold_they_dont.map(x=>obar(x.name,x.tier,x.overall,tx(x),"g")).join("")||none}
  ${flowBlock(t)}<div class="obh">Their captains in GW${t.gw}</div>${t.captains.map(x=>obar(x.name,x.share,null,`${x.share}%${x.xp!=null?` · ${x.xp} xP`:""}`)).join("")||(t.source==="livefpl"&&TIER!==10000?'<p class="mut" style="margin:2px 0">Published for the top 10k only.</p>':none)}
  ${chipLine(t)}<p class="mut" style="margin:8px 0 0;font-size:12px">${tierSource(t)}</p></div>`}
const chipLine=t=>t.chips&&Object.keys(t.chips).length?`<div class="obh">Chips in GW${t.gw}</div><p style="margin:2px 0;font-size:13px">${Object.entries(t.chips).map(([c,v])=>`${esc(CHIPS[c]||c)} ${(v.gw*100).toFixed(1)}%`).join(" · ")}</p>`:"";
const tierSource=t=>t.source==="livefpl"?`GW${t.gw} squads from <a href="https://www.livefpl.net" target="_blank" rel="noopener" style="color:var(--acc)">LiveFPL</a>, read ${new Date(t.at).toLocaleString("en-GB",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}. Squads change only at each deadline.`
  :`LiveFPL figures not available, so this is our backup: ${t.n} sampled squads in GW${t.gw} (effective ${t.n_eff}); read each percentage as ±${t.stderr} points.`;
function loadTier(){
  if(TR[TIER]!==undefined)return;TR[TIER]="loading";
  fetch(`/api/tiers?tier=${TIER}&gw=${data.gw}`+(TEAM?`&team_id=${encodeURIComponent(TEAM)}`:"")).then(async r=>{
    const j=await r.json().catch(()=>({}));
    TR[TIER]=r.ok?{...j,label:{1000:"top 1k",10000:"top 10k"}[TIER]}:{error:j.detail||"Not available yet."};
    refreshInsights()
  }).catch(()=>{
    TR[TIER]={error:"Not available yet."}
  })}
function rankCard(){
  const r=RK&&RK.d;if(!r)return RK&&RK.loading?'<div class="card"><span class="spin"></span> Reading the field…</div>':"";
  const f=r.field,w=r.recent,rk=(r.now&&r.now.rank)||f.your_rank,none='<p class="mut" style="margin:2px 0">None</p>';
  const own=(x,c)=>obar(x.name,Number(x.ownership),null,`${x.ownership}% · ${x.xp} xP`,c);
  const caps=(r.captain_options||[]).slice(0,3);
  const made=r.projected_at?new Date(r.projected_at).toLocaleString("en-GB",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):null;
  return `<div class="card"><b>Your position</b>
  <p class="mut" style="margin:4px 0 0;font-size:12px">Places per point are worked out from GW${r.after_gw}, the last final gameweek. Ownership as of the last data refresh${made?`; projections made ${made}`:""}.</p>
  <div class="take" style="margin-top:8px">Rank <b>${rk?rk.toLocaleString():"–"}</b>${r.now&&r.now.provisional?" (provisional)":""} of ${f.players.toLocaleString()} (top ${rk?Math.max(1,Math.round(rk/f.players*100)):"–"}%). One point is worth about <b>${f.ranks_per_point.toLocaleString()}</b> places; a −4 hit costs about ${f.hit_cost_ranks.toLocaleString()}.</div>
  ${w?`<p style="margin:0 0 4px">Your last ${w.weeks} gameweeks: <b class="${w.per_gw>=0?"pos":"neg"}">${w.per_gw>=0?"+":""}${w.per_gw.toFixed(1)} pts a week</b> against the average manager.</p>`:""}
  <div class="obh">Armband options <span style="text-transform:none">· bar = ownership</span></div>${caps.map(x=>obar(x.name,Number(x.ownership),null,`${x.ownership}% · ${x.xp} xP${x.haul!=null?` · ${Math.round(x.haul*100)}% haul`:""}`)).join("")||none}
  <div class="obh">Template players you don't own</div>${r.template_holes.slice(0,4).map(x=>own(x)).join("")||none}
  <div class="obh">Low-owned upside</div>${r.differentials.slice(0,4).map(x=>own(x,"g")).join("")||none}</div>`}
const refreshInsights=()=>TX.refresh();
const money=v=>"£"+Number(v).toFixed(1)+"m";
/* a chip option as a sum that adds up: what it brings, less the hit and less what saving the chip is worth */
function sums(s,net){
  const r=v=>Math.round(v*10)/10,flex=s.flex||0,got=r(net+(s.hit||0)+(s.wait_cost||0)-flex);
  return `${sgn(got)} pts ${s.later?"over these weeks":"now"}${s.hit?` − ${s.hit} hit`:""}${flex?` ${flex>0?"+":"−"} ${r(Math.abs(flex))} for free transfers ${flex>0?"saved":"used"}`:""}${s.wait_cost?` − ${r(s.wait_cost)} the chip could add if saved for a later week`:""} = ${sgn(r(net))} net`}
/* the tag that keeps this list in step with the card at the top of the page */
function adviceTag(s,d){
  const a=d.advice||{};if(RISK!=="balanced")return s.mine?'<span class="tag">Your plan</span>':s.rank===1?`<span class="tag">Best for ${MODES[RISK][0]}</span>`:"";
  if(s.mine)return `<span class="tag ${a.better?"":"good"}">Your plan${a.better?"":a.pick===s.id?" · best option":" · as good as any"}</span>`;
  return s.rank===1?(a.mine&&!a.better?'<span class="tag" title="Too close to your plan to be worth changing">Too close to call</span>':'<span class="tag good">Recommended</span>'):""}
function optCard(s,d){
  const net=s.pts_score!=null?s.pts_score:s.score;
  return `<div class="card opt"><div style="display:flex;justify-content:space-between;gap:10px;align-items:start">
    <div><b>${s.rank}. ${esc(s.label)}</b> ${adviceTag(s,d)}${s.chip?`<span class="tag chip">${esc(CHIPS[s.chip])}</span>`:""}${s.hit?`<span class="tag bad">−${s.hit} hit</span>`:""}${s.thin?'<span class="tag" title="Less than 2 points per hit ahead of what you could do for less: inside the noise of the projections">Too close for a hit</span>':""}${s.top10k?`<span class="tag t10 ${s.top10k.tag.startsWith("With")?"w":s.top10k.tag.startsWith("Against")?"a":""}" title="Average top-10k ownership of the players you bring in minus the ones you sell: ${s.top10k.hold>=0?"+":""}${s.top10k.hold} points">${esc(s.top10k.tag)}</span>`:""}</div>
    <div style="text-align:right;white-space:nowrap">${s.rank_gain!=null?`<div class="${s.thin?"mut":s.rank_gain>=0?"pos":"neg"}" style="font-size:${s.thin?13:17}px;font-weight:700">${kfmt(s.rank_gain)} places${s.thin?" on paper":""}</div>`:`<div class="${net>=0?"pos":"neg"}" style="font-size:17px;font-weight:700">${sgn(net)} pts</div>`}</div></div>
    ${s.moves.length?s.moves.map(m=>`<div class="optmv"><span class="who">${FPL.av(m.out,"s")}<span>${esc(m.out_name)}</span></span><span class="arr">→</span><span class="who">${FPL.av(m.in,"s")}<b>${esc(m.in_name)}</b></span><span class="mut">${money(m.price)}</span></div>${m.in_top!=null?`<div class="t10l">Top 10k hold ${esc(m.in_name)} ${m.in_top}%${fl1(m.in_flow)} · ${esc(m.out_name)} ${m.out_top}%${fl1(m.out_flow)}</div>`:""}`).join(""):`<div class="mut" style="font-size:13px">${esc(s.why)}</div>`}
    ${s.fh?`<div style="font-size:12px;margin-top:4px">${fhLine(s.fh)}</div>`:""}
    ${s.later&&s.later.length?`<div class="mut" style="font-size:12px;margin-top:4px">Transfers assumed later: ${s.later.map(m=>`GW${m.gw} ${esc(m.out_name)} → ${esc(m.in_name)}${m.planned?" (your plan)":""}`).join(" · ")}</div>`:""}
    ${s.thin?`<div style="font-size:12px;margin-top:4px">Listed lower: a −${s.hit} hit is only worth it when it is clearly ahead of doing less. This one needs about ${s.short} more points.</div>`:""}
    <div class="mut" style="font-size:12px;margin-top:4px">${s.wait_cost!=null?sums(s,net):`${sgn(net)} pts net`}${s.rel_sd!=null?` · risk ±${s.rel_sd}`:""}</div><div class="mut" id="mc-${s.id}" style="font-size:12px;min-height:16px"></div>${(s.moves.length||s.chip)&&!s.mine?`<button class="btn sm pri" data-use="${s.id}">Use this</button>`:""}</div>`}
const fl1=v=>v?` <b class="${v>0?"pos":"neg"}">${v>0?"▲":"▼"}${Math.abs(v)}</b>`:"";
const fhLine=f=>`${f.xi_new} new player${f.xi_new===1?"":"s"} in your XI · ${sgn(f.week_gain)} this week over your squad as it is · ${sgn(f.ft_gap)} over where free transfers would get you that week`;
const CHIPHOW={wildcard:"Options are full squad rebuilds judged over the next 8 GWs. There are no hits and the new squad stays; it is compared with simply using your free transfers over the same weeks.",
 freehit:"Options are one-week squads: no hits, and your squad comes back next week. Points are what the chip adds over simply using your free transfers, so a team you could nearly build anyway scores low.",
 bboost:"All 15 players score this gameweek, so options value your bench. Transfers stay in your squad, so they are judged over the coming weeks too. Beyond your free ones they cost −4.",
 "3xc":"Your captain scores triple this gameweek. Transfers stay in your squad, so they are judged over the coming weeks too, with the triple captain counted in this one. Beyond your free ones they cost −4."};
function eliteLine(d,c){const e=d.elite_chips,x=e&&e.chips&&e.chips[c];if(!x)return "";
  const top=Object.entries(x.by_gw).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([g,n])=>`GW${g} (${n})`).join(", ");
  return `<br><span class="mut">Top 10k: ${Math.round(x.share*100)}% of ${e.n} sampled managers used it in GW${e.gws[0]}–${e.gws[1]}${top?`, most in ${top}`:""}.</span>`}
function chipBanner(d){const c=d.chip_mode,w=d.chips.find(x=>x.chip===c),later=w&&w.best_gw&&w.best_gw!==d.gw&&w.best_value-w.now>0.5;
  return `<div class="take"><b>${esc(CHIPS[c])} in GW${d.gw}</b>: ${esc(CHIPHOW[c])}${eliteLine(d,c)}<br><span class="mut">Places compare with not using the chip${later?`; GW${w.best_gw} looks better for it (+${(w.best_value||0).toFixed(1)} pts)`:""}, so a negative number means waiting pays more.</span></div>`}
const ring=n=>`<div class="ring" style="--p:${n};--c:${n>=80?"var(--acc)":n>=60?"#ffc400":"var(--bad)"}"><i>${n}</i></div>`;
let SC=null;
function renderScore(){
  const el=$("score");if(!el)return;
  if(!SC){
    el.innerHTML=`<div class="card score"><div class="ring skel"><i>…</i></div><div style="flex:1;min-width:0"><b>Team score</b><div class="mut" style="font-size:13px">Comparing your squad with the best one your budget allows…</div></div></div>`;
    return
  }
  const x=SC.before,delta=SC.after.total-x.total;
  el.innerHTML=`<div class="card score">${ring(x.total)}<div style="flex:1;min-width:0"><b>Team score ${x.total}/100</b>${SC.changed?` <span class="tag good">${SC.after.total} with your plan (${delta>=0?"+":""}${delta})</span>`:""}
   <div class="mut" style="font-size:13px">${x.xp_next} pts projected vs ${SC.ideal_xp} for the best possible team</div></div>
   ${x.gaps.length?`<div class="gaps"><b>Biggest gaps</b>${x.gaps.slice(0,3).map(g=>`<div>${esc(g.out_name)} → ${esc(g.in_name)} <b class="pos">+${g.gap}</b></div>`).join("")}</div>`:""}</div>`}
async function loadScore(){
  const g=data.gw,k=JSON.stringify(P),ck=`fpl-sc:${g}:${k}`;
  let c=null;try{c=JSON.parse(localStorage.getItem(ck)||"null")}catch(e){}
  SC=c;renderScore();                                 // last known score shows immediately
  try{const r=await post("/api/workflow",{gw:g,transfers:P.transfers,chips:P.chips});
    if(g===data.gw&&k===JSON.stringify(P)){SC=r;renderScore()}
    try{
      Object.keys(localStorage).filter(x=>x.startsWith("fpl-sc:")&&x!==ck).slice(20).forEach(x=>localStorage.removeItem(x));
      localStorage.setItem(ck,JSON.stringify(r))
    }catch(e){}}catch(e){}}
