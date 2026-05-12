#!/usr/bin/env bash
# Zero Human Touch Pipeline — One-time setup
set -e

echo "======================================"
echo "  Zero Human Touch Pipeline Setup"
echo "======================================"

# Python dependencies
echo "[1/3] Installing Python dependencies…"
pip3 install -r requirements.txt

# Playwright browsers
echo "[2/3] Installing Playwright browsers (Chromium)…"
python3 -m playwright install chromium
python3 -m playwright install-deps chromium || true   # requires sudo on some systems

# Create output directory
echo "[3/3] Creating builds directory…"
mkdir -p builds

echo ""
echo "======================================"
echo "  Setup complete!"
echo ""
echo "  REQUIRED: Add your Anthropic API key to .env:"
echo "    ANTHROPIC_API_KEY=sk-ant-..."
echo ""
echo "  OPTIONAL: Add SMTP credentials to .env to enable"
echo "  real email delivery (Gmail App Password):"
echo "    EMAIL_FROM=you@gmail.com"
echo "    SMTP_USER=you@gmail.com"
echo "    SMTP_PASSWORD=xxxx-xxxx-xxxx-xxxx"
echo ""
echo "  Start the pipeline:"
echo "    python3 main.py"
echo "======================================"
