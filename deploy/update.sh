#!/usr/bin/env bash
# Deploy the latest code from GitHub:  sudo bash /opt/symbiosis/deploy/update.sh
set -euo pipefail
APP_DIR=/opt/symbiosis
/usr/local/bin/symbiosis-backup || true          # snapshot before any migration
sudo -u symbiosis git -C "$APP_DIR" pull --ff-only
sudo -u symbiosis "$APP_DIR/.venv/bin/pip" install -e "$APP_DIR" -q
systemctl restart symbiosis                       # migrations run on startup (AUTO_SCHEMA=false)
sleep 3
curl -fsS http://127.0.0.1:8000/api/health && echo " - healthy"
