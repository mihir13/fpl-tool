const $=id=>document.getElementById(id),esc=FPL.esc,AV=FPL.av;
const CHIPS=[["wildcard","🃏","Wildcard"],["freehit","⚡","Free Hit"],["bboost","🪑","Bench Boost"],["3xc","👑","Triple Captain"]];
let D=null,PGW=null;
function applySteps(gw,list){
  const P={transfers:[],chips:[]};
  try{Object.assign(P,JSON.parse(localStorage.getItem("fpl-plan2")||"{}"))}catch(e){}
  const n=(P.transfers||[]).filter(t=>t.gw===gw).length,c=(P.chips||[]).find(c=>c.gw===gw);
  if((n||c)&&!confirm(`This replaces what you planned for GW${gw}${n?` (${n} transfer${n>1?"s":""})`:""}${c?`${n?" and":":"} ${(CHIPS.find(x=>x[0]===c.chip)||[])[2]||"a chip"}`:""}. Continue?`))return null;
  P.transfers=(P.transfers||[]).filter(t=>t.gw!==gw);P.chips=(P.chips||[]).filter(c=>c.gw!==gw);
  list.forEach(a=>{P.transfers.push(...a.transfers);P.chips.push(...a.chips)});
  localStorage.setItem("fpl-plan2",JSON.stringify(P));
  return FPL.state.changed();
}
/* ---------- the gameweek in five steps: review, news, transfers, captain and bench, confirm on FPL ---------- */
const ITEMS=["transfers","captain","bench","chip"],ME=!new URLSearchParams(location.search).has("team_id");
const names=l=>l.map(p=>`<b>${esc(p.name)}</b>`).join(", ").replace(/, ([^,]*)$/," and $1");
const at=iso=>{const t=new Date(iso),n=new Date(),hm=t.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
  return t.toDateString()===n.toDateString()?`today at ${hm}`:`${t.toLocaleDateString([],{weekday:"long"})} at ${hm}`};
