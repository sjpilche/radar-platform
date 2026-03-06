#!/usr/bin/env bash
# Warehouse Tenant Radar — Quick Start (macOS / Linux)
set -e

echo ""
echo "  ======================================"
echo "    Warehouse Tenant Radar - Setup"
echo "  ======================================"
echo ""

# -------------------------------------------------------
# 1. Check for Python
# -------------------------------------------------------
if ! command -v python3 &>/dev/null; then
    echo "  [ERROR] Python 3 is not installed."
    echo ""
    echo "  Install it:"
    echo "    macOS:  brew install python"
    echo "    Ubuntu: sudo apt install python3 python3-venv"
    echo ""
    exit 1
fi

PYVER=$(python3 --version 2>&1)
echo "  Found $PYVER"

# -------------------------------------------------------
# 2. Create virtual environment (first run only)
# -------------------------------------------------------
if [ ! -d ".venv" ]; then
    echo ""
    echo "  Creating virtual environment... (first run only)"
    python3 -m venv .venv
fi

# -------------------------------------------------------
# 3. Activate venv and install dependencies
# -------------------------------------------------------
source .venv/bin/activate

if ! python -c "import streamlit" &>/dev/null; then
    echo ""
    echo "  Installing dependencies... (first run only, ~2 min)"
    pip install --quiet -r requirements.txt
    echo "  Dependencies installed."
fi

# -------------------------------------------------------
# 4. Create .env if missing
# -------------------------------------------------------
if [ ! -f ".env" ]; then
    echo ""
    echo "  Creating .env from template..."
    cp .env.example .env
    echo "  NOTE: Edit .env to add your RAPIDAPI_KEY for live job data."
fi

# -------------------------------------------------------
# 5. Initialize database and seed sample data
# -------------------------------------------------------
echo ""
echo "  Initializing database..."
python -c "from radar.db.database import init_db; init_db()"

COUNT=$(python -c "import sqlite3; c=sqlite3.connect('data/radar.db'); print(c.execute('SELECT COUNT(*) FROM companies').fetchone()[0]); c.close()" 2>/dev/null || echo "0")
if [ "$COUNT" = "0" ]; then
    echo "  Seeding sample data..."
    python main.py --seed
fi

# -------------------------------------------------------
# 6. Launch dashboard
# -------------------------------------------------------
echo ""
echo "  ======================================"
echo "    Launching dashboard..."
echo "    Opening http://localhost:8501"
echo "  ======================================"
echo ""
echo "  (Press Ctrl+C to stop)"
echo ""

# Open browser after delay
(sleep 3 && open "http://localhost:8501" 2>/dev/null || xdg-open "http://localhost:8501" 2>/dev/null) &

streamlit run radar/dashboard/app.py \
    --server.port 8501 \
    --server.headless true \
    --theme.base dark \
    --browser.gatherUsageStats false
