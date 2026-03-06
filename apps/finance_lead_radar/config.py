"""
apps/finance_lead_radar/config.py -- Configuration for Finance Lead Radar.
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

APP_DIR  = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
DB_PATH  = DATA_DIR / "radar.db"
INBOX_DIR = DATA_DIR / "inbox"

# ---------------------------------------------------------------------------
# Signal weights
# ---------------------------------------------------------------------------

SIGNAL_WEIGHTS: dict[str, int] = {
    "CFO_HIRE":               30,
    "CONTROLLER_HIRE":        25,
    "FINANCE_EXEC_HIRE":      22,
    "FUNDING_ROUND":          20,
    "GROWTH_FUNDING":         25,
    "IPO_FILING":             35,
    "AUDIT_CHANGE":           20,
    "ERP_MIGRATION":          18,
    "RESTATEMENT":            28,
    "HEADCOUNT_GROWTH":       15,
    "EXPANSION_ANNOUNCED":    12,
    "PE_ACQUISITION":         22,
}

# Signal decay windows in days (None = no decay)
SIGNAL_DECAY_DAYS: dict[str, int | None] = {
    "CFO_HIRE":               90,
    "CONTROLLER_HIRE":        90,
    "FINANCE_EXEC_HIRE":      90,
    "FUNDING_ROUND":          120,
    "GROWTH_FUNDING":         120,
    "IPO_FILING":             None,
    "AUDIT_CHANGE":           60,
    "ERP_MIGRATION":          120,
    "RESTATEMENT":            60,
    "HEADCOUNT_GROWTH":       90,
    "EXPANSION_ANNOUNCED":    90,
    "PE_ACQUISITION":         120,
}

DECAY_FLOOR = 0.1

# Convergence
CONVERGENCE_MAX  = 1.5
CONVERGENCE_STEP = 0.12

# Freshness
FRESHNESS_PENALTY_DAYS   = 60
FRESHNESS_PENALTY_FACTOR = 0.70

# Lead tiers
LEAD_TIERS = {
    "hot":       75,
    "strong":    55,
    "medium":    35,
    "watchlist": 15,
}

MIN_DISPLAY_SCORE = 15
