#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/home/anujkeshari786/job_mcp}"
USER_NAME="${USER_NAME:-anujkeshari786}"
cd "$APP_DIR"

echo "=== AutoApply-MCP Production Deployment ==="
echo "--> Ensuring system dependencies and Python virtualenv..."
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv python3-pip nginx sqlite3 git curl

if [ ! -d "venv" ]; then
    python3 -m venv venv
fi
./venv/bin/pip install --upgrade pip -q
if [ -f "requirements.txt" ]; then
    ./venv/bin/pip install -r requirements.txt -q
fi

echo "--> Safely backing up SQLite ledger (WAL-safe)..."
mkdir -p db backups
if [ -f "db/jobs_ledger.sqlite" ]; then
    TS="$(date -u +%Y%m%dT%H%M%SZ)"
    sqlite3 db/jobs_ledger.sqlite ".backup backups/jobs_ledger_${TS}.sqlite"
fi

echo "--> Installing Nginx configuration (preserving existing Certbot SSL blocks)..."
if [ -f "/etc/nginx/sites-available/job_mcp" ] && grep -q "ssl_certificate" /etc/nginx/sites-available/job_mcp; then
    sudo sed -i 's/public, max-age=604800, immutable/no-cache, must-revalidate/g; s/expires 7d;/expires -1;/g' /etc/nginx/sites-available/job_mcp
else
    sudo cp "$APP_DIR/nginx_job_mcp.conf" /etc/nginx/sites-available/job_mcp
fi
sudo ln -sf /etc/nginx/sites-available/job_mcp /etc/nginx/sites-enabled/job_mcp
if [ -f "/etc/nginx/sites-enabled/34-59-2-73.sslip.io" ]; then
    sudo sed -i 's/max-age=604800, immutable/no-cache, must-revalidate/g; s/expires 7d;/expires -1;/g' /etc/nginx/sites-enabled/34-59-2-73.sslip.io
fi
sudo nginx -t
sudo systemctl enable nginx
sudo systemctl reload nginx

echo "--> Installing canonical systemd services (web + separate scout)..."
sudo cp "$APP_DIR/config/job-mcp.service" /etc/systemd/system/job-mcp.service
sudo cp "$APP_DIR/config/job-mcp-scout.service" /etc/systemd/system/job-mcp-scout.service

if [ ! -f "$APP_DIR/.env" ]; then
    echo "WARNING: $APP_DIR/.env not found. Create it with AUTOAPPLY_ACCESS_TOKEN and secrets before external API calls."
fi

echo "--> Syncing static hosting bundle and reloading systemd..."
./venv/bin/python -c "from modules.snapshot_publication import ensure_static_bundle; ensure_static_bundle()"
sudo systemctl daemon-reload
sudo systemctl enable job-mcp.service job-mcp-scout.service
sudo systemctl restart job-mcp.service
sudo systemctl restart job-mcp-scout.service

sleep 2
echo "--> Checking systemd and local API health..."
sudo systemctl status job-mcp.service job-mcp-scout.service --no-pager -l
curl -fsS -o /dev/null -w "Local /api/dashboard/overview HTTP %{http_code}\n" http://127.0.0.1:8080/api/dashboard/overview
