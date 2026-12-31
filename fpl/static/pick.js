/* Pick Team: starters, bench order, captain and vice-captain for an upcoming gameweek, as on FPL.
   It begins with the recommended lineup. Changes are saved per gameweek and shared between your devices; FPL itself is not touched.
   Bench Boost and Triple Captain open as a simulation; nothing is saved until you keep one. Wildcard and Free Hit need new
   players, so they live on Transfers. */
const { POS, byId: squadOf, recommended: recOf, legal, restore: restoreFor, same, points: pointsFor } = FPL.lineup;
let data = null, L = null, sel = null, LEDGER = {}, warn = "";
const CAP = {}; let capOpen = false;          // captain decisions by gameweek and eleven
let sim = null, busy = null, seq = 0;         // sim: {chip, base: {data, L}} while trying a chip
const REBUILD = c => c === "wildcard" || c === "freehit";
const savedChip = g => (P.chips.find(x => x.gw === g) || {}).chip;
const store = () => { try { return JSON.parse(localStorage.getItem("fpl-lineup") || "{}") } catch (e) { return {} } };
const byId = () => squadOf(data), recommended = () => recOf(data), points = l => pointsFor(data, l);

function save() {
  if (sim) return;                              // trying things out: nothing is stored
  const all = store(), m = byId();
  if (same(L, recommended()) && !(all[data.gw] || {}).pin) delete all[data.gw];       // follow the recommendation as projections change
  else all[data.gw] = { ...L, pos: Object.fromEntries([...m].map(([i, p]) => [i, p.pos])), ...((all[data.gw] || {}).pin ? { pin: true } : {}) };      // pin: already set on FPL, so it no longer follows the projections
  for (const g of Object.keys(all)) if (Number(g) <= data.current_gw) delete all[g];
  localStorage.setItem("fpl-lineup", JSON.stringify(all));
  FPL.state.changed();
}
/* swap two players if FPL would allow it; returns the new lineup or null */
function swapped(a, b) {
  const m = byId(), l = { ...L, xi: [...L.xi], bench: [...L.bench] };
  if (a === b || (m.get(a).pos === "GK") !== (m.get(b).pos === "GK")) return null;
  const ia = l.bench.indexOf(a), ib = l.bench.indexOf(b);
  if (ia >= 0 && ib >= 0) { l.bench[ia] = b; l.bench[ib] = a; return l }
  if (ia < 0 && ib < 0) return null;
  const on = ia >= 0 ? a : b, off = ia >= 0 ? b : a;
  l.bench[l.bench.indexOf(on)] = off; l.xi[l.xi.indexOf(off)] = on;
  if (!legal(l.xi, m)) return null;
  if (l.c === off) l.c = on; if (l.v === off) l.v = on;        // the armband passes to the player coming on
  return l;
}
function armband(id, key) {
  const other = key === "c" ? "v" : "c";
  if (L[other] === id) L[other] = L[key];
  L[key] = id; sel = null; save(); draw();
}