const signed=n=>(n>=0?"+":"−")+Math.abs(n);
const chipName=c=>(CHIPS.find(x=>x[0]===c)||[])[2]||c;
const plan=()=>{let p={};try{p=JSON.parse(localStorage.getItem("fpl-plan2"))||{}}catch(e){}return {transfers:p.transfers||[],chips:p.chips||[]}};
const pairs=d=>NEXT?plan().transfers.filter(t=>t.gw===d.next_gw).map(t=>({out:t.out,in:t.in,out_name:(d.lineup.find(x=>x.id===t.out)||{}).name,in_name:(NEXT.moves.find(x=>x.id===t.in)||{}).name})).filter(m=>m.out_name&&m.in_name):[];
const mvRows=l=>{
  if(!l.length)return "";
  if(l.length>4)return `<p>In: ${names(l.map(m=>({name:m.in_name})))}</p>`;
  return `<div class="mvs">${l.map(m=>`<div class="mv"><span class="who">${AV(m.out,"s")}<b>${esc(m.out_name)}</b></span><span class="arr" aria-label="for">→</span><span class="who">${AV(m.in,"s")}<b>${esc(m.in_name)}</b></span></div>`).join("")}</div>`;
};
const link=(href,text)=>`<a class="btn go" href="${href}">${text} ›</a>`;
/* each step: k (its name), state, title, and optionally badge, body, link (top right) and acts (buttons underneath) */
function stepReview(d){
  const L=d.last;
  if(!L)return {k:"Last week",state:"done",title:"Your season starts here"};
  const live=d.live&&d.live.to_play,up=L.prev_overall_rank&&L.overall_rank?L.prev_overall_rank-L.overall_rank:0,gap=L.average?L.points-L.average:null;
  const bits=[
    gap!=null?`${Math.abs(gap)} ${gap>=0?"above":"below"} average`:"",
    L.overall_rank?`rank <b>${L.overall_rank.toLocaleString()}</b>${up?` <span class="arrow ${up>0?"up":"down"}">${up>0?"▲":"▼"} ${Math.abs(up).toLocaleString()}</span>`:""}`:""];
  return {k:`GW${L.gw} result`,state:live?"live":"done",badge:live?["Live","go"]:L.finished?null:["Provisional"],
    title:live?`${d.live.total} points, ${d.live.to_play} still to play`:`${L.points} points`,
    body:`<p>${bits.filter(Boolean).join(" · ")}</p>`,link:link(`/team#gw=${L.gw}`,"Points")};
}
function stepNews(d){
  const A=d.alerts,W=d.watch||{short:[],ban:[]},out=A.filter(a=>a.severe),lines=[];
  A.slice(0,5).forEach(a=>lines.push(`<b>${esc(a.name)}</b>: ${esc(a.news||a.status_label||"doubtful")}${a.starter?"":" (on your bench)"}`));
  if(W.short.length)lines.push(`Short minutes in GW${W.gw}: ${W.short.map(p=>`<b>${esc(p.name)}</b> (${p.minutes})`).join(", ")}`);
  if(W.ban.length)lines.push(`One booking from a ban: ${names(W.ban)}`);
  return {k:"Team news",state:A.length?"warn":"done",badge:A.length?[`${A.length} to check`,"am"]:null,
    title:out.length?`${out.length===1?esc(out[0].name)+" is":out.length+" players are"} out`:A.length?`${A.length} fitness doubt${A.length>1?"s":""}`:"No injuries in your squad",
    body:lines.map(x=>`<p>${x}</p>`).join("")+`<p class="fine">FPL's injury list only. What managers say about resting players is not included.</p>`,
    link:link("/players#injuries","Injuries"),acts:FPL.recalcBtn()};
}
function stepTransfers(d){
  const s=d.steps.find(x=>x.id==="transfers"),done=ME&&d.checks.done.includes("transfers"),k="Transfers",w=d.when||{},mine=pairs(d),c=d.transfer,chip=NEXT&&NEXT.chip;
  if(!NEXT||!s)return {k,state:"load",title:"Working out your options…",body:NEXT?"":`<p>${WAIT()}</p>`};
  const rebuilt=chip==="freehit"||chip==="wildcard",price=d.steps.find(x=>x.id==="prices"&&x.status!=="ok");
  const why=done||w.act==="past"||!(w.why||[]).length?"":`<p>${esc(w.why[0])}</p>`,to=`/transfers#gw=${d.next_gw}`;
  const keep=link("/players#mine","Keep or sell");
  if(done)return {k,state:"done",title:mine.length?`${mine.length} transfer${mine.length>1?"s":""} made`:"No transfers this week",body:mvRows(mine),link:link(to,"Transfers")};
  const when=new Date(w.at).toLocaleString([],{weekday:"short",hour:"2-digit",minute:"2-digit"}),
    badge=w.act==="now"?["Do it now","go"]:w.act==="wait"?[`From ${when}`]:null;
  if(mine.length){
    const change=c&&c.verdict==="change"&&!rebuilt;
    const say=rebuilt?"":!c||c.verdict==="new"?`<p><span class="spin"></span> Comparing your plan with the alternatives…</p>`
      :change?`<p><b>There is a better option:</b> ${esc(c.title)}. ${esc(c.lines[0])}</p>`:`<p><b>${esc(c.sure.label)}.</b> ${esc(c.lines[0])}</p>`;
    return {k,state:change?"warn":w.act==="now"?"act":"ready",badge,title:`${mine.length} planned${rebuilt?` for your ${chipName(chip)}`:""}`,body:mvRows(mine)+say+why,
      link:link(to,change?"Compare":"Transfers"),acts:keep};
  }
  if(rebuilt)return {k,state:"act",title:`Choose your ${chipName(chip)} team`,body:"<p>The chip is in your plan, but no players are chosen yet.</p>",acts:`<a class="btn pri" href="${to}">Choose players</a>`};
  if(s.moves&&s.apply)return {k,state:"act",badge,title:esc(s.title),body:mvRows(s.moves)+(c?`<p>${esc(c.lines.find(l=>/points over/.test(l))||"")}</p>`:"")+why,
    link:link(to,"Other options"),acts:'<button class="btn pri" data-apply="transfers">Add to my plan</button>'};
  return {k,state:"ready",title:esc(s.title),body:`<p>${esc(s.detail||"")}</p>${price?`<p>${esc(price.title)}.</p>`:""}`,link:link(to,"Transfers"),acts:keep};
}
function stepTeam(d){
  const n=NEXT,k="Captain and bench";
  if(!n)return {k,state:"load",title:"Loading your team…",body:`<p>${WAIT()}</p>`};
  const cap=n.xi.find(p=>p.captain),vice=n.xi.find(p=>p.vice),
    done=ME&&["captain","bench"].every(x=>d.checks.done.includes(x)),s=d.steps.find(x=>x.id==="captain");
  const shape=["DEF","MID","FWD"].map(q=>n.xi.filter(p=>p.pos===q).length).join("-");
  const better=!done&&n.short>=1?`<p><b>Your saved lineup is not your best.</b> The recommended one projects ${n.short.toFixed(1)} points more.</p>`:"";
  return {k,state:done?"done":better||s&&s.status==="todo"?"warn":"ready",title:`${esc(cap.name)} captain, ${esc(vice.name)} vice`,
    body:(better||(!done&&s&&s.status==="todo"?`<p>${esc(s.detail)}</p>`:""))+`<p>${shape} · Bench: ${n.bench.map(p=>esc(p.name)).join(", ")}${n.chip==="bboost"?" (all score)":""}</p>`,
    link:link(`/pick#gw=${d.next_gw}`,"Pick team")};
}
function chipNote(d){                      // only when there is a chip to play: most weeks it stays out of the way
  const s=d.steps.find(x=>x.id==="chip");if(!NEXT||NEXT.chip||!s||s.status!=="todo")return null;
  return {k:"Chip",state:"warn",title:esc(s.title),body:`<p>${esc(s.detail||"")}</p>`,link:link("/strategy","Chips"),acts:s.apply?'<button class="btn pri" data-apply="chip">Add to my plan</button>':""};
}
function stepConfirm(d){
  const n=NEXT,k="Confirm on FPL",done=new Set(d.checks.done),c=ITEMS.filter(x=>done.has(x)).length;if(!n)return {k,state:"load",title:"Loading your team…",body:""};
  const cap=n.xi.find(p=>p.captain),vice=n.xi.find(p=>p.vice),mv=n.moves,w=d.when||{};
  const rows={transfers:mv.length?[`Make ${mv.length} transfer${mv.length>1?"s":""}`,"In: "+mv.map(p=>esc(p.name)).join(", ")]:["No transfers",done.has("transfers")?"Keeping your squad as it is.":"Tick this if that is what you want."],
    captain:[`Captain ${esc(cap.name)}`,`Vice-captain ${esc(vice.name)}`],bench:["Set the eleven and bench order",n.bench.map(p=>esc(p.name)).join(", ")],
    chip:n.chip?[`Switch on ${chipName(n.chip)}`,"It only counts if you activate it on FPL."]:["No chip this week","Nothing to switch on."]};
  return {k,state:c===4?"done":w.act==="now"?"act":"ready",badge:c===4?null:[`${c} of 4`],title:c===4?`You're set for GW${d.next_gw}`:"Tick each one once it is done",
    body:`<div class="ck">${ITEMS.map(x=>`<button class="ci" role="checkbox" aria-checked="${done.has(x)}" data-ck="${x}"><span class="bx" aria-hidden="true">✓</span><span><b>${rows[x][0]}</b><small>${rows[x][1]}</small></span></button>`).join("")}</div>${d.checks.actual?"<p>This is the team you entered from FPL.</p>":""}`,
    acts:'<a class="btn pri" href="https://fantasy.premierleague.com/my-team" target="_blank" rel="noopener">Open FPL ↗</a><button class="btn" data-myteam>My FPL team is different</button>'}}
