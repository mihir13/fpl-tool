"""python scripts/backtest.py   (uses FPL_DATA_DIR ingest data) - compares the model with naive baselines."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fpl import backtest, db, model, service

conn = db.connect()
boot, fx, summ, ready = service.load_ingested(conn)
then = backtest.known(conn, boot, range(5, ready + 1))
res = backtest.run(boot, fx, summ, model.Params(), start=5, end=ready, then=then)
print("ratings and injury flags as saved before the deadline for GW", sorted(then), "- left out for the others")
print("player-GW rows:", res.pop("n_rows"), "| GWs 5-%d" % ready)
print(f'{"model":8}{"MAE":>7}{"RMSE":>7}{"bias":>7}{"r":>7}{"rho":>7}{"top25":>7}')
for k, m in res.items():
    print(f'{k:8}{m["mae"]:7.3f}{m["rmse"]:7.3f}{m["bias"]:7.3f}{m["r"]:7.3f}{m["rho"]:7.3f}{m["top"]:7.2f}')
