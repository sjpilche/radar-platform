"""
Streamlit multipage entry point for Warehouse Tenant Radar.

Run with:
    streamlit run apps/warehouse_radar/radar/dashboard/Home.py
"""

import sys
from pathlib import Path

# App dir (apps/warehouse_radar) for `radar.*` imports
_APP_DIR = Path(__file__).resolve().parent.parent.parent
# Repo root for `radar_core.*` imports
_REPO_ROOT = _APP_DIR.parent.parent

for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from radar.dashboard.app import main

main()
