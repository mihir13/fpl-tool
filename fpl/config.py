"""Runtime configuration, all overridable via environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = os.getenv("FPL_BASE_URL", "https://fantasy.premierleague.com/api/")
DATA_DIR = Path(os.getenv("FPL_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.getenv("FPL_DB_PATH", DATA_DIR / "fpl.db"))
CACHE_DIR = Path(os.getenv("FPL_CACHE_DIR", DATA_DIR / "cache"))
TEAM_ID = os.getenv("FPL_TEAM_ID")  # your manager id, from the team page URL
USER_AGENT = os.getenv("FPL_USER_AGENT", "fpl-tool-personal/0.1 (private, low-volume)")
MIN_INTERVAL = float(os.getenv("FPL_MIN_INTERVAL", "1.0"))  # seconds between live requests
# 0..1: how far team expected goals move towards the betting market (odds.py). 0 (off) until backtested.
MARKET_WEIGHT = min(max(float(os.getenv("FPL_MARKET_WEIGHT") or 0), 0.0), 1.0)
HORIZON = int(os.getenv("FPL_HORIZON", "5"))  # gameweeks looked ahead
# The price refresh also rebuilds saved projections when a player's status or chance of playing changes. On unless "0".
NEWS_REBUILD = os.getenv("FPL_NEWS_REBUILD", "1") != "0"
# At most one such rebuild per this many minutes. Under 60 so half-hourly cron jitter does not push it to 90.
NEWS_REBUILD_MIN_MINUTES = max(float(os.getenv("FPL_NEWS_REBUILD_MIN_MINUTES") or 55), 0.0)