const fixtures = p => (p.fixtures || []).map(f => { const [c, t] = FDR[f.fdr] || FDR[3]; return `<i style="background:${c};color:${t}">${esc(f.opp)} ${f.home ? "H" : "A"}</i>` }).join("") || '<i style="background:#444;color:#ddd">BLANK</i>';
function card(id) {
  const p = byId().get(id), cls = sel == null ? "" : sel === id ? "on" : swapped(sel, id) ? "can" : "dim";
  const arm = L.c === id ? `<span class="arm c">${data.chip === "3xc" ? "3×" : "C"}</span>` : L.v === id ? '<span class="arm">V</span>' : "";
  return `<div class="txc ${cls}"><button class="b" data-pk="${id}">${FPL.av(id, "m")}<b>${esc(p.name)}${pfl(p.price_flag)}</b><span class="fx">${fixtures(p)}</span><small>${p.xp.toFixed(1)} pts${p.p_play < .75 ? " · ⚠" : ""}</small></button>${arm}</div>`;
}
function bar() {
  if (sel != null) {
    const p = byId().get(sel), start = L.xi.includes(sel);
    return `<div class="txmsg"><span><b>${esc(p.name)}</b></span><small class="mut">Tap a highlighted player to swap them.</small></div>
      ${start ? `<button class="btn pri" data-cap="${sel}" ${L.c === sel ? "disabled" : ""}>Captain</button><button class="btn" data-vice="${sel}" ${L.v === sel ? "disabled" : ""}>Vice</button>` : ""}<button class="btn" data-prof="${sel}">Profile</button><button class="btn" data-cancel aria-label="Cancel">✕</button>`;
  }
  if (sim) return `<div class="txmsg"><span><b>Simulating ${CHIPS[sim.chip]}</b></span><small class="mut">Nothing is saved, and your real team is unchanged.</small></div><button class="btn" data-exit>Exit</button><button class="btn pri" data-keep>Keep in my plan</button>`;
  const custom = !same(L, recommended());
  return `<div class="txmsg">${custom ? "<span>Your lineup is saved</span>" : '<span class="pos">✓ Recommended lineup</span>'}<small class="mut">Tap a player to captain or substitute them. Set the same team on FPL.</small></div><a class="btn" href="https://fantasy.premierleague.com/my-team" target="_blank" rel="noopener">Open FPL ↗</a>${custom ? '<button class="btn pri" data-rec>Use recommended</button>' : ""}`;
}
/* the captain decision for this eleven: fetched once, redrawn from the cache */
const capKey = () => `${data.gw}|${data.chip || ""}|${[...L.xi].sort((a, b) => a - b).join(",")}`;
function captainBox(caps, m) {
  const k = capKey(), d = CAP[k];
  if (d === undefined) {
    CAP[k] = null;
    post("/api/decision/captain", { gw: data.gw, xi: L.xi, captain: L.c, chip: data.chip || null }).then(j => { CAP[k] = j; if (k === capKey()) draw() }).catch(e => { CAP[k] = { error: e.message }; if (k === capKey()) draw() });
  }
  const odds = d && d.options ? Object.fromEntries(d.options.map(o => [o.id, o])) : {};
  const rows = caps.map(i => { const p = m.get(i), o = odds[i]; return `<div class="capr"><span class="who">${FPL.av(i, "s")}<span><b>${esc(p.name)}</b><small class="mut">${o ? `${Math.round(o.haul * 100)}% score 10+${o.if_blank != null ? ` · blank ${FPL.places(o.if_blank)}` : ""}${o.top10k != null ? ` · top 10k ${o.top10k}%` : ""}` : ""}</small><span class="txc"><span class="fx" style="justify-content:flex-start">${fixtures(p)}</span></span></span></span><b class="m">${p.xp.toFixed(1)}</b>${L.c === i ? '<span class="tag good">Captain</span>' : `<button class="btn sm" data-cap="${i}">Set</button>`}</div>` }).join("");
  const list = `<div style="margin-top:8px"><b>Compare captains</b>${rows}</div>`;
  if (d === null || d === undefined) return FPL.deciding(`Captain · GW${data.gw}`);
  if (d.error) return `<div class="card"><b>Captain options</b><p class="mut" style="margin:4px 0">${esc(d.error)}</p>${rows}</div>`;
  const set = L.c === d.pick ? '<span class="tag good">Captain on this team</span>' : `<button class="btn pri" data-cap="${d.pick}">Make ${esc(m.get(d.pick).name)} captain</button><span class="mut" style="align-self:center;font-size:13px">You have ${esc(m.get(L.c).name)}</span>`;
  return FPL.decision(d, { action: set, extra: list, open: capOpen, id: "cap" });
}
function draw() {
  const m = byId(), rec = recommended(), total = points(L), diff = Math.round((total - points(rec)) * 10) / 10;
  const li = (k, v, c) => `<div class="li ${c || ""}"><small>${k}</small><b>${v}</b></div>`;
  const pl = (sim ? sim.base.data : data).plan, saved = savedChip(data.gw);
  const chips = ["bboost", "3xc"].map(c => {
    const on = data.chip === c, ok = on || (!REBUILD(saved) && (P.chips.some(x => x.chip === c) || pl.chips_avail.includes(c)));
    return `<button class="btn sm ${on ? "pri" : ""}" data-chip="${c}" ${ok && !busy ? "" : "disabled"} title="${ok ? CHIPINFO[c] : REBUILD(saved) ? "One chip per gameweek" : "Not available: already used"}" style="${ok ? "" : "opacity:.35"}">${CHIPS[c]}</button>`;
  }).join("");
  let note = "";
  if (busy) note = `<div class="take"><span class="spin"></span> Trying ${CHIPS[busy]} in GW${data.gw}…</div>`;
  else if (sim) {
    const d = Math.round((points(L) - sim.base.points) * 10) / 10;
    note = `<div class="take"><b>Simulation: ${CHIPS[sim.chip]} in GW${data.gw}.</b> <b class="${d >= 0 ? "pos" : "neg"}">${sgn(d)} pts</b> against ${saved ? "your saved plan" : "no chip"}.</div>`;
  } else if (saved) note = `<div class="take" style="display:flex;gap:10px;align-items:center"><span><b>${CHIPS[saved]}</b> is in your plan for this gameweek.</span><button class="btn sm" data-unchip style="margin-left:auto">Remove${REBUILD(saved) ? " it and its transfers" : ""}</button></div>`;
  const form = POS.slice(1).map(k => L.xi.filter(i => m.get(i).pos === k).length).join("-");
  const caps = [...L.xi].sort((a, b) => m.get(b).xp - m.get(a).xp).slice(0, 5);
  const inn = rec.xi.filter(i => !L.xi.includes(i)), out = L.xi.filter(i => !rec.xi.includes(i)), name = i => esc(m.get(i).name);
  const advice = [inn.length ? `Start <b>${inn.map(name).join(", ")}</b> instead of ${out.map(name).join(", ")}` : "", ""].filter(Boolean);
  $("lineup").innerHTML = `${warn}<div class="ledger txl three">${li("Projected points", `${total.toFixed(1)}${diff && !sim ? ` <span class="${diff > 0 ? "pos" : "neg"}" style="font-size:12px">${sgn(diff)}</span>` : ""}`, "g")}${li("Captain", name(L.c))}${li("Formation", form)}</div>
  <div class="txchips"><span class="mut">Try a chip</span>${chips}<a class="mut" href="/transfers#gw=${data.gw}" style="color:var(--acc);margin-left:auto">Wildcard, Free Hit and transfers →</a>${data.gw === data.current_gw + 1 && !new URLSearchParams(location.search).has("team_id") ? '<button class="lnk" data-myteam>Enter my FPL team</button>' : ""}</div>${note}
  <div class="lugrid"><div class="lu"><div class="pitchbox txpitch">${POS.map(k => `<div class="txrow">${L.xi.filter(i => m.get(i).pos === k).map(card).join("")}</div>`).join("")}
    <div class="lubench"><div class="txrow">${L.bench.map((i, n) => `<div><span class="lbl">${n ? `Sub ${n} · ${m.get(i).pos}` : "Sub GK"}</span>${card(i)}</div>`).join("")}</div></div></div>
    <div class="actbar">${bar()}</div></div>
  <div class="stack side">${captainBox(caps, m)}${advice.length ? `<div class="card"><b>The app would change</b>${advice.map(a => `<p style="margin:6px 0 0">${a}</p>`).join("")}</div>` : ""}</div></div>`;
}

