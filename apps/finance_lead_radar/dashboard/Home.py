"""
Finance Lead Radar -- Streamlit multipage entry point.

Run with:
    streamlit run apps/finance_lead_radar/dashboard/Home.py

This file IS the home page. Pages live in ./pages/.
"""

import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent

for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from dashboard.app import main

main()
