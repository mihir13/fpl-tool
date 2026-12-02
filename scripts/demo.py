"""Run the full app offline on synthetic data (no network): python scripts/demo.py -> http://127.0.0.1:8012/?team_id=1"""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import uvicorn
from fpl import db, ingest
from fpl.app import create_app
from fpl.client import FPLClient
from tests import fakedata as fd

boot, fx = fd.make_bootstrap(), fd.make_fixtures()
sess = fd.FakeSession(fd.routes_for(boot, fx, fd.make_entry_data(boot)))
client = FPLClient(base_url="https://x/api/", cache_dir=tempfile.mkdtemp(), min_interval=0, session=sess)
conn = db.connect(":memory:")
ingest.run(client, conn)
uvicorn.run(create_app(conn, client), host="127.0.0.1", port=8012)