/* show the team with a chip played, without touching the saved plan */
async function simulate(chip) {
  const mine = ++seq, base = sim ? sim.base : { data, L, points: points(L) }, g = base.data.gw;
  sim = null; data = base.data; L = base.L; sel = null;
  if (savedChip(g) === chip) return draw();                     // already what is shown
  busy = chip; $("err").innerHTML = ""; draw();
  try {
    const d = await post("/api/pitch", { gw: g, transfers: P.transfers.filter(t => t.gw <= g), chips: [...P.chips.filter(c => c.gw < g && c.chip !== chip), { gw: g, chip }] });
    if (mine !== seq) return;
    sim = { chip, base }; data = d; L = restore(d);
  } catch (e) { if (mine === seq) $("err").innerHTML = `<div class="card err">Could not simulate ${CHIPS[chip]}: ${esc(e.message)}</div>` }
  if (mine === seq) { busy = null; draw(); drawStrip(data, true, LEDGER) }
}
function exitSim() { seq++; busy = null; if (sim) { data = sim.base.data; L = sim.base.L; sim = null } sel = null; draw(); drawStrip(data, true, LEDGER) }
/* take a chip out of the plan; a Wildcard or Free Hit takes its transfers with it (without it they would cost points) */
function dropChip(match) {
  for (const x of P.chips.filter(match)) if (REBUILD(x.chip)) P.transfers = P.transfers.filter(t => t.gw !== x.gw);
  P.chips = P.chips.filter(x => !match(x));
}
function keep() {
  const g = data.gw, c = sim.chip, half = n => n >= 20 ? 2 : 1;
  const moved = P.chips.find(x => x.chip === c && x.gw !== g && half(x.gw) === half(g));
  if (moved && !confirm(`${CHIPS[c]} is planned for GW${moved.gw}. Move it to GW${g}?`)) return;
  dropChip(x => x.gw === g || x === moved);
  P.chips.push({ gw: g, chip: c }); savePlan();
  sim = null; save(); load(g);
}

