/* "Enter my FPL team": type or paste the names once, check them, and the app uses the side you really set on FPL.
   FPL.enterTeam({gw, xi, bench, chip, chips, team, done}) opens it, filled with the team the app has now. */
FPL.enterTeam = o => {
  const esc = FPL.esc,
    q = o.team ? `?team_id=${encodeURIComponent(o.team)}` : "",
    CH = { "": "No chip", wildcard: "Wildcard", freehit: "Free Hit", bboost: "Bench Boost", "3xc": "Triple Captain" };
  let d = document.getElementById("mydlg");
  if (!d) { d = document.createElement("dialog"); d.id = "mydlg"; d.className = "modal wide"; document.body.appendChild(d) }
  const line = p => `${p.name} (${p.team})${p.captain ? " (C)" : p.vice ? " (V)" : ""}`;
  let text = [...o.xi.map(line), "Bench:", ...o.bench.map(line)].join("\n"), rows = null, c = null, v = null, chip = o.chip || "", err = "", later = false, busy = false;
  const post = async (url, body) => {
    const r = await fetch(url + q, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }), j = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(j.detail || "Could not reach the app"), { status: r.status }); return j };
  const chosen = r => r.options.find(x => x.id === r.id);
  const problem = () => {
    if (rows.some(r => !r.id)) return "Correct the names that were not found.";
    if (rows.length !== 15) return `${rows.length} names so far; a squad is 15.`;
    if (new Set(rows.map(r => r.id)).size !== 15) return "The same player is there twice.";
    return !c || !v || c === v ? "Choose a captain and a vice-captain." : "" };
  function draw() {
    let body, foot;
    if (!rows) {
      body = `<p class="mut" style="margin:0 0 8px">One player per line: your eleven starters first, then the bench in order. Change the names that differ from FPL, or paste a new list.</p>
        <label class="mut" for="my-text" style="font-size:12px">Your 15 players</label><textarea id="my-text" rows="17" spellcheck="false" autocapitalize="words">${esc(text)}</textarea>`;
      foot = `<button class="btn pri" data-my="read" ${busy ? "disabled" : ""}>${busy ? "Checking…" : "Check names"}</button>`;
    } else {
      const xi = rows.slice(0, 11).filter(r => r.id),
        pick = (k, val) => `<label>${k === "c" ? "Captain" : "Vice-captain"}<select data-my-sel="${k}"><option value="">Choose</option>${xi.map(r => `<option value="${r.id}" ${r.id === val ? "selected" : ""}>${esc(chosen(r).name)}</option>`).join("")}</select></label>`;
      const item = (r, i) => { const p = r.id && chosen(r);
        return `<div class="my-r ${!r.id ? "bad" : r.sure ? "" : "ask"}">${p ? FPL.av(p.id, "s") : ""}<span>${p ? `<b>${esc(p.name)}</b><small class="mut">${esc(p.team)} · ${p.pos} · £${p.price.toFixed(1)}m${r.sure ? "" : ` · you typed “${esc(r.raw)}”`}</small>` : `<b>${esc(r.raw)}</b><small>Not found. Go back and correct the name.</small>`}</span>${r.options.length > 1 && !r.sure ? `<select data-my-row="${i}" aria-label="Which ${esc(r.raw)}?">${r.options.map(x => `<option value="${x.id}" ${x.id === r.id ? "selected" : ""}>${esc(x.name)} (${esc(x.team)} ${x.pos})</option>`).join("")}</select>` : ""}</div>` };
      const ask = rows.filter(r => r.id && !r.sure).length, bad = problem();
      body = `${ask ? `<p class="warnbox">Check the ${ask} highlighted player${ask > 1 ? "s" : ""}: the name fits more than one, or is spelled differently.</p>` : ""}
        <h4 class="pm-s">Starting eleven</h4>${rows.slice(0, 11).map(item).join("")}<h4 class="pm-s">Bench</h4>${rows.slice(11).map((r, i) => item(r, i + 11)).join("")}
        <div class="my-f">${pick("c", c)}${pick("v", v)}<label>Chip<select data-my-sel="chip">${Object.keys(CH).filter(k => !k || k === o.chip || o.chips.includes(k)).map(k => `<option value="${k}" ${k === chip ? "selected" : ""}>${CH[k]}</option>`).join("")}</select></label></div>
        ${err || bad ? `<p class="neg" role="alert" style="margin:10px 0 0">${esc(err || bad)}</p>` : ""}`;
      foot = `<button class="btn" data-my="back">← Edit names</button><button class="btn pri" data-my="save" ${bad || busy ? "disabled" : ""}>${busy ? "Saving…" : later ? "Save and drop the later plans" : "Save as my FPL team"}</button>`;
    }
    d.innerHTML = `${FPL.modalHTML(`My FPL team · GW${o.gw}`, body + (!rows && err ? `<p class="neg" role="alert">${esc(err)}</p>` : ""))}<div class="pm-f">${foot}</div>`;
  }
  d.onclick = async e => {
    const b = e.target.closest("[data-my]"); if (!b) return;
    err = "";
    if (b.dataset.my === "back") { rows = null; later = false; return draw() }
    busy = true;
    try {
      if (b.dataset.my === "read") {
        text = d.querySelector("#my-text").value; draw();
        const r = await post("/api/myteam/read", { text }); rows = r.rows; c = r.c; v = r.v;
        if (!rows.length) { rows = null; err = "No names found." }
      } else {
        draw();
        await post("/api/myteam", { ids: rows.map(r => r.id), c, v, chip: chip || null, drop_later: later });
        if (!o.team || !new URLSearchParams(location.search).has("team_id")) await FPL.state.adoptServer();
        d.close(); return o.done();
      }
    } catch (x) { err = x.message; later = x.status === 409 } finally { busy = false }
    draw();
  };
  d.onchange = e => {
    const r = e.target.dataset.myRow, s = e.target.dataset.mySel; err = "";
    if (r != null) {
      const old = rows[r].id;
      rows[r].id = Number(e.target.value);
      rows[r].sure = true;
      if (c === old) c = rows[r].id;
      if (v === old) v = rows[r].id
    }
    else if (s === "chip") chip = e.target.value; else if (s === "c") c = Number(e.target.value) || null; else if (s === "v") v = Number(e.target.value) || null; else return;
    draw();
  };
  draw(); d.showModal();
};
