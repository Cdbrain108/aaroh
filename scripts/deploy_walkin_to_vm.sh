#!/usr/bin/env bash
set -e

echo "=== Extracting Walkin Patch ==="
tar -xzf /home/anujkeshari786/patch_walkin.tar.gz -C /home/anujkeshari786/job_mcp/

echo "=== Restarting job-mcp.service ==="
sudo systemctl restart job-mcp.service
sleep 2

echo "=== Service Status ==="
systemctl is-active job-mcp.service

echo "=== Testing /api/walkins ==="
curl -s http://127.0.0.1:8080/api/walkins | head -c 250
echo ""

echo "=== Testing Port 80 (Nginx) ==="
curl -s http://127.0.0.1/ | grep -i "walk-in" | head -n 3 || true
echo "Deploy Complete!"