async function load(g) {
  seq++; sim = null; busy = null; $("err").innerHTML = ""; warn = ""; document.body.style.cursor = "progress";
  try {
    let d;
    try { d = await getPitch(g) }
    catch (e) {           // a plan that no longer fits the squad must not take this page down with it
      if (!hasPlan()) throw e;
      d = await getJSON(`/api/pitch?${g ? `gw=${g}&` : ""}${teamQ("")}`);
      warn = `<div class="card err" style="margin-bottom:10px">Showing your current squad: the saved transfer plan could not be applied (${esc(e.message)}). <a href="/transfers#gw=${d.gw}">Fix it on Transfers</a></div>`;
    }
    if (d.mode !== "projected") { if (g) return location.replace("/team#gw=" + g); return load(d.current_gw + 1) }
    data = d; sel = null; L = restoreFor(d); history.replaceState(null, "", `#gw=${d.gw}`);
    if (d.plan) LEDGER = Object.fromEntries(d.plan.ledger.map(r => [r.gw, r]));
    drawStrip(d, true, LEDGER); draw();
  } catch (e) { $("err").innerHTML = `<div class="card err">${esc(e.message)}</div>` }
  finally { document.body.style.cursor = "" }
}
wireStrip(load, () => data, d => d.current_gw + 1);
document.addEventListener("toggle", e => { if (e.target.dataset && e.target.dataset.dec === "cap") capOpen = e.target.open }, true);
document.addEventListener("click", e => {
  const hit = a => e.target.closest(`[data-${a}]`); let b;
  if ((b = hit("pk"))) { const id = Number(b.dataset.pk), l = sel == null ? null : swapped(sel, id); if (l) { L = l; sel = null; save() } else sel = sel === id ? null : id; return draw() }
  if ((b = hit("cap"))) return armband(Number(b.dataset.cap), "c");
  if ((b = hit("vice"))) return armband(Number(b.dataset.vice), "v");
  if ((b = hit("prof"))) return FPL.openPlayer(Number(b.dataset.prof), { data, team: TEAM });
  if (hit("cancel")) { sel = null; return draw() }
  if (hit("rec")) { L = recommended(); sel = null; save(); return draw() }
  if ((b = hit("chip")) && !b.disabled) { const c = b.dataset.chip; return sim && sim.chip === c ? exitSim() : simulate(c) }
  if (hit("myteam")) {
    const m = byId(), as = i => ({ ...m.get(i), captain: L.c === i, vice: L.v === i });
    return FPL.enterTeam({ gw: data.gw, xi: L.xi.map(as), bench: L.bench.map(as), chip: data.chip, chips: data.plan.chips_avail, team: TEAM,
      done: () => { P = JSON.parse(localStorage.getItem("fpl-plan2")); load(data.gw) } });
  }
  if (hit("exit")) return exitSim();
  if (hit("keep")) return keep();
  if (hit("unchip")) { const g = data.gw; dropChip(x => x.gw === g); savePlan(); return load(g) }
});
addEventListener("hashchange", () => { const g = hashGw(); if (g && data && g !== data.gw) load(g) });
boot().then(() => load(hashGw()));
