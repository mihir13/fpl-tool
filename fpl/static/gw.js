/* Shared by the Team, Pick Team and Transfers pages. Each page sets TEAM, loads this, then runs its own script. */
let P=JSON.parse(localStorage.getItem("fpl-plan2")||'{"transfers":[],"chips":[]}');
const savePlan=()=>{localStorage.setItem("fpl-plan2",JSON.stringify(P));FPL.state.changed()};const hasPlan=()=>P.transfers.length||P.chips.length;
// a player can only be sold once per gameweek: repair plans saved with a repeated sale (the latest choice wins)
P.transfers=P.transfers.filter((t,i,a)=>!a.slice(i+1).some(u=>u.gw===t.gw&&u.out===t.out));savePlan();
const CHIPINFO={wildcard:"Unlimited free transfers for one gameweek, and the changes stay.",freehit:"Unlimited transfers for one gameweek only; your squad returns next week.",bboost:"Points from your four bench players count this gameweek.","3xc":"Your captain scores triple instead of double this gameweek."};
const CHIPS={wildcard:"Wildcard",freehit:"Free Hit",bboost:"Bench Boost","3xc":"Triple Captain"};
const FDR=FPL.FD;
const $=id=>document.getElementById(id),esc=FPL.esc;
const fmtDate=(iso,o)=>iso?new Date(iso).toLocaleString("en-GB",{timeZone:"Europe/London",...o}):"";
const sgn=v=>(v>=0?"+":"")+v;
const pfl=f=>f&&f.dir?` <span class="pf ${f.dir}" title="${f.dir==='rise'?'Price rise':'Price fall'} ${f.eta===0?'expected next window':'within '+(f.eta+1)+' windows'}">${f.dir==='rise'?'▲':'▼'}</span>`:"";
async function post(url,body){
  const r=await fetch(url+(TEAM?`?team_id=${encodeURIComponent(TEAM)}`:""),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.detail||r.statusText);return j}
const teamQ=lead=>TEAM?`${lead}team_id=${encodeURIComponent(TEAM)}`:"";
async function getJSON(url){const r=await fetch(url);if(!r.ok)throw new Error((await r.json().catch(()=>({}))).detail||r.statusText);return r.json()}
/* the squad for a gameweek, with the saved plan applied */
const getPitch=g=>hasPlan()?post("/api/pitch",{gw:g||null,transfers:P.transfers,chips:P.chips}):getJSON(`/api/pitch?${g?`gw=${g}&`:""}${teamQ("")}`);
/* moves already marked as made on FPL (possibly on another device) must not also stay in the plan */
async function dropMade(){
  if(!P.transfers.length)return;
  const r=await getJSON("/api/made"+teamQ("?")).catch(()=>null);
  if(r){P.transfers=P.transfers.filter(t=>!(t.gw===r.gw&&r.moves.some(m=>m.out===t.out&&m.in===t.in)));savePlan()}}
/* before a page first draws: fetch the plan saved from any device */
async function boot(){
  await FPL.state.pull();
  try{P=JSON.parse(localStorage.getItem("fpl-plan2"))||P}catch(e){}
  await dropMade();
}
/* gameweek strip and title: future=false shows played gameweeks, true the upcoming ones */
function drawStrip(d,future,ledger,livepts){
  const tag=d.mode==="live"?'<span class="tag live">Live</span>':d.provisional?'<span class="tag">Provisional</span>':"";
  $("title").textContent="GW"+d.gw;$("gwtags").innerHTML=tag+(d.chip?`<span class="tag chip">${esc(CHIPS[d.chip]||d.chip)}</span>`:"");
  const LO=future?d.current_gw+1:1,HI=future?38:d.current_gw;
  $("prev").disabled=d.gw<=LO;$("next").disabled=d.gw>=HI;
  $("strip").innerHTML=d.gws.filter(g=>future?g.gw>d.current_gw:g.gw<=d.current_gw).map(g=>{
    const fut=g.gw>d.current_gw,L=fut?ledger[g.gw]:null,tr=P.transfers.filter(t=>t.gw===g.gw).length,ch=P.chips.find(c=>c.gw===g.gw);
    const mk=!fut?`<span class="mk">${g.current?"LIVE":""}</span>`:ch?`<span class="mk ch">${esc(CHIPS[ch.chip])}</span>`:L&&L.hit?`<span class="mk hit">${tr} tr · −${L.hit}</span>`:tr?`<span class="mk ch">${tr} tr</span>`:`<span class="mk">${L&&hasPlan()?L.ft_before+" FT":""}</span>`;
    const cmp=!fut&&!g.current&&g.points!=null&&g.average?(g.points>=g.average?"up":"dn"):"";
    return `<button class="gwb ${cmp} ${g.gw===d.gw?"sel":""} ${g.current?"cur":""} ${fut?"fut":""}" data-gw="${g.gw}" title="${g.points!=null?`Scored ${g.points}${g.average?` (average ${g.average})`:""} · `:""}Deadline ${fmtDate(g.deadline,{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}"><small>GW${g.gw}</small><b>${(g.current&&livepts&&livepts.gw===g.gw?livepts.points:g.points)??(fut?fmtDate(g.deadline,{day:"numeric",month:"short"}):"·")}</b>${mk}</button>`
  }).join("");
  $("now").hidden=d.gw===(future?d.current_gw+1:d.current_gw);
  centreStrip();
}
function centreStrip(){
  const sel=document.querySelector(".gwb.sel");
  if(sel)$("strip").scrollTo({left:sel.offsetLeft-$("strip").clientWidth/2+sel.offsetWidth/2,behavior:"smooth"})
}
function wireStrip(go,getData,home){
  $("sl").onclick=()=>$("strip").scrollBy({left:-300,behavior:"smooth"});$("sr").onclick=()=>$("strip").scrollBy({left:300,behavior:"smooth"});
  $("allgw").onclick=()=>{
    const open=$("stripw").classList.toggle("open");
    $("allgw").setAttribute("aria-expanded",open);
    $("allgw").textContent=open?"All ▴":"All ▾";
    centreStrip()
  };
  $("now").onclick=()=>go(home(getData()));$("prev").onclick=()=>go(getData().gw-1);$("next").onclick=()=>go(getData().gw+1);
  $("strip").onclick=e=>{const b=e.target.closest(".gwb");if(b)go(Number(b.dataset.gw))};
  document.addEventListener("keydown",e=>{
    const d=getData();
    if(!d||document.querySelector("dialog[open]")||/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)||$("gwbar").style.display==="none")return;
    if(e.key==="ArrowLeft"&&!$("prev").disabled)go(d.gw-1);
    if(e.key==="ArrowRight"&&!$("next").disabled)go(d.gw+1)
  });
}
const hashGw=()=>Number((location.hash.match(/gw=(\d+)/)||[])[1])||null;
