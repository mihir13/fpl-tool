#!/usr/bin/env bash
# Deploy to the home server (same host as the finance tracker, different directory).
#   FPL_HOST=user@your-server ./deploy/deploy.sh   (FPL_HOST is required; set it in your shell, not in git)
# Needs Tailscale/LAN access to the host and rsync + python3 on it.
set -euo pipefail
HOST="${FPL_HOST:?set FPL_HOST, e.g. root@<home-server>}"
DIR="${FPL_DIR:-/mnt/fpl-tool}"
PORT="${FPL_PORT:-8012}"
cd "$(dirname "$0")/.."

ssh "$HOST" "mkdir -p $DIR"
rsync -az --delete --exclude .venv --exclude data --exclude .git --exclude __pycache__ \
  --exclude .pytest_cache --exclude .env --exclude tests/fixtures/real ./ "$HOST:$DIR/"

ssh "$HOST" bash -s <<REMOTE
set -euo pipefail
cd $DIR
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
mkdir -p data
[ -f .env ] || echo "FPL_TEAM_ID=" > .env   # edit: put your team id here
cat > /etc/systemd/system/fpl-tool.service <<UNIT
[Unit]
Description=FPL tool
After=network-online.target
[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/.env
ExecStart=$DIR/.venv/bin/uvicorn --factory fpl.app:get_app --host 0.0.0.0 --port $PORT --timeout-graceful-shutdown 3
Restart=on-failure
# a long calculation must not keep the site down while restarting; SQLite and the caches survive a forced stop
TimeoutStopSec=6
[Install]
WantedBy=multi-user.target
UNIT
# daily full ingest 06:30 UK; every 30 min a one-request price refresh (logs price changes, keeps prices current);
# 03:45 keeps a small copy of your plans, settings and logs in /var/backups/fpl-tool; 07:00 saves the next gameweek's forecast and, once a gameweek is final, reviews you against the top 10k
cat > /etc/cron.d/fpl-tool <<CRON
CRON_TZ=Europe/London
30 6 * * * root cd $DIR && set -a && . ./.env && set +a && .venv/bin/python -m fpl.ingest >> data/ingest.log 2>&1
*/30 * * * * root cd $DIR && set -a && . ./.env && set +a && .venv/bin/python -m fpl.ingest --prices >> data/prices.log 2>&1
0 7 * * * root cd $DIR && set -a && . ./.env && set +a && flock -n data/study.lock .venv/bin/python -m fpl.study >> data/study.log 2>&1
45 3 * * * root cd $DIR && set -a && . ./.env && set +a && .venv/bin/python -m fpl.backup --to /var/backups/fpl-tool >> data/backup.log 2>&1
CRON
systemctl daemon-reload && systemctl enable --now fpl-tool && systemctl restart fpl-tool
.venv/bin/python -m fpl.ingest --no-summaries || echo "initial ingest failed - check network"
REMOTE
# a copy kept on the same drive does not survive that drive: bring the newest one here too (data/ is never committed)
ssh "$HOST" "cd $DIR && set -a && . ./.env && set +a && .venv/bin/python -m fpl.backup --to /var/backups/fpl-tool"
mkdir -p -m 700 data/backups && rsync -a "$HOST:/var/backups/fpl-tool/fpl-*.tar.gz" data/backups/
echo "Deployed: http://<host>:$PORT/"
