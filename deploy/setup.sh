#!/usr/bin/env bash
# One-time bootstrap for Ubuntu 22.04/24.04 on a single EC2 instance.
#   sudo bash deploy/setup.sh <domain-or-public-ip>
# Re-runnable: it will not overwrite an existing /opt/symbiosis/.env.
set -euo pipefail

SERVER_NAME="${1:-_}"
APP_DIR=/opt/symbiosis
DATA_DIR=/var/lib/symbiosis
REPO_URL="${REPO_URL:-https://github.com/guptadeepak18/symbiosis.git}"

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }

echo "==> Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git nginx sqlite3 ufw

echo "==> Creating service user and folders"
id symbiosis >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/symbiosis --shell /usr/sbin/nologin symbiosis
mkdir -p "$DATA_DIR" "$DATA_DIR/backups"
chown -R symbiosis:symbiosis "$DATA_DIR"

echo "==> Fetching code"
if [ -d "$APP_DIR/.git" ]; then
  sudo -u symbiosis git -C "$APP_DIR" pull --ff-only
else
  git clone "$REPO_URL" "$APP_DIR"
fi
chown -R symbiosis:symbiosis "$APP_DIR"

echo "==> Python environment"
sudo -u symbiosis python3 -m venv "$APP_DIR/.venv"
sudo -u symbiosis "$APP_DIR/.venv/bin/pip" install --upgrade pip
sudo -u symbiosis "$APP_DIR/.venv/bin/pip" install -e "$APP_DIR"

echo "==> Configuration"
if [ ! -f "$APP_DIR/.env" ]; then
  SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
  ADMINPW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(14))')
  cat > "$APP_DIR/.env" <<ENV
SECRET_KEY=$SECRET
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=$ADMINPW
ADMIN_NAME=Administrator
DATABASE_URL=sqlite:////var/lib/symbiosis/symbiosis.db
AUTO_SCHEMA=false
# Set to true once HTTPS works (see DEPLOY.md). Login cookies are not sent over plain HTTP when this is true.
COOKIE_SECURE=false

AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=PASTE_YOUR_KEY_HERE
ENV
  chown symbiosis:symbiosis "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  echo "    Created $APP_DIR/.env  (initial admin password: $ADMINPW)"
  echo "    >>> Edit it now: sudo nano $APP_DIR/.env  (admin email, ANTHROPIC_API_KEY)"
else
  echo "    $APP_DIR/.env already exists - left untouched"
fi

echo "==> systemd service"
cp "$APP_DIR/deploy/symbiosis.service" /etc/systemd/system/symbiosis.service
systemctl daemon-reload
systemctl enable symbiosis

echo "==> nginx"
sed "s/SERVER_NAME/$SERVER_NAME/" "$APP_DIR/deploy/nginx-symbiosis.conf" > /etc/nginx/sites-available/symbiosis
ln -sf /etc/nginx/sites-available/symbiosis /etc/nginx/sites-enabled/symbiosis
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx || systemctl restart nginx

echo "==> Firewall (SSH + web only)"
ufw allow OpenSSH >/dev/null
ufw allow 'Nginx Full' >/dev/null
ufw --force enable >/dev/null

echo "==> Nightly database backup"
install -m 755 "$APP_DIR/deploy/backup.sh" /usr/local/bin/symbiosis-backup
echo '15 2 * * * symbiosis /usr/local/bin/symbiosis-backup' > /etc/cron.d/symbiosis-backup

echo
echo "Done. Next:"
echo "  1) sudo nano $APP_DIR/.env       # set ADMIN_EMAIL and ANTHROPIC_API_KEY"
echo "  2) sudo systemctl restart symbiosis"
echo "  3) curl http://127.0.0.1:8000/api/health"
