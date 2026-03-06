#!/usr/bin/env bash
# ============================================================================
# Finance Lead Radar - One-Command Start
#
# Usage:  bash start.sh
#
# What it does:
#   1. Kills any existing Streamlit processes on port 8501
#   2. Restores any .done CSV files in inbox (so they can be re-processed)
#   3. Runs the full data pipeline (collectors -> signals -> scoring -> outreach)
#   4. Launches the Streamlit dashboard at http://localhost:8501
# ============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$SCRIPT_DIR/apps/finance_lead_radar"
DASHBOARD="$APP_DIR/dashboard/Home.py"
INBOX="$APP_DIR/data/inbox"

echo ""
echo "========================================"
echo "  Finance Lead Radar"
echo "========================================"
echo ""

# --- Step 1: Kill anything on port 8501 ---
echo "[1/4] Clearing port 8501..."
if command -v powershell.exe &>/dev/null; then
    powershell.exe -Command "Get-NetTCPConnection -LocalPort 8501 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id \$_.OwningProcess -Force -ErrorAction SilentlyContinue }" 2>/dev/null || true
else
    lsof -ti:8501 | xargs kill -9 2>/dev/null || true
fi
echo "       Port 8501 cleared."

# --- Step 2: Restore .done CSVs so they can be re-ingested ---
echo "[2/4] Checking inbox..."
mkdir -p "$INBOX"
restored=0
for f in "$INBOX"/*.csv.done; do
    [ -f "$f" ] || continue
    base="${f%.done}"
    if [ ! -f "$base" ]; then
        mv "$f" "$base"
        restored=$((restored + 1))
    fi
done
if [ $restored -gt 0 ]; then
    echo "       Restored $restored CSV file(s) for re-processing."
else
    echo "       Inbox ready."
fi

# --- Step 3: Run the full pipeline ---
echo "[3/4] Running pipeline..."
echo ""
cd "$SCRIPT_DIR"
python "$APP_DIR/main.py" --full-run
echo ""

# --- Step 4: Launch dashboard ---
echo "[4/4] Launching dashboard..."
echo ""
echo "========================================"
echo "  Dashboard: http://localhost:8501"
echo "  Press Ctrl+C to stop"
echo "========================================"
echo ""

# Open browser after short delay
if command -v powershell.exe &>/dev/null; then
    (sleep 3 && powershell.exe -Command "Start-Process 'http://localhost:8501'" 2>/dev/null) &
elif command -v open &>/dev/null; then
    (sleep 3 && open "http://localhost:8501") &
elif command -v xdg-open &>/dev/null; then
    (sleep 3 && xdg-open "http://localhost:8501") &
fi

streamlit run "$DASHBOARD" \
    --server.port 8501 \
    --server.headless true \
    --browser.gatherUsageStats false
