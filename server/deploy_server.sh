#!/usr/bin/env bash
set -euo pipefail

# ACG Image Tracer Server - Linux (Ubuntu/Debian) One-Click Deployment
# Binds 127.0.0.1:8090 by default (matches Mode A On-Demand SSH Tunnel, zero new public ports).

APP_DIR="/opt/acg-tracer"
DATA_DIR="/var/lib/acg-tracer"
SERVICE_USER="acgtracer"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/5] Creating service user and directories..."
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  sudo useradd --system --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER"
fi
sudo install -d -m 755 "$APP_DIR"
sudo install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 700 "$DATA_DIR"

echo "[2/5] Syncing server code..."
sudo cp -r "$SCRIPT_DIR/app" "$SCRIPT_DIR/tracer_core" "$SCRIPT_DIR/requirements.txt" "$SCRIPT_DIR/tracer_cli.py" "$APP_DIR/"

echo "[3/5] Setting up Python venv..."
if [ ! -x "$APP_DIR/.venv/bin/pip" ]; then
  if ! dpkg -s python3-venv python3-pip >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-pip
  fi
  sudo rm -rf "$APP_DIR/.venv"
  sudo python3 -m venv "$APP_DIR/.venv"
fi
if ! "$APP_DIR/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
  sudo "$APP_DIR/.venv/bin/python" -m ensurepip --upgrade || true
fi
sudo env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy \
  "$APP_DIR/.venv/bin/python" -m pip install --upgrade pip -q
sudo env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy \
  "$APP_DIR/.venv/bin/python" -m pip install -r "$APP_DIR/requirements.txt" -q

echo "[4/5] Configuring environment..."
AISTUDIO_KEY=""
if [ -f /var/lib/aistudio2api/.env ]; then
  AISTUDIO_KEY="$(sudo grep -E '^PROXY_API_KEY=' /var/lib/aistudio2api/.env | head -n1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
fi

if [ ! -f "$DATA_DIR/.env" ]; then
  RAND_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  sudo tee "$DATA_DIR/.env" >/dev/null <<EOF
TRACER_LISTEN_HOST=127.0.0.1
TRACER_LISTEN_PORT=8090
TRACER_API_TOKEN=${RAND_TOKEN}
AISTUDIO_BASE_URL=http://127.0.0.1:2048/v1
AISTUDIO_NATIVE_BASE_URL=http://127.0.0.1:2048/v1beta
AISTUDIO_API_KEY=${AISTUDIO_KEY}
TRACER_FLASH_MODEL=gemini-2.5-flash
TRACER_PRO_MODEL=gemini-2.5-pro
TRACER_OUTBOUND_PROXY=http://127.0.0.1:7897
TRACER_DB_PATH=/var/lib/acg-tracer/tracer_cache.db
# Optional: comma-separated SauceNAO API keys for relay rotation.
# How to get a free key: register or log in at https://saucenao.com/user.php,
# then open https://saucenao.com/user.php?page=search-api and copy the API Key.
# Free accounts have per-30-second and daily request limits; multiple keys rotate automatically.
# SAUCENAO_API_KEYS=
EOF
  sudo chown "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR/.env"
  sudo chmod 600 "$DATA_DIR/.env"
  echo "Generated new TRACER_API_TOKEN in $DATA_DIR/.env"
fi

echo "[5/5] Installing and starting systemd service..."
sudo tee /etc/systemd/system/acg-tracer.service >/dev/null <<EOF
[Unit]
Description=ACG Image Tracer AI Provenance Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
EnvironmentFile=${DATA_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/uvicorn app.main:app --host \${TRACER_LISTEN_HOST} --port \${TRACER_LISTEN_PORT} --workers 1
Restart=always
RestartSec=3
MemoryMax=300M

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now acg-tracer.service
sleep 2

TOKEN="$(sudo grep -E '^TRACER_API_TOKEN=' "$DATA_DIR/.env" | cut -d= -f2-)"
echo "Health check:"
curl --noproxy '*' -fsS -H "Authorization: Bearer ${TOKEN}" http://127.0.0.1:8090/api/v1/health
echo ""
echo "Deployment complete! App Bearer Token is stored securely in $DATA_DIR/.env (TRACER_API_TOKEN)."
if [ "${1:-}" = "--show-token" ]; then
  echo "TRACER_API_TOKEN=${TOKEN}"
else
  echo "Run with --show-token or inspect $DATA_DIR/.env manually to view it."
fi
