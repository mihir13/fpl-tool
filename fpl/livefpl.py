"""Top-manager figures from LiveFPL (https://www.livefpl.net), which tracks far more of the top 10k than our own sample.

There is no published API: this reads three ordinary pages and keeps one snapshot per gameweek in DATA_DIR/livefpl/.
Deliberately light on their site: nothing is fetched while today's snapshot of the current gameweek exists, and a failed
read is not retried for an hour. A page that no longer looks as expected is rejected whole, and tiers.py then falls back
to our own sample (scripts/sample_rivals.py).
  chips page    the gameweek the figures belong to, and top-10k chip use
  planner page  ownership by player id for the top 1k and top 10k
  EO page       top-10k effective ownership and captaincy by player id
Squads only change at a deadline; nobody can see them earlier.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone

import requests

from . import config

log = logging.getLogger(__name__)
SITE = "https://plan.livefpl.net/"
REFRESH_AFTER = 24 * 3600        # re-read the same gameweek once a day
RETRY_AFTER = 3600
TIERS = {1_000: "Top1K", 10_000: "Top10K"}
CHIP_NAMES = {"wildcard": "wildcard", "triple captain": "3xc", "bench boost": "bboost", "free hit": "freehit"}
_CACHE: dict = {}


class BadPage(ValueError):
    """The page did not contain what we expect, or the figures cannot be right."""


def _text(cell: str) -> str:
    return re.sub(r"<[^>]*>", "", cell).strip()


def _rows(html: str) -> list[list[str]]:
    return [[_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", r, flags=re.S)] for r in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S)]


def _pct(s: str) -> float:
    return float(s.replace("%", "").strip() or 0) / 100


def parse_chips(html: str) -> tuple[int, dict]:
    """(gameweek, {chip: {'gw': share using it that week, 'total': share who have used it}}) for the top 10k."""
    m = re.search(r"Chip Usage in GW\s*(\d+)", _text(html), flags=re.I) or re.search(r"Usage in GW\s*(\d+)", html)
    if not m:
        raise BadPage("no gameweek on the chips page")
    chips = {}
    for c in _rows(html):
        name = CHIP_NAMES.get(c[0].lower()) if len(c) >= 3 else None
        if name and name not in chips:
            chips[name] = {"gw": round(_pct(c[1]), 4), "total": round(_pct(c[2]), 4)}
    return int(m.group(1)), chips


def parse_ownership(html: str) -> dict[int, dict[int, float]]:
    """{tier: {player id: share owning him}}."""
    out = {}
    for tier, key in TIERS.items():
        m = re.search(r"['\"]?\b" + key + r"\b['\"]?\s*:\s*\{([^{}]*)\}", html)
        if not m:
            raise BadPage(f"no {key} ownership on the planner page")
        out[tier] = {int(i): float(v) / 100 for i, v in re.findall(r"(\d+)\s*:\s*([\d.]+)", m.group(1))}
    return out


def parse_eo(html: str) -> tuple[dict[int, float], dict[int, float], dict[int, str]]:
    """Top-10k (effective ownership, captaincy share, name) by player id."""
    eo, cap, names = {}, {}, {}
    for c in _rows(html):
        if len(c) >= 7 and c[0].isdigit() and c[4].endswith("%"):
            pid = int(c[0])
            eo[pid], cap[pid], names[pid] = _pct(c[4]), _pct(c[5]), c[2]
    if not eo:
        raise BadPage("no player rows on the effective ownership page")
    return eo, cap, names


def check(boot: dict, own: dict, eo: dict, cap: dict, names: dict) -> None:
    """Refuse figures that cannot be right: ids that are not these players, or squads that do not add up."""
    web = {e["id"]: e["web_name"] for e in boot["elements"]}
    known = [p for p in names if p in web]
    if len(known) < 300 or sum(1 for p in known if names[p] == web[p]) < 0.9 * len(known):
        raise BadPage("player ids do not match the game's")
    for tier, o in own.items():
        if not 14.0 <= sum(o.values()) <= 16.0:                       # every squad has 15 players
            raise BadPage(f"top {tier} ownership adds up to {sum(o.values()):.1f} players, not 15")
    if not 10.0 <= sum(eo.values()) <= 15.0 or not 0.8 <= sum(cap.values()) <= 1.1:
        raise BadPage(f"effective ownership {sum(eo.values()):.1f} / captaincy {sum(cap.values()):.2f} out of range")


def _get(path: str) -> str:
    r = requests.get(SITE + path, headers={"User-Agent": config.USER_AGENT}, timeout=40)
    r.raise_for_status()
    time.sleep(config.MIN_INTERVAL)
    return r.text


def _dir():
    return config.DATA_DIR / "livefpl"


def snapshot(gw: int) -> dict | None:
    p = _dir() / f"gw{gw}.json"
    if not p.exists():
        return None
    key = (str(p), p.stat().st_mtime)
    if key not in _CACHE:
        d = json.loads(p.read_text())
        for k in ("eo", "cap"):
            d[k] = {int(i): v for i, v in d[k].items()}
        d["own"] = {int(t): {int(i): v for i, v in o.items()} for t, o in d["own"].items()}
        _CACHE[key] = d
    return _CACHE[key]


def latest() -> dict | None:
    gws = [int(m.group(1)) for p in _dir().glob("gw*.json") if (m := re.fullmatch(r"gw(\d+)\.json", p.name))]
    return snapshot(max(gws)) if gws else None


def refresh(boot: dict, get=_get, force: bool = False) -> dict:
    """Read the current gameweek's figures if we do not have today's. Returns what happened; raises BadPage / requests errors."""
    cur = next((e["id"] for e in boot["events"] if e.get("is_current")), None)
    if not cur:
        return {"skipped": "no gameweek under way"}
    have, mark = _dir() / f"gw{cur}.json", _dir() / "last_try"
    now = time.time()
    if not force:
        if have.exists() and now - have.stat().st_mtime < REFRESH_AFTER:
            return {"skipped": "up to date", "gw": cur}
        if mark.exists() and now - mark.stat().st_mtime < RETRY_AFTER:
            return {"skipped": "tried within the hour", "gw": cur}
    _dir().mkdir(parents=True, exist_ok=True)
    mark.write_text(str(int(now)))
    gw, chips = parse_chips(get("chips"))
    if gw != cur:                                       # they have not caught up with the deadline yet
        return {"skipped": f"LiveFPL still shows GW{gw}", "gw": cur}
    eo, cap, names = parse_eo(get("EO"))
    own = parse_ownership(get(f"myteam/{min(cur + 1, 38)}"))
    check(boot, own, eo, cap, names)
    data = {"gw": gw, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "own": own, "eo": eo, "cap": cap, "chips": chips}
    tmp = have.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(have)
    return {"saved": gw}
