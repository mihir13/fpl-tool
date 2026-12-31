const $=id=>document.getElementById(id),esc=FPL.esc,Q=TEAM?`team_id=${encodeURIComponent(TEAM)}`:"";
const FDR=FPL.FD;
const when=t=>new Date(t).toLocaleString([],{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const fxs=l=>l.map(f=>{
  const[c,t]=FDR[f[2]]||FDR[3];
  return `<span class="fdr" style="background:${c};color:${t}">${esc(f[0])} ${f[1]?"H":"A"}</span>`
}).join("")||`<span class="fdr fdr0">–</span>`;
const SEV=p=>["i","s","u"].includes(p.status)||p.chance===0;
let PAGE=0,ALL=null,PR=null,NW=null,sort="xp5",dir=-1,TAB=(location.hash.slice(1))||"all";
const TABS=["all","mine","compare","prices","injuries"];
const byId=id=>ALL&&ALL.players.find(p=>p.id===id);

/* ---------- All players ---------- */
const COLS=[["name","Player"],["team","Club"],["pos","Pos"],["price","£",1],["xp1","Next GW",1],["xp5","Next 5",1],["form","Form",1],["selected","Owned %",1],["yc","🟨",1],["fix","Fixtures"],["news",""]];
const WIDE=new Set(["team","pos","form","selected","yc","fix","news"]);      // on a phone these sit under the name or in the player page
const SK="fpl-players-f";
function saveF(){
  localStorage.setItem(SK,JSON.stringify({pos:$("pos").value,team:$("team").value,maxp:$("maxp").value,mine:$("mine").checked,fit:$("fit").checked,sort,dir}))
}
function loadF(){
  try{
    const f=JSON.parse(localStorage.getItem(SK)||"{}");
    if(f.pos!=null)$("pos").value=f.pos;
    if(f.team&&ALL.teams.includes(f.team))$("team").value=f.team;
    if(f.maxp)$("maxp").value=f.maxp;
    $("mine").checked=!!f.mine;
    $("fit").checked=!!f.fit;
    if(f.sort){
      sort=f.sort;
      dir=f.dir||-1
    }
  }catch(e){}
}
function renderAll(resetPage=true){
  document.querySelectorAll("#pp .pb").forEach(b=>b.classList.toggle("on",b.dataset.p===$("pos").value));saveF();
  const q=$("q").value.toLowerCase(),pos=$("pos").value,tm=$("team").value,mp=Number($("maxp").value)||99,mine=$("mine").checked,fit=$("fit").checked;
  let rows=ALL.players.filter(p=>(!q||p.name.toLowerCase().includes(q))&&(!pos||p.pos===pos)&&(!tm||p.team===tm)&&p.price<=mp&&(!mine||p.mine)&&(!fit||!SEV(p)));
  rows.sort((a,b)=>{const x=a[sort],y=b[sort];return (typeof x==="string"?x.localeCompare(y):x-y)*dir});
  if(!$("rc").innerHTML)$("rc").innerHTML=FPL.recalcBtn();
  const more=[tm,$("maxp").value,mine,fit].filter(Boolean).length;$("clr").hidden=!(q||pos||more);$("more").textContent=more?`Filters (${more})`:"Filters";
  const PS=100,pages=Math.max(1,Math.ceil(rows.length/PS));if(resetPage)PAGE=0;PAGE=Math.min(PAGE,pages-1);
  $("cnt").textContent=`${rows.length} players`;
  $("pg").innerHTML=pages>1?`<button data-pg="-1" ${PAGE?"":"disabled"}>‹ Prev</button><span class="mut">Page ${PAGE+1} of ${pages} · ${PAGE*PS+1}–${Math.min(rows.length,(PAGE+1)*PS)}</span><button data-pg="1" ${PAGE<pages-1?"":"disabled"}>Next ›</button>`:"";
  $("t").innerHTML=`<tr>${COLS.map(([k,l,n])=>`<th data-k="${k}" class="${k===sort?"s":""} ${n?"num":""} ${WIDE.has(k)?"wide":""}">${k==="xp1"?`GW${ALL.next_gw}`:l}${k===sort?(dir<0?" ▼":" ▲"):""}</th>`).join("")}</tr>`+
   rows.slice(PAGE*PS,(PAGE+1)*PS).map(p=>`<tr class="row ${p.mine?"mine":""}" data-id="${p.id}"><td><span class="who">${FPL.av(p.id,"s")}<a class="nm" href="/player/${p.id}"><b>${esc(p.name)}</b><small class="mut narrow">${esc(p.team)} · ${p.pos}${p.status!=="a"?` · <span class="${SEV(p)?"neg":"wn"}">${p.chance!=null?p.chance+"%":"out"}</span>`:""}</small><span class="narrow fxn">${fxs(p.fixtures.slice(0,2))}</span></a>${p.flag?`<span class="${p.flag==="rise"?"pos":"neg"}" style="font-size:11px">${p.flag==="rise"?"▲":"▼"}</span>`:""}</span></td><td class="wide">${FPL.badgeOf(p.id)} ${esc(p.team)}</td><td class="wide">${p.pos}</td>
    <td class="num">${p.price.toFixed(1)}</td><td class="num"><b>${p.xp1.toFixed(1)}</b></td><td class="num"><b>${p.xp5.toFixed(1)}</b></td><td class="num wide">${p.form}</td><td class="num wide">${p.selected}</td><td class="num wide">${p.yc?`<span class="ycb ${p.yc_to_ban===1?"r":p.yc_to_ban===2?"a":""}" title="${p.yc} yellow cards${p.yc_to_ban!=null?`; ${p.yc_to_ban} more for a ban (${p.yc_target} by his club's ${p.yc_target===5?"19th":p.yc_target===10?"32nd":"last"} league match)`:""}">${p.yc}</span>`:""}</td><td class="wide">${fxs(p.fixtures)}</td>
    <td class="wide">${p.status!=="a"||p.news?`<span class="pill ${SEV(p)?"todo":"watch"}" title="${esc(p.news)}">${p.chance!=null?p.chance+"%":p.status==="a"?"!":p.status}</span>`:""}</td></tr>`).join("");
}

/* ---------- Prices ---------- */
const eta=r=>r.eta===0?"tonight":r.eta===1?"in 2 nights":"in 3 nights";
// today's price and the one he is heading for: £5.5m → £5.4m
const moveTo=r=>`<span class="mv">£${r.price.toFixed(1)}m${r.expected!=null?` <span class="mut">→</span> <b class="${r.expected>r.price?"pos":"neg"}">£${r.expected.toFixed(1)}m</b>`:""}</span>`;
function prTable(rows,none){
  if(!rows.length)return `<p class="empty" style="margin:0">${none}</p>`;
  return `<table class="tbl">${rows.map(r=>`<tr class="row" data-id="${r.id}"><td><span class="who">${FPL.av(r.id,"s")}<span><a class="nm" href="/player/${r.id}"><b>${esc(r.name)}</b></a> <span class="mut">${esc(r.team)} ${r.pos}</span></span></span></td><td><span class="due">${moveTo(r)}<span class="far"><span class="prog"><i class="${r.pct>=0?"up":"dn"}" style="width:${Math.min(Math.abs(r.pct),100)}%"></i></span><span class="mut">${eta(r)}</span></span></span></td></tr>`).join("")}</table>`}
function renderPrices(){
  const d=PR,mv=d.squad.filter(r=>r.dir);
  const nw=d.next_window?new Date(d.next_window):null;
  $("v-prices").innerHTML=`<p class="mut" style="margin:0 0 12px">${nw?`Next price change: <b style="color:var(--fg)">${nw.toLocaleString([],{weekday:"short",hour:"2-digit",minute:"2-digit"})}</b>. `:""}A price moves when FPL's own progress bar is full.</p>
  <div class="card" style="margin-bottom:14px"><h2>In your squad</h2>${mv.length?mv.map(r=>`<div class="it due" data-id="${r.id}"><span class="who">${FPL.av(r.id,"s")}<span><a class="nm" href="/player/${r.id}"><b>${esc(r.name)}</b></a> ${r.dir==="rise"?'<span class="pos">▲ rising</span>':'<span class="neg">▼ falling</span>'} <span class="mut">${eta(r)}</span></span></span>${moveTo(r)}</div>`).join(""):`<p class="empty" style="margin:0">None of your players are due to change.</p>`}</div>
  <div class="two"><div class="card"><h2 class="pos">▲ Likely to rise</h2>${prTable(d.risers.slice(0,15),"Nothing close.")}</div><div class="card"><h2 class="neg">▼ Likely to fall</h2>${prTable(d.fallers.slice(0,15),"Nothing close.")}</div></div>
  <div class="card" style="margin-top:14px"><h2>Recent changes</h2>${d.log.length?`<table class="tbl">${d.log.slice(0,20).map(c=>`<tr class="row" data-id="${c.id}"><td class="mut">${when(c.ts)}</td><td><a class="nm" href="/player/${c.id}">${esc(c.name)}</a> <span class="mut">${esc(c.team)}</span></td><td class="num ${c.new>c.old?"pos":"neg"}">${c.old.toFixed(1)} → ${c.new.toFixed(1)}</td></tr>`).join("")}</table>`:`<p class="empty" style="margin:0">Nothing logged yet. Changes appear here after the next price window.</p>`}</div>`;
}

/* ---------- Injuries ---------- */
const cls={red:"todo",amber:"watch",green:"ok"};
const pl=p=>`<span class="pill ${cls[p.severity]}" >${esc(p.status_label)}${p.chance!=null&&p.chance>0?" "+p.chance+"%":""}</span>`;
function renderInjuries(){
  const d=NW,mine=d.current.filter(p=>p.mine),others=d.current.filter(p=>!p.mine);
  $("v-injuries").innerHTML=`<div class="two"><div class="stack"><div class="card"><h2>Your players</h2>${mine.length?mine.map(p=>`<div class="it mine" data-id="${p.id}"><span class="who">${FPL.av(p.id,"s")}<span><a class="nm" href="/player/${p.id}"><b>${esc(p.name)}</b></a> <span class="mut">${esc(p.team)}</span> ${pl(p)}<div class="mut">${esc(p.news)}</div></span></span></div>`).join(""):`<p class="empty" style="margin:0">All fit.</p>`}</div>
   <div class="card"><h2>Other popular players <span class="mut" style="font-weight:400">owned by 3%+</span></h2>${others.map(p=>`<div class="it" data-id="${p.id}"><span class="who">${FPL.av(p.id,"s")}<span><a class="nm" href="/player/${p.id}"><b>${esc(p.name)}</b></a> <span class="mut">${esc(p.team)} · ${p.owned}%</span> ${pl(p)}<div class="mut">${esc(p.news)}</div></span></span></div>`).join("")||`<p class="empty" style="margin:0">None.</p>`}</div></div>
   <div class="card"><h2>Recent changes</h2>${d.log.map(p=>`<div class="it ${p.mine?"mine":""}" data-id="${p.id}"><span class="who">${FPL.av(p.id,"s")}<span><a class="nm" href="/player/${p.id}"><b>${esc(p.name)}</b></a> <span class="mut">${esc(p.team)} · ${when(p.ts)}</span> ${pl(p)}<div class="mut">${esc(p.news)}</div></span></span></div>`).join("")||`<p class="empty" style="margin:0">Nothing logged yet. Status changes are recorded every 30 minutes from now on.</p>`}</div></div>`;
}

/* ---------- My 15: keep or sell, and the weeks ahead without a chip ---------- */
const VD={sell:"Sell",upgrade:"Upgrade if you can",watch:"Watch",keep:"Keep",bench:"Bench cover"};
const cellOf=(w,dim)=>{
  const f=w.fixtures[0],[c,t]=f?FDR[f.fdr]||FDR[3]:["#444","#ddd"];
  return `<div class="${dim?"off":""}"><small>GW${w.gw}</small><span class="o" style="background:${c};color:${t}">${w.fixtures.map(x=>esc(x.opp)+(x.home?" H":" A")).join("+")||"–"}</span><span class="x">${w.xp.toFixed(1)}</span></div>`
};
const gap18=d=>d.missing?`<p class="mut" style="margin:0 0 12px;font-size:13px">GW${d.missing} is not in these projections yet: FPL has not made it final. Minutes and recent points do include it.</p>`:"";
let MY=null,CP={a:null,b:null},CR={};
function renderMine(){
  const d=MY,n=k=>d.players.filter(p=>p.verdict===k).length,mv=d.path.flatMap(p=>p.moves),extra=d.moves_total-d.hold_total,g=d.gws;
  const sum=n("sell")?`${n("sell")} worth selling`:n("upgrade")?`${n("upgrade")} worth upgrading when you have a transfer to spare`:"Nobody needs to go";
  $("v-mine").innerHTML=`${gap18(d)}<div class="two"><div class="card"><h2>Keep or sell</h2><p class="mut" style="margin:0 0 6px;font-size:13px"><b style="color:var(--fg)">${sum}.</b> Judged by what the best affordable replacement would add from GW${g[1]} on${d.planned?`, after your ${d.planned} planned transfer${d.planned>1?"s":""}`:""}. Faded weeks are on your bench.</p>
   ${d.players.map(p=>`<div class="ks"><div class="t"><a class="who" href="/player/${p.id}" style="color:inherit;text-decoration:none">${FPL.av(p.id,"s")}<span><b>${esc(p.name)}</b> <span class="mut">${esc(p.team)} · ${p.pos}${p.new?" · new":""}</span></span></a><span class="vd ${p.verdict}">${VD[p.verdict]}</span></div>
     <p>${esc(p.reason)}</p><div class="wk">${p.weeks.map(w=>cellOf(w,!w.start)).join("")}</div>${p.best?`<button class="btn sm" data-cmp="${p.id},${p.best.id}" style="margin-top:8px">Compare with ${esc(p.best.name)}</button>`:""}</div>`).join("")}</div>
   <div class="card ahead" style="align-self:start"><h2>The weeks ahead without a chip</h2><p class="mut" style="margin:0 0 6px;font-size:13px">${mv.length?`Using only free transfers, these moves add about <b style="color:var(--fg)">${extra.toFixed(1)} points</b> over GW${g[1]}–${g[g.length-1]}.${extra<2?" That is very little, so your squad holds up: save transfers for injuries.":""}`:"Your squad holds up: no free transfer is clearly worth making in these weeks. Save them for injuries."}</p>
   ${d.path.map((p,i)=>`<div class="pth"><b>GW${p.gw}</b><span>${i===0?(d.chip?`<span class="mut">Your plan, with ${d.chip==="bboost"?"Bench Boost":d.chip==="3xc"?"Triple Captain":d.chip==="freehit"?"Free Hit":"Wildcard"}</span>`:'<span class="mut">Your plan</span>'):p.moves.length?p.moves.map(m=>`${esc(m.out_name)} → <b>${esc(m.in_name)}</b> <span class="mut">+${m.gain.toFixed(1)}${m.planned?", planned":""}</span>`).join("<br>"):`<span class="mut">No move · ${p.free} free transfer${p.free===1?"":"s"}</span>`}</span><b>${(i===0?p.hold:p.with_moves).toFixed(1)}</b></div>`).join("")}
   <p class="mut" style="margin:10px 0 0;font-size:12px">Projected points for your best eleven and captain. Later weeks are a rough guide.</p></div></div>`}

/* ---------- Compare: this one or that one ---------- */
const optOf=p=>`${p.name} (${p.team} ${p.pos})`;
const find=v=>{
  const s=v.trim().toLowerCase();
  if(!s||!ALL)return null;
  const x=ALL.players.find(p=>optOf(p).toLowerCase()===s);
  if(x)return x;
  const m=ALL.players.filter(p=>p.name.toLowerCase()===s);
  return m.length===1?m[0]:null
};
async function renderCompare(){
  if(!ALL){$("v-compare").innerHTML='<p class="mut"><span class="spin"></span> Loading players…</p>';return}
  if(!$("ca")){
    $("v-compare").innerHTML=`<div class="card"><div class="cin"><label>First player<input id="ca" list="plist" autocomplete="off" placeholder="Type a name"></label><label>Second player<input id="cb" list="plist" autocomplete="off" placeholder="Type a name"></label></div><datalist id="plist">${ALL.players.slice().sort((a,b)=>b.xp5-a.xp5).map(p=>`<option value="${esc(optOf(p))}">`).join("")}</datalist></div><div id="cres" style="margin-top:14px"></div>`;
    ["a","b"].forEach(k=>{
      $("c"+k).onchange=e=>{
        const p=find(e.target.value);
        CP[k]=p?p.id:null;
        if(!p&&e.target.value)$("cres").innerHTML='<p class="mut">No player by that name. Pick one from the list.</p>';else renderCompare()
      };
      $("c"+k).onfocus=e=>e.target.select()
    })
  }
  ["a","b"].forEach(k=>{const p=CP[k]&&byId(CP[k]);$("c"+k).value=p?optOf(p):""});
  history.replaceState(null,"","#compare"+(CP.a||CP.b?`=${CP.a||""},${CP.b||""}`:""));
  if(!CP.a||!CP.b){$("cres").innerHTML=`<p class="mut">Choose two players to see who is the better pick over the next six gameweeks.</p>`;return}
  const key=CP.a+","+CP.b;
  if(!CR[key]){
    $("cres").innerHTML='<p class="mut"><span class="spin"></span> Comparing…</p>';
    try{
      CR[key]=await get(`/api/compare?a=${CP.a}&b=${CP.b}${Q?"&"+Q:""}`)
    }catch(e){
      $("cres").innerHTML=`<div class="card err">${esc(e.message)}</div>`;
      return
    }
  }
  if(key!==CP.a+","+CP.b)return;
  const d=CR[key],A=d.a,B=d.b,
    row=(l,x,y,o={})=>{
      const hi=o.low?(x<y?1:x>y?2:0):(x>y?1:x<y?2:0),f=o.f||(v=>v==null?"–":v);
      return `<tr><td>${l}</td><td class="${!o.plain&&hi===1?"w":""}">${f(x)}</td><td class="${!o.plain&&hi===2?"w":""}">${f(y)}</td></tr>`
    },one=v=>v==null?"–":v.toFixed(1);
  $("cres").innerHTML=`${gap18(d)}<div class="card dec"><div class="dh"><small>${esc(A.name)} or ${esc(B.name)} · GW${d.gws[0]}–${d.gws[d.gws.length-1]}</small><span class="sure ${d.sure.level}">${esc(d.sure.label)}</span></div><h3>${esc(d.title)}</h3>${d.lines.map(l=>`<p style="margin:6px 0 0;font-size:14px;color:var(--mut)">${esc(l)}</p>`).join("")}</div>
  <div class="card" style="margin-top:14px"><table class="cmp"><tr><th></th>${[A,B].map(p=>`<th><a href="/player/${p.id}" style="color:inherit;text-decoration:none">${FPL.av(p.id,"m")}<br>${esc(p.name)}</a><br><small class="mut">${esc(p.team)} · ${p.pos}</small></th>`).join("")}</tr>
  ${row(`Projected, GW${d.gws[0]}–${d.gws[d.gws.length-1]}`,A.total,B.total,{f:one})}${row("Price",A.price,B.price,{low:1,f:v=>"£"+v.toFixed(1)+"m"})}${row("Last 6, average",A.avg,B.avg,{f:one})}${row("Last 6, 80+ minutes",A.full,B.full)}
  ${row("Season points",A.points,B.points)}${row("Goals + assists",A.goals+A.assists,B.goals+B.assists)}${row("Expected per 90",A.xgi90,B.xgi90,{f:v=>v==null?"–":v.toFixed(2)})}${["GK","DEF"].includes(A.pos)||["GK","DEF"].includes(B.pos)?row("Clean sheets",A.clean_sheets,B.clean_sheets)+row(`Clean sheet chance, GW${d.gws[0]}`,A.clean_sheet,B.clean_sheet,{f:v=>v==null?"–":v+"%"}):""}
  ${row("Yellow cards",A.yc,B.yc,{low:1})}${row("Owned by",A.owned,B.owned,{plain:1,f:v=>v+"%"})}</table>
  ${[A,B].map(p=>`<div style="margin-top:14px"><b>${esc(p.name)}</b> <span class="mut" style="font-size:13px">last ${p.recent.length}: ${p.recent.map(r=>r.pts).join(", ")}</span><div class="wk">${p.weeks.map(w=>cellOf(w)).join("")}</div></div>`).join("")}</div>`}

/* ---------- wiring ---------- */
document.addEventListener('keydown',e=>{
  if(e.key==='/'&&!/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)){
    e.preventDefault();
    $('q').focus()
  }
});
async function get(u){const r=await fetch(u);const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.detail||r.statusText);return j}
async function show(t){
  const cm=/^compare=(\d*),?(\d*)/.exec(t);if(cm){CP={a:Number(cm[1])||null,b:Number(cm[2])||null};t="compare"}
  TAB=TABS.includes(t)?t:"all";history.replaceState(null,"","#"+(cm?cm[0]:TAB));
  document.querySelectorAll("#tabs .tab").forEach(b=>b.classList.toggle("on",b.dataset.tab===TAB));
  TABS.forEach(k=>$("v-"+k).hidden=k!==TAB);
  $("err").innerHTML="";
  try{
    if(TAB==="mine"){
      if(!MY){
        $("v-mine").innerHTML='<p class="mut"><span class="spin"></span> Looking at your fifteen…</p>';
        MY=await get("/api/outlook?"+Q)
      }
      renderMine()
    }
    if(TAB==="compare")await renderCompare();
    if(TAB==="prices"){if(!PR)PR=await get("/api/prices?"+Q);renderPrices()}
    if(TAB==="injuries"){if(!NW)NW=await get("/api/news?"+Q);renderInjuries()}
  }catch(e){$("err").innerHTML=`<div class="card err">${esc(e.message)}</div>`}
}
document.addEventListener("click",e=>{
  const tb=e.target.closest("#tabs .tab");if(tb)return show(tb.dataset.tab==="compare"&&(CP.a||CP.b)?`compare=${CP.a||""},${CP.b||""}`:tb.dataset.tab);
  const cb=e.target.closest("[data-cmp]");if(cb){show("compare="+cb.dataset.cmp);return scrollTo({top:0})}
  const th=e.target.closest("th[data-k]");if(th&&ALL){
    const k=th.dataset.k;
    if(k==="fix"||k==="news")return;
    if(k===sort)dir=-dir;else{
      sort=k;
      dir=["name","team","pos"].includes(k)?1:-1
    }
    return renderAll()
  }
  const pg=e.target.closest("#pg button");if(pg&&ALL){PAGE+=Number(pg.dataset.pg);renderAll(false);window.scrollTo({top:0});return}
  const r=e.target.closest("tr.row,.it[data-id]");if(r&&!e.target.closest("a"))location.href="/player/"+r.dataset.id;
});
document.addEventListener("click",e=>{
  if(e.target.id==="more"){
    const on=$("filt").classList.toggle("open");
    e.target.setAttribute("aria-expanded",on);
    return
  }
  if(e.target.id==="clr"&&ALL){
    ["q","pos","team","maxp"].forEach(i=>$(i).value="");
    $("mine").checked=$("fit").checked=false;
    renderAll();
    return
  }
  const b=e.target.closest("#pp .pb");
  if(b&&ALL){
    $("pos").value=b.dataset.p;
    renderAll()
  }
});
["q","pos","team","maxp","mine","fit"].forEach(i=>$(i).oninput=$(i).onchange=()=>ALL&&renderAll());
let _first=true;
function initAll(j){
  ALL=j;$("sub").textContent=`projections for GW${ALL.horizon[0]}–${ALL.horizon[1]}`;
  if(_first){
    $("team").innerHTML+=ALL.teams.map(t=>`<option>${esc(t)}</option>`).join("");
    loadF();
    {
      const qq=new URLSearchParams(location.search).get("q");
      if(qq){
        $("q").value=qq;
        $("pos").value="";
        $("team").value="";
        $("mine").checked=false;
        $("fit").checked=false;
        $("maxp").value=""
      }
    }
  }
  _first=false;renderAll(false);if(TAB==="compare")renderCompare();
}
show(TAB);addEventListener("hashchange",()=>show(location.hash.slice(1)||"all"));
FPL.swr("/api/players?"+Q,initAll).catch(e=>{$("err").innerHTML=`<div class="card err">${esc(e.message)}</div>`});
