"""Run on a machine that can reach the FPL API. Saves real responses to tests/fixtures/real/
so the offline tests can be pointed at genuine data and endpoint shapes can be verified.

    FPL_TEAM_ID=123456 python scripts/capture_fixtures.py
"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fpl.client import FPLClient
from fpl.squad import gw_context

out = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "real"
out.mkdir(parents=True, exist_ok=True)
tid = os.environ["FPL_TEAM_ID"]
c = FPLClient()
boot = c.bootstrap(force=True)
cur, nxt = gw_context(boot["events"])
save = lambda name, data: (out / f"{name}.json").write_text(json.dumps(data))
save("bootstrap-static", boot)
save("fixtures", c.fixtures(force=True))
pid = max(boot["elements"], key=lambda e: e["total_points"])["id"]
save("element-summary", c.element_summary(pid, force=True))
save("entry", c.entry(tid, force=True)); save("history", c.history(tid, force=True))
save("picks", c.picks(tid, cur, force=True)); save("transfers", c.transfers(tid, force=True))
print("current GW", cur, "next", nxt, "- saved to", out)