/* the one line at the top: what to do next, and when */
function nextUp(d,S){
  if(!NEXT||!d.steps.length)return "";
  const w=d.when||{},c=d.checks.done.length,out=d.alerts.filter(a=>a.severe&&a.starter),tr=S.find(x=>x.k==="Transfers");
  const say=(head,text,cls)=>`<div class="nextup ${cls||""}"><b>${head}</b><span>${text}</span></div>`;
  if(w.act==="past")return say("Deadline passed","The next gameweek appears once FPL has updated.");
  if(c===4)return say(`You're set for GW${d.next_gw}`,"Only look again if there is team news.");
  if(out.length)return say(`${names(out)} ${out.length>1?"are":"is"} out`,`Fix your GW${d.next_gw} eleven first.`,"warn");
  if(tr.state==="warn")return say("There may be a better transfer","Compare it with your plan below.","warn");
  if(tr.state==="act"&&!pairs(d).length)return say("Decide your transfers",w.act==="wait"?`Plan them now, confirm on FPL ${at(w.at)}.`:"Then confirm them on FPL.");
  if(w.act==="now")return say("Time to confirm",`Check the news, then set your team on FPL.${w.why&&w.why.length?" "+esc(w.why[0]):""}`);
  return say("Nothing to do yet",`Your plan is ready. Come back ${at(w.at)} to check the news and confirm.`);
}
function flow(d){
  const S=[stepReview(d),stepNews(d),stepTransfers(d),chipNote(d),stepTeam(d),ME?stepConfirm(d):null].filter(Boolean);
  const cur=S.findIndex(s=>s.state==="act"||s.state==="warn");
  const mark={done:'<span aria-label="Done">✓</span>',warn:'<span aria-label="Needs attention">!</span>'};
  const row=(s,i)=>`<section class="fs ${s.state} ${i===cur?"cur":""}"><div class="fn">${mark[s.state]||i+1}</div><div>
    <div class="fk"><span>${s.k}</span>${s.badge?`<span class="fb ${s.badge[1]||""}">${s.badge[0]}</span>`:""}${s.link?`<span class="sp"></span>${s.link}`:""}</div>
    <h2>${s.title}</h2>${s.body||""}${s.acts?`<div class="acts">${s.acts}</div>`:""}</div></section>`;
  return {top:ME?nextUp(d,S):"",html:`<div class="card flow">${S.map(row).join("")}</div>`};
}
/* a ticked captain or bench is what you set on FPL, so the lineup stops following the projections from then on */
async function tick(item){
  const d=D,on=!d.checks.done.includes(item),was=d.checks;
  d.checks={...was,done:on?[...was.done,item]:was.done.filter(k=>k!==item)};render(d,true);
  try{
    if(on&&item!=="transfers"&&item!=="chip"){
      let all={};try{all=JSON.parse(localStorage.getItem("fpl-lineup")||"{}")}catch(e){}
      if(!(all[d.next_gw]||{}).pin){
        all[d.next_gw]={...NEXT.l,pos:NEXT.pos,pin:true};
        localStorage.setItem("fpl-lineup",JSON.stringify(all));
        await FPL.state.changed()
      }
    }
    const r=await fetch("/api/checks"+(TEAM?`?team_id=${encodeURIComponent(TEAM)}`:""),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({gw:d.next_gw,item,done:on})});
    if(!r.ok)throw new Error((await r.json().catch(()=>({}))).detail||"Could not save the tick");
    D.checks=await r.json();$("err").innerHTML="";
  }catch(e){D.checks=was;fail(e)}
  render(D,true);
}
let NEXT=null,VIEW=null,LIVEP=null,asked=false,FAILED=false;
const WAIT=()=>FAILED?`Could not load your team. <button class="btn" onclick="location.reload()">Try again</button>`:`<span class="spin"></span> Loading your team…`;
async function loadNext(){
  await FPL.state.pull();
  const q=TEAM?`?team_id=${encodeURIComponent(TEAM)}`:"";
  let plan={};try{plan=JSON.parse(localStorage.getItem("fpl-plan2"))||{}}catch(e){}
  const fresh=()=>fetch("/api/pitch"+q).then(r=>r.ok?r.json():null);
  let d=null;
  if((plan.transfers||[]).length||(plan.chips||[]).length)
    d=await fetch("/api/pitch"+q,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(plan)}).then(r=>r.ok?r.json():null);
  d=d||await fresh();
  if(!d||d.mode!=="projected")return;
  const l=FPL.lineup.restore(d),m=FPL.lineup.byId(d),mine=!FPL.lineup.same(l,FPL.lineup.recommended(d));
  const as=i=>({...m.get(i),captain:l.c===i,vice:l.v===i});
  const into=new Set((plan.transfers||[]).filter(t=>t.gw===d.gw).map(t=>t.in));
  NEXT={gw:d.gw,mine,chip:d.chip,short:mine?FPL.lineup.points(d,FPL.lineup.recommended(d))-FPL.lineup.points(d,l):0,pts:FPL.lineup.points(d,l),xi:l.xi.map(as),bench:l.bench.map(as),l,pos:Object.fromEntries([...m].map(([i,p])=>[i,p.pos])),
    moves:[...m.values()].filter(p=>into.has(p.id)),chips:d.plan?d.plan.chips_avail:[]};
  if(D)render(D,true);
}
let OPENED=innerWidth>1000;
const teamBox=d=>`<details class="card tm" style="padding:0" ${OPENED?"open":""}><summary><span>Your team on the pitch</span><span class="mut">show / hide</span></summary>${teamCard(d)}</details>`;
const paintTeam=()=>{if(D){$("teamcol").innerHTML=teamBox(D)}};
document.addEventListener("toggle",e=>{if(e.target.matches&&e.target.matches("details.tm"))OPENED=e.target.open},true);
addEventListener("resize",()=>{const t=document.querySelector("details.tm");if(t&&innerWidth>1000)t.open=true});
function teamCard(d){
  const L=d.live,on=LIVEP||L,left=LIVEP?LIVEP.live&&LIVEP.live.to_play:L&&L.to_play,view=VIEW||(on&&left?"live":"next");
  PGW=view==="live"&&on?on.gw:d.next_gw;
  const seg=on?`<div class="seg" style="margin:0 0 8px">${[["live",`GW${on.gw} points`],["next",`GW${d.next_gw} team`]].map(([k,t])=>`<button data-view="${k}" class="${view===k?"on":""}">${t}</button>`).join("")}</div>`:"";
  if(view==="live"&&on){
    if(LIVEP)return liveCard(LIVEP,seg);
    const hero=`<div class="lh"><div><div class="lk">GW${L.gw} · ${L.to_play?"live":"final"}${L.bonus_pending?" · provisional bonus":""}</div><div class="lp">${L.total}<small>pts</small></div></div>
    <div class="lm"><span>${L.average?`Average <b>${L.average}</b>`:""}</span><span class="mut">${L.to_play?[L.in_play?`<b style="color:var(--acc)">${L.in_play} playing now</b>`:"",L.yet_to_play?`${L.yet_to_play} yet to play`:""].filter(Boolean).join(" · "):"All players done"}</span></div>
    <a class="btn go" href="/team#gw=${L.gw}">Full breakdown ›</a></div>`;
    return `<div class="card teamcard">${seg}${hero}<div class="pitchwrap">${FPL.pitch(L.xi,L.bench,"points")}</div></div>`}
  const n=NEXT;
  const hero=`<div class="lh"><div><div class="lk">GW${d.next_gw} · ${n?(d.checks&&d.checks.actual?"your FPL team":n.mine?"your lineup":"recommended lineup"):"loading"}${n&&n.chip?` · ${esc((CHIPS.find(c=>c[0]===n.chip)||[])[2]||n.chip)}`:""}</div>${n?`<div class="lp">${n.pts.toFixed(1)}<small>points projected</small></div>`:""}</div>${link(`/pick#gw=${d.next_gw}`,"Pick team")}</div>`;
  return `<div class="card teamcard">${seg}${hero}<div class="pitchwrap">${n?FPL.pitch(n.xi,n.bench,"projected"):`<p class="mut">${WAIT()}</p>`}</div></div>`;
}
function liveCard(p,seg){
  return `<div class="card teamcard"><div class="pitchwrap" style="padding:14px">${seg}<div class="ctl" style="display:flex;align-items:center;margin:0 0 8px"><b style="font-size:16px">Gameweek ${p.gw}</b><span style="flex:1"></span><a class="btn" href="/team#gw=${p.gw}">Full breakdown ›</a></div>${FPL.pitch(p.xi,p.bench,"points")}</div></div>`;
}
function loadLive(d){
  if(!d.live)return;
  const url=`/api/pitch?gw=${d.live.gw}`+(TEAM?`&team_id=${encodeURIComponent(TEAM)}`:"");
  const paint=p=>{if(p.mode==="live"){LIVEP=p;paintTeam()}};
  FPL.swr(url,paint).catch(()=>{});
  clearInterval(window._lv);window._lv=setInterval(async()=>{
    if(document.hidden)return;
    try{
      const r=await fetch(url);
      if(r.ok)paint(await r.json())
    }catch(e){}
  },60000);
}
function hero(d){
  return `<div class="ph"><h1>Gameweek ${d.next_gw}</h1><span class="sub">Deadline ${at(d.deadline)}</span></div>`;
}
function render(d,again){
  if(D&&D.steps.length&&!d.steps.length)return;       // a slower full payload already painted; ignore the light one
  D=d;
  const f=flow(d);
  $("hero").innerHTML=hero(d)+f.top;
  $("grid").innerHTML=`<div class="stack">${f.html}</div><div class="stack" id="teamcol">${teamBox(d)}</div>`;
  if(again)return;
  loadLive(d);if(!asked){asked=true;loadNext().catch(()=>{}).then(()=>{if(!NEXT){FAILED=true;render(D,true)}})}
}
document.addEventListener("click",e=>{const ck=e.target.closest("[data-ck]");if(ck)return tick(ck.dataset.ck);
  if(e.target.closest("[data-myteam]"))return FPL.enterTeam({gw:NEXT.gw,xi:NEXT.xi,bench:NEXT.bench,chip:NEXT.chip,chips:NEXT.chips,team:TEAM,done:()=>location.reload()});
  const v=e.target.closest("[data-view]");if(v){VIEW=v.dataset.view;return paintTeam()}
  const pc=e.target.closest(".pc[data-id]");if(pc)return FPL.openPlayer(Number(pc.dataset.id),NEXT&&PGW===NEXT.gw?{data:{mode:"projected",gw:NEXT.gw,xi:NEXT.xi,bench:NEXT.bench},team:TEAM}:{gw:PGW,team:TEAM});const b=e.target.closest("[data-apply]");if(!b)return;
  const s=D.steps.find(x=>x.id===b.dataset.apply)||{apply:null};const done=applySteps(D.next_gw,[s.apply]);if(done)done.then(()=>location.href=`/transfers#gw=${D.next_gw}`)});
const Q=TEAM?`team_id=${encodeURIComponent(TEAM)}`:"",fail=e=>{$("err").innerHTML=`<div class="card err">${esc(e.message)}</div>`};
FPL.swr("/api/home"+(Q?"?"+Q:""),d=>render(d)).catch(fail);                 // current state: instant
FPL.swr("/api/home?full=1"+(Q?"&"+Q:""),d=>render(d)).catch(()=>{});       // the transfer advice: fills in when ready
