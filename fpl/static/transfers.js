/* The Transfers screen, laid out the way FPL does it: your squad on the left, the player market on the right.
   Tap ✕ to sell, + to buy. Bank, free transfers and cost update instantly; a finished, legal set of moves is saved to the plan.
   Uses gw.js, suggest.js and the globals of transfers.html: data, BASE, load, markMade. */
const TX = (() => {
  const POS = ["GK", "DEF", "MID", "FWD"];
  let ALL = null, base = null, D = null, busy = 0, queue = Promise.resolve();
  let best = null, finding = null;      // best: the app's Wildcard / Free Hit team now shown, with what it replaced
  let arrange = false, sel = null;      // arranging the XI and bench: the player picked up for a swap
  let view = /tab=suggest/.test(location.hash) ? "sug" : "players", f = { pos: "", q: "", sort: "xp5", club: "", afford: true, n: 40 }, slot = null, notice = "";
  const el = () => $("sugtab");
  /* Suggestions and Insights rest on what is known now (form, news, top-manager squads), so only the upcoming gameweek has them */
  const upcoming = () => data.gw === data.current_gw + 1;
  const side = () => upcoming() ? view : "players";
  const t10 = v => Math.round(v * 10);
  const gwMoves = () => P.transfers.filter(t => t.gw === data.gw).map(t => ({ out: t.out, in: t.in }));
  const rebuild = () => P.chips.some(c => c.gw === data.gw && (c.chip === "wildcard" || c.chip === "freehit"));
  const row = id => ALL && ALL.byId.get(id);

  async function players() {
    if (ALL) return ALL;
    const r = await fetch("/api/players" + (TEAM ? `?team_id=${encodeURIComponent(TEAM)}` : ""));
    if (!r.ok) throw new Error("Could not load the player list");
    ALL = await r.json(); ALL.byId = new Map(ALL.players.map(p => [p.id, p]));
    return ALL;
  }

  /* the squad before this gameweek's moves, and the draft of those moves: Map(sold id -> bought id, or null while empty) */
  function sync() {
    if (busy) return;                                   // mid-save: the page data is between two states
    const b = BASE || data, squad = [...b.xi, ...b.bench];
    const sig = data.gw + ":" + squad.map(p => p.id).sort((a, c) => a - c).join(",");
    base = { sig, squad, bank: t10(b.summary.bank), ft: b.summary.free_transfers, xp: b.summary.xpoints };
    if (D && D.sig === sig) return;
    D = { sig, m: new Map() }; slot = null; notice = "";
    for (const t of gwMoves()) {
      if (squad.some(p => p.id === t.out)) D.m.set(t.out, t.in);
      else for (const [o, i] of D.m) if (i === t.out) D.m.set(o, t.in);
    }
  }

  function state() {
    const sold = new Map(base.squad.map(p => [p.id, p]));
    let bank = base.bank; const clubs = {}, held = new Set(), empty = [];
    for (const p of base.squad) if (!D.m.has(p.id)) { clubs[p.team] = (clubs[p.team] || 0) + 1; held.add(p.id) }
    for (const [o, i] of D.m) {
      bank += t10(sold.get(o).sell);
      if (i == null) { empty.push(o); continue }
      const r = row(i) || [...data.xi, ...data.bench].find(p => p.id === i);
      if (r) { bank -= t10(r.price); clubs[r.team] = (clubs[r.team] || 0) + 1 }
      held.add(i);
    }
    const n = D.m.size, free = rebuild(), hit = free ? 0 : 4 * Math.max(0, n - base.ft);
    const crowded = Object.keys(clubs).filter(c => clubs[c] > 3);
    const valid = !empty.length && bank >= 0 && !crowded.length;
    return { sold, bank, clubs, held, empty, n, free, hit, crowded, valid };
  }

  /* apply a change to the draft; save it to the plan whenever it is complete and legal */
  function change(fn) {
    const before = new Map(D.m); notice = ""; fn(D.m);
    const s = state(), moves = s.valid ? [...D.m].map(([out, i]) => ({ out, in: i })) : [];
    if (JSON.stringify(moves) === JSON.stringify(gwMoves())) return draw();
    const old = P.transfers, g = data.gw;
    P.transfers = old.filter(t => t.gw !== g).concat(moves.map(m => ({ gw: g, ...m }))); savePlan();
    busy++; draw();
    queue = queue.then(async () => {
      const ok = await load(g);
      if (!ok) { const why = $("err").textContent.replace("Reset plan", "").trim(); P.transfers = old; savePlan(); D.m = before; await load(g); notice = why; $("err").innerHTML = "" }
      busy--; if (!busy) render();
    });
  }

  const sell = id => change(m => { m.set(id, null); slot = id; f.pos = base.squad.find(p => p.id === id).pos; f.n = 40; view = "players" });
  const undo = id => { if (slot === id) slot = null; change(m => m.delete(id)) };
  const drop = id => change(m => { m.set(id, null); slot = id; f.pos = base.squad.find(p => p.id === id).pos });

  function put(out, id) {
    change(m => {
      if (id === out) return m.delete(out);
      if (base.squad.some(p => p.id === id)) {          // buying back someone you had sold: his slot takes whatever this one gets
        const was = m.get(id); m.delete(id); if (was != null) m.set(out, was); return;
      }
      m.set(out, id);
      slot = [...m].find(([, i]) => i == null)?.[0] ?? null;
      if (slot != null) f.pos = base.squad.find(p => p.id === slot).pos;
    });
  }

  function buy(id) {
    const p = row(id); if (!p) return;
    const s = state(), open = s.empty.filter(o => s.sold.get(o).pos === p.pos);
    if (base.squad.some(x => x.id === id) && D.m.has(id)) return undo(id);
    if (s.held.has(id)) { notice = `${p.name} is already in your squad`; return draw() }
    if (open.length) return put(open.includes(slot) ? slot : open[0], id);
    // no empty slot yet: ask who makes way
    const cands = base.squad.filter(x => x.pos === p.pos && !D.m.has(x.id));
    $("pdlg").innerHTML = FPL.modalHTML(`Who makes way for ${esc(p.name)}?`, `<p class="mut" style="margin:0 0 8px">${esc(p.name)} costs £${p.price.toFixed(1)}m · you have £${(s.bank / 10).toFixed(1)}m in the bank.</p><div class="list">${cands.map(x => {
      const left = (s.bank + t10(x.sell) - t10(p.price)) / 10;
      return `<button class="cand" data-swap="${x.id}"><span class="who">${FPL.av(x.id, "s")}<b>${esc(x.name)}</b></span><span class="mut">sells £${x.sell.toFixed(1)}m</span><b class="${left < 0 ? "neg" : ""}">${left < 0 ? "−" : ""}£${Math.abs(left).toFixed(1)}m left</b></button>`
    }).join("")}</div>`);
    $("pdlg").dataset.inId = id; $("pdlg").showModal();
  }

  function info(id) {
    const r = row(id), extra = [...base.squad];
    if (r) extra.push({ ...r, xp: r.xp1, fixtures: [] });
    const mine = base.squad.some(p => p.id === id) && !D.m.has(id);
    FPL.openPlayer(id, { data, extra, team: TEAM, onOut: mine ? sell : null });
  }

  /* ---------- drawing ---------- */
  const fx = list => (list || []).slice(0, 2).map(x => { const [c, t] = FDR[x.fdr] || FDR[3]; return `<i style="background:${c};color:${t}">${esc(x.opp)} ${x.home ? "H" : "A"}</i>` }).join("");

  function card(p, s) {
    if (!D.m.has(p.id))
      return `<div class="txc"><button class="b" data-txinfo="${p.id}">${FPL.av(p.id, "m")}<b>${esc(p.name)}${pfl(p.price_flag)}</b><span class="fx">${fx(p.fixtures)}</span><small>£${p.sell.toFixed(1)}m · ${p.xp.toFixed(1)}</small></button><button class="x" data-txout="${p.id}" aria-label="Sell ${esc(p.name)}">✕</button></div>`;
    const i = D.m.get(p.id);
    if (i == null)
      return `<div class="txc empty ${slot === p.id ? "on" : ""}"><button class="b" data-txslot="${p.id}"><em>+</em><b>Add ${p.pos}</b><small>sold ${esc(p.name)}</small></button><button class="x back" data-txundo="${p.id}" aria-label="Keep ${esc(p.name)}">↺</button></div>`;
    const live = [...data.xi, ...data.bench].find(x => x.id === i), n = live || row(i) || { name: "#" + i, price: 0 };
    return `<div class="txc in"><button class="b" data-txinfo="${i}"><span class="new">IN</span>${FPL.av(i, "m")}<b>${esc(n.name)}</b><span class="fx">${live ? fx(live.fixtures) : ""}</span><small>£${n.price.toFixed(1)}m${live ? " · " + live.xp.toFixed(1) : ""}</small></button><button class="x" data-txdrop="${p.id}" aria-label="Remove ${esc(n.name)}">✕</button><button class="was" data-txundo="${p.id}">↺ ${esc(p.name)}</button></div>`;
  }

  /* ---------- the pitch: XI in formation rows and the bench in the order substitutes come on ----------
     The lineup is the one Pick Team uses (FPL.lineup): the best XI by default, your own arrangement once you change it. */
  const ready = s => s.valid && !busy && data.xi.length === 11 && s.held.size === 15 && [...data.xi, ...data.bench].every(p => s.held.has(p.id));
  const mark = (L, id) => L.c === id ? `<span class="arm c">${data.chip === "3xc" ? "3×" : "C"}</span>` : L.v === id ? '<span class="arm">V</span>' : "";

  function pitch(s) {
    const rows = (ids, draw, pos) => POS.map(k => `<div class="txrow">${ids.filter(i => pos(i) === k).map(draw).join("")}</div>`).join("");
    if (!ready(s))      // a transfer is half made: show the 15 by position until it is complete
      return `<div class="pitchbox txpitch">${rows(base.squad.map(p => p.id), id => card(base.squad.find(p => p.id === id), s), i => base.squad.find(p => p.id === i).pos)}</div>`;
    const L = FPL.lineup.restore(data), m = FPL.lineup.byId(data);
    const slotOf = new Map(base.squad.map(p => [D.m.has(p.id) ? D.m.get(p.id) : p.id, p]));      // a signing sits in the seller's card
    const one = id => {
      if (!arrange) return `<div class="txc-w">${card(slotOf.get(id), s)}${mark(L, id)}</div>`;
      const p = m.get(id), cls = sel == null ? "" : sel === id ? "on" : FPL.lineup.swapped(data, L, sel, id) ? "can" : "dim";
      return `<div class="txc ${cls}"><button class="b" data-txpick="${id}">${FPL.av(id, "m")}<b>${esc(p.name)}</b><span class="fx">${fx(p.fixtures)}</span><small>${p.xp.toFixed(1)} pts</small></button>${mark(L, id)}</div>`;
    };
    const bench = L.bench.map((id, n) => `<div><span class="lbl">${n ? `Sub ${n} · ${m.get(id).pos}` : "Reserve GK"}</span>${one(id)}${arrange && n ? `<span class="lbl"><button class="btn sm" data-txmove="${n}:-1" ${n === 1 ? "disabled" : ""} aria-label="Earlier substitute">◀</button> <button class="btn sm" data-txmove="${n}:1" ${n === 3 ? "disabled" : ""} aria-label="Later substitute">▶</button></span>` : ""}</div>`).join("");
    return `<div class="pitchbox txpitch lu">${rows(L.xi, one, i => m.get(i).pos)}<div class="lubench"><div class="txrow">${bench}</div></div></div>${lineupBar(L, m)}`;
  }

  function lineupBar(L, m) {
    const form = POS.slice(1).map(k => L.xi.filter(i => m.get(i).pos === k).length).join("-");
    const custom = !FPL.lineup.same(L, FPL.lineup.recommended(data));
    const note = `${form} · ${FPL.lineup.points(data, L).toFixed(1)} pts · ${custom ? "your lineup, saved to your plan" : "best XI by projected points"}`;
    if (!arrange) return `<div class="actbar"><div class="txmsg"><span class="mut">${note}</span></div><button class="btn" data-txarrange>Arrange lineup</button></div>`;
    const p = sel == null ? null : m.get(sel), starts = p && L.xi.includes(sel);
    return `<div class="actbar"><div class="txmsg"><span>${p ? `<b>${esc(p.name)}</b>: tap a highlighted player to swap` : "Tap a player, then who to swap with"}</span><small class="mut">${note}</small></div>
      ${starts ? `<button class="btn" data-txcap="c" ${L.c === sel ? "disabled" : ""}>Captain</button><button class="btn" data-txcap="v" ${L.v === sel ? "disabled" : ""}>Vice</button>` : ""}${custom ? '<button class="btn" data-txauto>Use best XI</button>' : ""}<button class="btn pri" data-txarrange>Done</button></div>`;
  }

  function relineup(fn) { const L = FPL.lineup.restore(data), l = fn(L); if (l) { FPL.lineup.store(data, l); sel = null } return !!l }
  function tapPlayer(id) {
    if (sel == null || !relineup(L => FPL.lineup.swapped(data, L, sel, id))) sel = sel === id ? null : id;
    draw();
  }
  function armband(key) {
    relineup(L => { const other = key === "c" ? "v" : "c", l = { ...L }; if (l[other] === sel) l[other] = l[key]; l[key] = sel; return l });
    draw();
  }
  function moveSub(spec) {                               // one place earlier or later in the substitute order
    const [n, by] = spec.split(":").map(Number);
    relineup(L => n + by >= 1 && n + by <= 3 ? FPL.lineup.swapped(data, L, L.bench[n], L.bench[n + by]) : null);
    draw();
  }

  /* what "best team" means, next to the result */
  function objective(o) {
    if (!o) return "";
    const mode = o.risk === "balanced" ? "Balanced mode" : `<b>${esc(MODES[o.risk][0])} mode is on, so players are re-weighted and this is not the highest-points team.</b> Switch to Balanced under Suggestions for that`;
    return `<br><small class="mut">Picked for GW${o.gw} alone: most projected points from the starting XI with captain, plus the bench counted at ${Math.round(o.bench_weight * 100)}% (reserve keeper ${Math.round(o.bench_gk_weight * 100)}%), so a cheaper starter can be worth a stronger bench. Budget £${o.budget.toFixed(1)}m (your sale values plus bank). ${mode}.</small>`;
  }

  function head(s) {
    const pl = data.plan, here = data.chip;
    const chips = ["wildcard", "freehit"].map(c => { const on = here === c, ok = on || (pl && pl.chips_avail.includes(c)); return `<button class="btn sm ${on ? "pri" : ""}" data-chip="${c}" ${ok ? "" : "disabled"} title="${ok ? CHIPINFO[c] : "Not available"}" style="${ok ? "" : "opacity:.35"}">${CHIPS[c]}</button>` }).join("");
    const li = (k, v, c) => `<div class="li ${c || ""}"><small>${k}</small><b>${v}</b></div>`;
    const saved = s.valid && !busy, xp = saved && data.summary.xpoints != null ? data.summary.xpoints : null;
    const delta = xp != null && s.n ? Math.round((xp - base.xp) * 10) / 10 : null;
    const finds = ["freehit", "wildcard"].filter(c => here === c || (pl && pl.chips_avail.includes(c))).map(c => `<button class="btn sm pri" data-txbest="${c}" ${finding || busy ? "disabled" : ""}>Show best ${CHIPS[c]} team</button>`).join("");
    const mine = best && best.gw === data.gw && best.chip === here;
    const found = finding === data.gw ? `<div class="take"><span class="spin"></span> Building the best team for GW${data.gw}…</div>`
      : mine ? `<div class="take" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><span><b>The app's pick: ${esc(best.label)}.</b> ${best.n} change${best.n === 1 ? "" : "s"}, marked IN. It is in your plan here; nothing changes on FPL.${best.fh ? ` ${fhLine(best.fh)}.` : ""}${best.when && best.when.best_gw && best.when.best_gw !== data.gw && best.when.best_value - best.gain > 0.5 ? ` <b class="mut">GW${best.when.best_gw} looks a better week for this chip (+${best.when.best_value.toFixed(1)} pts).</b>` : ""}${objective(best.objective)}</span><span style="margin-left:auto;display:flex;gap:8px"><a class="btn sm" href="/pick#gw=${data.gw}">See starting XI</a><button class="btn sm" data-txunbest>Undo</button></span></div>` : "";
    return `<div class="ledger txl">${li("Free transfers", s.free ? "Unlimited" : `${Math.max(base.ft - s.n, 0)}${s.n && base.ft ? ` <span class="mut">of ${base.ft}</span>` : ""}`)}${li("Cost", s.hit ? `−${s.hit} pts` : "0 pts", s.hit ? "r" : "")}${li("In the bank", `${s.bank < 0 ? "−" : ""}£${Math.abs(s.bank / 10).toFixed(1)}m`, s.bank < 0 ? "r" : "g")}${li(`GW${data.gw} projected`, xp == null ? "–" : `${xp}${delta ? ` <span class="${delta > 0 ? "pos" : "neg"}" style="font-size:12px">${sgn(delta)}</span>` : ""}`)}</div>
    <div class="txchips"><span class="mut">Chips</span>${chips}${finds}<a class="mut" href="/pick#gw=${data.gw}" style="color:var(--acc);margin-left:auto">Pick your lineup →</a></div>${found}${here && !mine ? `<div class="take"><b>${esc(CHIPS[here] || here)} on:</b> ${esc(CHIPINFO[here] || "")}</div>` : ""}`;
  }

  function foot(s) {
    const next = data.gw === data.current_gw + 1;
    const msg = notice ? `<span class="neg">${esc(notice)}</span>`
      : !s.n ? `<span class="mut">Tap ✕ to sell a player, or + to buy one.${next ? " Already done it on FPL? Make the same move here." : ""}</span>`
      : s.empty.length ? `<span>Pick ${s.empty.length} more player${s.empty.length > 1 ? "s" : ""}</span>`
      : s.bank < 0 ? `<span class="neg">£${(-s.bank / 10).toFixed(1)}m over budget</span>`
      : s.crowded.length ? `<span class="neg">More than 3 players from ${esc(s.crowded.join(", "))}</span>`
      : busy ? `<span><span class="spin"></span> Saving…</span>`
      : `<span class="pos">✓ ${s.n} transfer${s.n > 1 ? "s" : ""} planned${s.hit ? ` · −${s.hit} pts` : ""}</span>`;
    const can = next && s.n && s.valid && !s.free && !busy;
    const names = [...D.m].map(([o, i]) => `${esc(s.sold.get(o).name)} → ${i == null ? "?" : esc((row(i) || [...data.xi, ...data.bench].find(p => p.id === i) || {}).name || "#" + i)}`);
    return `<div class="txmsg">${msg}${names.length ? `<small class="mut">${names.join(" · ")}</small>` : ""}</div>
    ${s.n || rebuild() ? '<button class="btn" data-txreset>Reset</button>' : ""}${can ? `<button class="btn pri" data-txmade>I've made ${s.n > 1 ? "these" : "this"} on FPL</button>` : ""}`;
  }

  function listHTML(s) {
    if (!ALL) return '<p class="mut"><span class="spin"></span> Loading players…</p>';
    const q = f.q.trim().toLowerCase(), limit = s.empty.length && f.afford;
    const rows = ALL.players.filter(p => !s.held.has(p.id) && p.status !== "u" && (!f.pos || p.pos === f.pos) && (!f.club || p.team === f.club) &&
      (!q || (p.name + " " + p.team).toLowerCase().includes(q)) && (!limit || t10(p.price) <= s.bank)).sort((a, b) => b[f.sort] - a[f.sort]);
    const metric = p => f.sort === "price" ? "" : f.sort === "selected" ? p.selected + "%" : f.sort === "form" ? p.form.toFixed(1) : p[f.sort].toFixed(1);
    return rows.slice(0, f.n).map(p => {
      const full = (s.clubs[p.team] || 0) >= 3;
      const tags = p.fixtures.slice(0, 3).map(([o, h, d]) => { const [c, t] = FDR[d] || FDR[3]; return `<i style="background:${c};color:${t}">${esc(o)} ${h ? "H" : "A"}</i>` }).join("");
      return `<div class="txr ${full ? "dim" : ""}"><button class="who" data-txinfo="${p.id}">${FPL.av(p.id, "s")}<span><b>${esc(p.name)}</b>${p.flag ? pfl({ dir: p.flag, eta: 1 }) : ""} <span class="mut">${esc(p.team)} ${p.pos}</span><span class="fx">${tags}</span>${p.news ? `<span class="news">${esc(p.news)}</span>` : full ? `<span class="news">You already have 3 from ${esc(p.team)}</span>` : ""}</span></button>
      <span class="pr1">£${p.price.toFixed(1)}</span><span class="m">${metric(p)}</span><button class="add" data-txbuy="${p.id}" ${full ? "disabled" : ""} aria-label="Buy ${esc(p.name)}">+</button></div>`;
    }).join("") + (rows.length > f.n ? '<button class="btn" data-txmore style="width:100%;margin-top:8px">Show more</button>' : "") || `<p class="mut">No players match.${limit ? " Try unticking “Within budget”." : ""}</p>`;
  }

  function market(s) {
    const sorts = { xp5: "Projected · next 5", xp1: `Projected · GW${ALL ? ALL.next_gw : ""}`, form: "Form", price: "Price", selected: "Selected by" };
    return `<div class="card txm"><div class="seg" id="txpos">${["", ...POS].map(p => `<button data-txpos="${p}" class="${f.pos === p ? "on" : ""}">${p || "All"}</button>`).join("")}</div>
    <input id="txq" type="search" placeholder="Search name or club" value="${esc(f.q)}" autocomplete="off">
    <div class="ctl" style="margin:0"><select id="txsort" aria-label="Sort by">${Object.entries(sorts).map(([k, v]) => `<option value="${k}" ${f.sort === k ? "selected" : ""}>${v}</option>`).join("")}</select>
    <select id="txclub" aria-label="Club"><option value="">All clubs</option>${(ALL ? ALL.teams : []).map(t => `<option ${f.club === t ? "selected" : ""}>${t}</option>`).join("")}</select>
    ${s.empty.length ? `<label><input type="checkbox" id="txaff" ${f.afford ? "checked" : ""}> Within budget</label>` : ""}</div>
    <div id="txlist">${listHTML(s)}</div></div>`;
  }

  const others = () => {
    const rest = P.transfers.map((t, i) => ({ ...t, i })).filter(t => t.gw !== data.gw);
    if (!rest.length) return "";
    const name = id => (row(id) || {}).name || "#" + id;
    return `<div class="card" style="margin-top:10px"><b>Planned in other gameweeks</b>${rest.map(t => `<div class="ctl" style="margin:6px 0 0"><span>GW${t.gw}: ${esc(name(t.out))} → <b>${esc(name(t.in))}</b></span><span class="sp"></span><button class="btn sm" data-rm="${t.i}" aria-label="Remove">✕</button></div>`).join("")}</div>`;
  };

  function draw() {
    const root = el(); if (!root || !base || !D) return;
    const s = state(), a = document.activeElement, caret = a && a.id === "txq" ? a.selectionStart : null, top = $("txlist")?.parentElement.scrollTop || 0;
    root.innerHTML = `${head(s)}<div class="tx"><div>${pitch(s)}
      <div class="actbar">${foot(s)}</div>${others()}</div>
      <div id="txside"><div class="ptabs">${[["players", "Players"], ["sug", "Suggestions"], ["ins", "Insights"]].filter(([k]) => k === "players" || upcoming()).map(([k, v]) => `<button data-txview="${k}" class="${side() === k ? "on" : ""}">${v}</button>`).join("")}</div>${upcoming() ? "" : `<p class="mut" style="margin:0 0 8px;font-size:12px">Suggestions and Insights are shown for the upcoming gameweek only. <a href="#gw=${data.current_gw + 1}" style="color:var(--acc)">Go to GW${data.current_gw + 1}</a></p>`}<div id="panel">${side() === "players" ? market(s) : ""}</div></div></div>`;
    if (side() === "sug") suggestions();
    if (side() === "ins") insights();
    if (side() === "players" && $("txlist")) $("txlist").parentElement.scrollTop = top;
    if (caret != null && $("txq")) { $("txq").focus(); $("txq").setSelectionRange(caret, caret) }
  }

  const sugKey = () => data.gw + "|" + JSON.stringify([P.transfers.filter(t => t.gw !== data.gw), P.chips]) + "|" + RISK;
  async function suggestions() {
    const box = $("panel"), key = sugKey(), g = data.gw; if (!box) return;
    if (!SUG[key]) {
      box.innerHTML = `<div class="card" aria-busy="true"><span class="spin"></span> Working out the best options for GW${g}…</div>`;
      SUG[key] = post("/api/strategies", { gw: g, transfers: P.transfers.filter(t => t.gw !== g), chips: P.chips, horizon: 5, risk: RISK }).catch(e => { delete SUG[key]; return { error: e.message } });
    }
    const d = await SUG[key];
    if (side() !== "sug" || key !== sugKey() || !$("panel")) return;
    if (d.error) { $("panel").innerHTML = `<div class="card err">${esc(d.error)}</div>`; return }
    el()._d = d;
    $("panel").innerHTML = `<div class="stack"><div id="score"></div><div class="ctl" style="margin:0"><div class="seg" id="risk">${Object.keys(MODES).map(m => `<button data-risk="${m}" class="${m === RISK ? "on" : ""}" title="${esc(MODES[m][1])}">${MODES[m][0]}</button>`).join("")}</div><span class="sp"></span>${FPL.recalcBtn()}</div>
      <p class="mut" style="margin:0;font-size:13px">${esc(MODES[RISK][1])}. Ranked by expected overall rank over GW${d.horizon[0]}–${d.horizon[1]}. Points are compared with making no transfer now; every option goes on to use its later free transfers, so a hit only counts what free moves could not give you.${(d.planned_later || []).length ? ` Your planned moves are assumed: ${d.planned_later.map(m => `GW${m.gw} ${esc(m.out_name)} → ${esc(m.in_name)}`).join(", ")}.` : ""}${d.freehit_week ? ` GW${d.freehit_week.gw} is left out, for the Free Hit ${d.freehit_week.saved ? "in your plan" : "the Planner suggests"}.` : ""}${d.bench_week ? ` Your bench counts in GW${d.bench_week.gw}, for the Bench Boost ${d.bench_week.saved ? "in your plan" : "the Planner suggests"}.` : ""}</p>${d.chip_mode ? chipBanner(d) : ""}${d.strategies.slice(0, 5).map(optCard).join("")}</div>`;
    loadScore(); simulate(key);
  }
  let MC = {};
  async function simulate(key) {
    if (P.transfers.some(t => t.gw !== data.gw) || P.chips.length) return;       // odds are computed from your current squad
    const mk = data.gw + "|" + RISK;
    if (!MC[mk]) MC[mk] = fetch(`/api/montecarlo?gw=${data.gw}&horizon=5&risk=${RISK}&top=6` + (TEAM ? `&team_id=${encodeURIComponent(TEAM)}` : "")).then(r => r.ok ? r.json() : null).catch(() => null);
    const m = await MC[mk]; if (!m || key !== sugKey()) return;
    for (const o of m.options) { const e = $("mc-" + o.id); if (e && o.id !== "roll") e.textContent = `${Math.round(o.p_beat_roll * 100)}% beats rolling · typical range ${kfmt(o.gain_p10)} to ${kfmt(o.gain_p90)}` }
  }

  async function insights() {
    loadTier();
    if (!RK || RK.gw !== data.gw) { RK = { gw: data.gw, loading: 1 }; fetch(`/api/rank?gw=${data.gw}` + (TEAM ? `&team_id=${encodeURIComponent(TEAM)}` : "")).then(r => r.ok ? r.json() : null).then(j => { RK = { gw: data.gw, d: j }; refresh() }).catch(() => { RK = { gw: data.gw, d: null } }) }
    if (!TK || TK.start !== data.gw) { try { const r = await fetch(`/api/ticker?start=${data.gw}&n=5` + (TEAM ? `&team_id=${encodeURIComponent(TEAM)}` : "")); TK = r.ok ? await r.json() : null } catch (e) { TK = null } }
    refresh();
  }
  function refresh() {
    if (side() === "ins" && $("panel")) $("panel").innerHTML = `<div class="stack">${rankCard()}${tierCard()}<div class="card"><div class="ctl" style="margin:0 0 8px"><b>Upcoming fixtures · your clubs</b></div>${TK ? FPL.ticker(TK, { mine: true }) : '<p class="mut">Fixtures unavailable.</p>'}</div></div>`;
  }

  function render() {
    if (!el()) return;
    if (!data || data.mode !== "projected") { el().innerHTML = ""; return }
    sync(); draw();
    if (!ALL) players().then(() => { draw(); pick() }).catch(e => { notice = e.message; draw() });
    else pick();
  }
  function pick() {                                       // "Add to plan" on a player's profile page lands here
    let pk; try { pk = JSON.parse(localStorage.getItem("fpl-pick") || "null") } catch (e) { }
    if (!pk || !ALL || busy) return;
    localStorage.removeItem("fpl-pick"); view = "players"; buy(pk.id);
  }
  const reset = () => { D = null; slot = null; notice = ""; arrange = false; sel = null };

  /* the app's best squad for a Wildcard or Free Hit in this gameweek, put into the plan (Undo brings back what was there) */
  const week = g => ({ transfers: P.transfers.filter(t => t.gw === g), chips: P.chips.filter(c => c.gw === g) });
  function setWeek(g, w) {
    P.transfers = P.transfers.filter(t => t.gw !== g).concat(w.transfers); P.chips = P.chips.filter(c => c.gw !== g).concat(w.chips); savePlan();
  }
  async function showBest(chip) {
    const g = data.gw; if (finding || busy) return;
    finding = g; notice = ""; draw();
    try {
      const d = await post("/api/strategies", { gw: g, transfers: P.transfers.filter(t => t.gw !== g), chips: P.chips.filter(c => c.gw < g).concat({ gw: g, chip }), horizon: 5, risk: RISK });
      const top = d.strategies[0], prev = best && best.gw === g ? best.prev : week(g);
      finding = null;
      if (data.gw !== g) return;                         // moved to another gameweek while it was working
      // an earlier lineup for this week would otherwise be carried over onto the new squad instead of its best XI
      const lineup = best && best.gw === g ? best.lineup : FPL.lineup.saved(g);
      const was = FPL.lineup.saved(g, null);
      setWeek(g, top.apply); reset();
      if (!await load(g)) { const why = $("err").textContent.replace("Reset plan", "").trim(); setWeek(g, prev); FPL.lineup.saved(g, was); reset(); await load(g); notice = why }
      else best = { gw: g, chip, label: top.label, n: top.moves.length, prev, lineup, when: top.chip_window, fh: top.fh, gain: top.gain, objective: d.objective };
    } catch (e) { finding = null; notice = e.message }
    draw();
  }
  function undoBest() { const b = best; best = null; setWeek(b.gw, b.prev); FPL.lineup.saved(b.gw, b.lineup); reset(); return load(b.gw) }

  /* chip buttons: switching a Wildcard or Free Hit off also drops its transfers, which would otherwise cost points */
  function toggleChip(c) {
    const g = data.gw, on = P.chips.some(x => x.gw === g && x.chip === c), was = rebuild();
    if (best && best.gw === g && on && best.chip === c) return undoBest();
    const n = gwMoves().length;
    if (on && n && !confirm(`Turning off ${CHIPS[c]} also removes its ${n} transfer${n > 1 ? "s" : ""}. Continue?`)) return;
    best = null;
    setWeek(g, { transfers: on && was ? [] : week(g).transfers, chips: on ? [] : [{ gw: g, chip: c }] });
    reset(); return load(g);
  }

  document.addEventListener("click", e => {
    const hit = a => e.target.closest(`[data-${a}]`), id = (b, k) => Number(b.dataset[k]);
    let b;
    if ((b = hit("txout"))) return sell(id(b, "txout"));
    if ((b = hit("txundo"))) return undo(id(b, "txundo"));
    if ((b = hit("txdrop"))) return drop(id(b, "txdrop"));
    if ((b = hit("txslot"))) { slot = id(b, "txslot"); f.pos = base.squad.find(p => p.id === slot).pos; f.n = 40; view = "players"; draw(); if (innerWidth <= 900) $("txside").scrollIntoView({ behavior: "smooth" }); return }
    if ((b = hit("txbuy"))) return buy(id(b, "txbuy"));
    if ((b = hit("swap"))) { $("pdlg").close(); return put(id(b, "swap"), Number($("pdlg").dataset.inId)) }
    if ((b = hit("txinfo"))) return info(id(b, "txinfo"));
    if ((b = hit("txpos"))) { f.pos = b.dataset.txpos; f.n = 40; return draw() }
    if ((b = hit("txview"))) { view = b.dataset.txview; return draw() }
    if (hit("txmore")) { f.n += 40; return draw() }
    if (hit("txmade")) return markMade({ gw: data.gw, transfers: gwMoves() });
    if ((b = hit("txbest"))) return showBest(b.dataset.txbest);
    if (hit("txunbest")) return undoBest();
    if (hit("txarrange")) { arrange = !arrange; sel = null; return draw() }
    if ((b = hit("txpick"))) return tapPlayer(id(b, "txpick"));
    if ((b = hit("txcap"))) return armband(b.dataset.txcap);
    if ((b = hit("txmove")) && !b.disabled) return moveSub(b.dataset.txmove);
    if (hit("txauto")) { relineup(() => FPL.lineup.recommended(data)); return draw() }
    if (hit("txreset")) { best = null; const g = data.gw; P.transfers = P.transfers.filter(t => t.gw !== g); P.chips = P.chips.filter(c => c.gw !== g || (c.chip !== "wildcard" && c.chip !== "freehit")); savePlan(); reset(); return load(g) }
    if ((b = hit("use"))) {
      const st = el()._d.strategies.find(x => x.id === b.dataset.use), g = data.gw;
      P.transfers = P.transfers.filter(x => x.gw !== g).concat(st.apply.transfers); P.chips = P.chips.filter(x => x.gw !== g).concat(st.apply.chips);
      savePlan(); reset(); view = "players"; return load(g);
    }
  });
  const filter = e => {
    const t = e.target;
    if (t.id === "txq") f.q = t.value; else if (t.id === "txsort") f.sort = t.value; else if (t.id === "txclub") f.club = t.value; else if (t.id === "txaff") f.afford = t.checked; else return;
    f.n = 40; $("txlist").innerHTML = listHTML(state());
  };
  document.addEventListener("input", filter);
  document.addEventListener("change", filter);

  return { render, reset, sell, refresh, toggleChip };
})();
