"""What you would see: every page opened in a real browser, at phone and desktop width, on made-up data.
Catches what the other tests cannot: a page stuck on "Loading", "undefined" on screen, an empty box, content running off the edge.
Skipped where Chrome is not installed."""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.responses import HTMLResponse

from fpl import config
from fpl.app import create_app
from tests import fakedata as fd
from tests.test_all import _priced, world  # noqa: F401  (fixture)

CHROME = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome"), shutil.which("chromium"))
               if p and Path(p).exists()), None)
# page -> what must be on it once it has loaded
PAGES = {
    "/": [".nextup", ".flow .fs:nth-child(5)", ".pitchbox .pc:nth-child(1)"],
    "/team": [".score1 b", ".facts", ".pitchbox .pc"],
    "/pick": [".ledger .li:nth-child(3)", ".txpitch .txc", ".lubench .txc", ".dec h3"],
    "/transfers": [".ledger .li:nth-child(4)", ".txpitch .txc", ".txr .add", ".dec h3"],
    "/transfers#tab=history": ["#hllist .card"],
    "/players": ["#t tr.row a.nm", "#pp .on"],
    "/players?1#mine": [".ks .vd", ".pth"],
    "/players?2#prices": ["#v-prices .card"],
    "/players?3#injuries": ["#v-injuries .card"],
    "/strategy": [".dec h3", "#chips", ".tk td .c", ".key"],
    "/strategy?1#strength": [".tk tr.mine"],
}
WIDTHS = (375, 1200)
# opens each page in a frame of the wanted width, waits for it to settle, and writes down what it sees
LOOK = """<!doctype html><body><pre id="out"></pre><script>
const PAGES=%s,WIDTHS=%s,out=[],sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{for(const w of WIDTHS)for(const [url,want] of Object.entries(PAGES)){
  const f=document.createElement("iframe");f.style.cssText=`width:${w}px;height:900px;border:0`;f.src=url;document.body.append(f);
  let missing=want,busy=1,d;
  for(let i=0;i<120&&(missing.length||busy);i++){await sleep(250);d=f.contentDocument;if(!d||!d.body)continue;missing=want.filter(s=>!d.querySelector(s));busy=[...d.querySelectorAll(".spin")].filter(e=>e.offsetParent).length}
  await sleep(300);d=f.contentDocument;const main=d.querySelector("main"),text=main?main.innerText:"";
  const cut=[...d.querySelectorAll("main .card,main .ledger,main .seg,main table,.sline>*")].filter(e=>e.offsetParent&&!e.closest(".tk,.logt")&&e.getBoundingClientRect().right>w+1).map(e=>e.className||e.tagName);
  out.push({url,w,missing,busy,cut,over:d.documentElement.scrollWidth-w,err:[...d.querySelectorAll(".err")].map(e=>e.textContent),odd:(text.match(/.{0,30}(undefined|NaN|\\[object|null).{0,20}/)||[])[0]||null,
    tabs:[...d.querySelectorAll(".tabs button")].every(b=>b.getAttribute("role")==="tab"),h1:d.querySelectorAll("h1").length});f.remove()}
document.getElementById("out").textContent="RESULT"+JSON.stringify(out)+"END"})();
</script>"""


@pytest.fixture
def seen(world, monkeypatch, tmp_path):
    import uvicorn
    from fpl import ingest
    monkeypatch.setattr(config, "TEAM_ID", "1")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    _priced(world["boot"])
    for r in world["entry"]["history"]["current"] if "history" in world["entry"] else []:
        r.setdefault("total_points", 700); r.setdefault("overall_rank", 5000)
    ingest.run(world["client"], world["conn"])
    app = create_app(world["conn"], world["client"])
    app.add_api_route("/look", lambda: HTMLResponse(LOOK % (json.dumps(PAGES), json.dumps(WIDTHS))))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    dom = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp_path / 'chrome'}", "--window-size=1300,1000",
                          "--virtual-time-budget=400000", "--dump-dom", f"http://127.0.0.1:{port}/look"], capture_output=True, text=True, timeout=300).stdout
    server.should_exit = True
    found = re.search(r"RESULT(.*)END</pre>", dom, re.S)
    assert found, dom[-500:]
    import html
    return json.loads(html.unescape(found.group(1)))


@pytest.mark.skipif(not CHROME, reason="Chrome is not installed")
def test_every_page_loads_and_fits(seen):
    assert len(seen) == len(PAGES) * len(WIDTHS)
    bad = [s for s in seen if s["missing"] or s["busy"] or s["err"] or s["odd"] or s["cut"] or s["over"] > 0 or not s["tabs"] or s["h1"] != 1]
    assert not bad, "\n".join(map(str, bad))
