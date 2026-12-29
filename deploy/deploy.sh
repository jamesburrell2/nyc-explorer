#!/usr/bin/env bash
# deploy.sh — deploy nyc-explorer to VPS
set -euo pipefail

REMOTE="balr-vps"
DEPLOY_DIR="/opt/nyc-explorer"
DB_DIR="/var/lib/nyc-explorer"

echo "==> Syncing files to VPS..."
rsync -az --delete \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  --exclude '.env' \
  --exclude 'venv' \
  --exclude 'deploy' \
  "$(dirname "$0")/../" \
  "${REMOTE}:${DEPLOY_DIR}/"

echo "==> Installing/updating Python deps..."
ssh "${REMOTE}" "
  set -e
  cd ${DEPLOY_DIR}
  if [ ! -d venv ]; then
    python3 -m venv venv
  fi
  venv/bin/pip install -q --upgrade pip
  venv/bin/pip install -q -r requirements.txt
"

echo "==> Creating DB directory..."
ssh "${REMOTE}" "
  mkdir -p ${DB_DIR}
  chown www-data:www-data ${DB_DIR}
"

echo "==> Setting up .env on VPS (if not present)..."
ssh "${REMOTE}" "
  if [ ! -f ${DEPLOY_DIR}/.env ]; then
    cp ${DEPLOY_DIR}/.env.example ${DEPLOY_DIR}/.env
    echo 'Created .env from example — edit DB_PATH and other settings as needed.'
  fi
  chown www-data:www-data ${DEPLOY_DIR}/.env
  chmod 640 ${DEPLOY_DIR}/.env
"

echo "==> Installing systemd service..."
ssh "${REMOTE}" "
  cp ${DEPLOY_DIR}/deploy/nyc-explorer.service /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable nyc-explorer
"

echo "==> Installing nginx config..."
ssh "${REMOTE}" "
  cp ${DEPLOY_DIR}/deploy/nginx-explorer.conf /etc/nginx/sites-available/nyc-explorer
  ln -sf /etc/nginx/sites-available/nyc-explorer /etc/nginx/sites-enabled/nyc-explorer
  nginx -t && systemctl reload nginx
"

echo "==> Obtaining SSL certificate (if needed)..."
ssh "${REMOTE}" "
  if [ ! -d /etc/letsencrypt/live/explorer.paywith.nyc ]; then
    certbot certonly --nginx -d explorer.paywith.nyc --non-interactive --agree-tos \
      --email admin@paywith.nyc --redirect || true
  fi
"

echo "==> Restarting nyc-explorer service..."
ssh "${REMOTE}" "systemctl restart nyc-explorer && systemctl status nyc-explorer --no-pager"

echo ""
echo "==> Done! Explorer should be live at https://explorer.paywith.nyc"
