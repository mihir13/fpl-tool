const $=id=>document.getElementById(id),esc=FPL.esc,q=TEAM?`team_id=${encodeURIComponent(TEAM)}`:"";
const CH={wildcard:["🃏","Wildcard"],freehit:["⚡","Free Hit"],bboost:["🪑","Bench Boost"],"3xc":["👑","Triple Captain"]};
const sg=v=>(v<0?"−":"+")+Math.abs(v).toFixed(1);
let N=8,MINE=false,SORT=false,MODEL=true,TK=null,TAB=location.hash==="#strength"?"strength":"fixtures";
// one row for each chip you still hold; the weekly bars only when there is more than one week to choose from
function heldRow(c,d){
  const [icon,name]=CH[c.chip],f=c.field||{},w=c.plan_gw||c.best_gw,ks=d.gws.filter(g=>c.relative[g]!=null),mx=Math.max(...ks.map(g=>c.relative[g]),1),now=w===d.gw;
  const mine=(d.saved_chips||{})[c.chip],bits=[`${sg(c.relative[w])} points against the field`];
  if(c.detail&&c.detail[w])bits.push(`${c.detail[w].xi_new} new players in your eleven`);
  if(f.used_share!=null&&c.chip!=="wildcard")bits.push(`${Math.round(f.used_share*100)}% of managers have played theirs`);
  if(mine&&mine!==w)bits.push(`your plan has it in GW${mine}`);
  return `<div class="hc"><span class="i">${icon}</span><h3>${name}</h3><span class="tag${now?" chip":""}">${now?"This week":`GW${w}`}${mine===w?" · in your plan":""}</span><small>${bits.join(" · ")}</small>
    ${ks.length>1?`<div class="bars">${ks.map(g=>`<span class="${g===w?"b":""}" title="GW${g}: ${sg(c.relative[g])} against the field (${sg(c.my_gain[g])} for you)"><i style="height:${Math.max(2,c.relative[g]/mx*34)}px"></i>${g}</span>`).join("")}</div>`:""}</div>`}
function chips(d){
  $("dec").innerHTML=d.decision?FPL.decision(d.decision):"";
  const have=new Set(d.chips.map(c=>c.chip)),left=(d.available||[]).filter(c=>!have.has(c)),used=d.used||[],many=d.gws.length>1;
  const rows=d.chips.slice().sort((a,b)=>(a.plan_gw||99)-(b.plan_gw||99)).map(c=>heldRow(c,d)).join("")+left.map(c=>`<div class="hc"><span class="i">${CH[c][0]}</span><h3>${CH[c][1]}</h3><span class="tag">Not played</span><small>No good week found yet</small></div>`).join("");
  $("chips").innerHTML=`<div class="ctl"><b style="font-size:16px">${d.half_end<38?"First-half chips":"Second-half chips"}</b><span class="mut">expire after GW${d.half_end}</span><span class="sp"></span>${FPL.recalcBtn()}</div>
  ${rows?`<div class="held${d.chips.length>1?" wide2":""}">${rows}</div>`:""}
  ${used.length?`<p class="usedc"><span class="mut">Played:</span> ${used.map(u=>`<span>${CH[u.chip][0]} ${CH[u.chip][1]} <span class="mut">GW${u.gw}</span></span>`).join(" · ")}</p>`:""}
  ${d.half_end<38?`<p class="mut" style="margin:8px 0 0">You get all four again from GW${d.half_end+1}.</p>`:""}
  ${rows?`<details class="how"><summary>How this is worked out</summary><p>“Against the field” is your gain minus what the average manager gains from chips that week.${many?" Each bar is one gameweek and the green one is the suggested week. Only one chip can be played per gameweek, so the suggested week is not always a chip's tallest bar.":""} Doubles and blanks change the picture once they are scheduled.</p></details>`:""}`}
function teams(){
  const rows=TK.rows.slice().sort((a,b)=>b.xgf-a.xgf),F={W:"var(--acc)",D:"var(--mut)",L:"var(--bad)"};
  return `<div class="tk"><table class="tbl"><tr><th style="text-align:left">Club</th><th>Goals for</th><th>Goals against</th><th>Last 5</th><th>Out injured</th></tr>${rows.map(r=>`<tr class="${r.mine?"mine":""}"><td class="t">${esc(r.short)}</td><td>${r.xgf.toFixed(2)}</td><td>${r.xga.toFixed(2)}</td><td style="white-space:nowrap">${r.form.map(x=>`<b style="color:${F[x]}">${x}</b>`).join(" ")}</td><td class="${r.missing>.15?"neg":"mut"}">${Math.round(r.missing*100)}%</td></tr>`).join("")}</table></div>
  <p class="mut" style="margin:10px 0 0">Expected goals per game from the model: real goals blended with xG, recent games weighted more. “Out injured” is the share of a club's playing time held by injured or doubtful players. Your clubs are in green.</p>`}
const seg=(id,label,opts)=>`<div><small>${label}</small><div class="seg" id="${id}">${opts.map(([v,t,on,tip])=>`<button data-v="${v}" class="${on?"on":""}"${tip?` title="${tip}"`:""}>${t}</button>`).join("")}</div></div>`;
function fx(){
  document.querySelectorAll("#tabs .tab").forEach(b=>b.classList.toggle("on",b.dataset.tab===TAB));
  if(!TK)return;
  $("fx").innerHTML=TAB==="strength"?teams():`<div class="opts">${seg("sn","Gameweeks",[5,8,12].map(n=>[n,n,n===N]))}${seg("sm","Clubs",[["all","All",!MINE],["mine","Mine",MINE]])}${seg("sd","Difficulty",[[1,"Model",MODEL,"Expected goals from form, xG/xGA and injuries"],[0,"FPL",!MODEL,"FPL's own 1-5 rating"]])}${seg("ss","Order",[[0,"Mine first",!SORT],[1,"Easiest",SORT]])}</div>
  ${FPL.ticker(TK,{mine:MINE,sort:SORT,model:MODEL})}
  <p class="key">Easier ${[1,2,3,4,5].map(n=>`<i style="background:${FPL.FD[n][0]}"></i>`).join("")} Harder <span>· Avg: lower is easier · ×2 means you own two of their players</span></p>`}
async function loadFx(){const r=await fetch(`/api/ticker?n=${N}${q?"&"+q:""}`);TK=await r.json();fx()}
document.addEventListener("click",e=>{
  const t=e.target.closest("#tabs .tab");if(t){
    TAB=t.dataset.tab;
    history.replaceState(null,"",TAB==="strength"?"#strength":location.pathname+location.search);
    return fx()
  }
  const b=e.target.closest(".opts .seg button");if(!b)return;
  const v=b.dataset.v,id=b.closest(".seg").id;
  if(id==="sn"){N=Number(v);return loadFx()}
  if(id==="sm")MINE=v==="mine";if(id==="sd")MODEL=v==="1";if(id==="ss")SORT=v==="1";fx()});
FPL.swr("/api/chips"+(q?"?"+q:""),chips).catch(e=>{$("chips").innerHTML=`<p class="err">${esc(e.message)}</p>`});
loadFx().catch(e=>{$("fx").innerHTML=`<p class="err">${esc(e.message)}</p>`});
