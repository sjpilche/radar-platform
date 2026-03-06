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
    # --- Core data-cleanup signals (highest priority) ---
    "RESTATEMENT":            35,  # Filed 10-K/A = data was wrong
    "AUDIT_CHANGE":           30,  # 8-K auditor change = re-prove data integrity
    "ACCOUNTING_FIRM_CHANGE": 28,  # Switching accountants = transition pain
    "ERP_MIGRATION":          32,  # ERP change = guaranteed data cleanup need
    "CFO_DEPARTURE":          32,  # Leadership void = highest urgency
    "CFO_HIRE":               30,  # New CFO inherits messy data
    "CONTROLLER_HIRE":        25,  # Controller hire = finance build-out
    "FINANCE_EXEC_HIRE":      22,  # Finance exec hire = finance build-out
    "PE_ACQUISITION":         30,  # PE = forced data integration
    "M_AND_A_ACTIVITY":       30,  # M&A = forced data integration
    "MATERIAL_WEAKNESS":      32,  # Internal controls failure = data problems
    # --- Supporting signals ---
    "IPO_FILING":             28,  # IPO = data must be audit-ready
    "GROWTH_FUNDING":         20,  # Large round = scaling pains
    "DATA_QUALITY_PAIN":      22,  # Hiring data roles = messy data
    "COMPLIANCE_PRESSURE":    22,  # SOX/SOC 2/internal audit hires
    "COMPETITOR_FRUSTRATION": 24,  # Unhappy with current tools
    "LATE_FILING":            25,  # Late filing = data not ready
    "LEGACY_TECH":            18,  # Outdated finance tools
    "TECH_TRANSITION":        22,  # Actively switching technology
    "FRAGMENTED_STACK":       16,  # Many disconnected tools
    "CONSTRUCTION_COMPANY":   20,  # Industry match for Jake CFO
    # --- Deprioritized signals (kept but lower weight) ---
    "FUNDING_ROUND":          12,  # Generic funding != data cleanup
    "HEADCOUNT_GROWTH":        5,  # Growth alone != data problems
    "EXPANSION_ANNOUNCED":     5,  # Expansion != data problems
    "COMPLIANCE_ISSUE":       10,  # Tax liens != financial data quality
    "WEBSITE_VISITOR":        10,  # Low-intent visitor
    "HIGH_INTENT_VISITOR":    15,  # High intent but not cleanup-specific
}

# ---------------------------------------------------------------------------
# Data Cleanup Pain -- signals that directly indicate data cleanup need
# ---------------------------------------------------------------------------

CLEANUP_SIGNAL_TYPES: list[str] = [
    "RESTATEMENT",
    "AUDIT_CHANGE",
    "ACCOUNTING_FIRM_CHANGE",
    "ERP_MIGRATION",
    "CFO_DEPARTURE",
    "CFO_HIRE",
    "PE_ACQUISITION",
    "M_AND_A_ACTIVITY",
    "MATERIAL_WEAKNESS",
    "LATE_FILING",
]

# Cleanup pain sub-weights: how much each signal contributes to data_cleanup_pain_score
CLEANUP_PAIN_WEIGHTS: dict[str, float] = {
    "RESTATEMENT":            1.0,   # Highest -- data was literally wrong
    "MATERIAL_WEAKNESS":      0.95,  # Controls failure = data problems
    "ERP_MIGRATION":          0.90,  # System change = data migration pain
    "AUDIT_CHANGE":           0.80,  # New auditor = re-prove everything
    "ACCOUNTING_FIRM_CHANGE": 0.75,  # Switching accountants
    "PE_ACQUISITION":         0.85,  # Post-acquisition integration
    "M_AND_A_ACTIVITY":       0.85,  # Merger data integration
    "CFO_DEPARTURE":          0.70,  # Leadership gap
    "CFO_HIRE":               0.65,  # New CFO inherits problems
    "LATE_FILING":            0.60,  # Data wasn't ready on time
}

# Signal decay windows in days (None = no decay)
SIGNAL_DECAY_DAYS: dict[str, int | None] = {
    # Core cleanup signals -- longer windows (act within 90-120 days)
    "RESTATEMENT":            90,
    "AUDIT_CHANGE":           90,
    "ACCOUNTING_FIRM_CHANGE": 90,
    "ERP_MIGRATION":          120,
    "CFO_DEPARTURE":          60,    # Urgent -- short window
    "CFO_HIRE":               90,
    "CONTROLLER_HIRE":        90,
    "FINANCE_EXEC_HIRE":      90,
    "PE_ACQUISITION":         120,
    "M_AND_A_ACTIVITY":       120,
    "MATERIAL_WEAKNESS":      90,
    "LATE_FILING":            60,
    # Supporting signals
    "IPO_FILING":             None,
    "GROWTH_FUNDING":         120,
    "DATA_QUALITY_PAIN":      90,
    "COMPLIANCE_PRESSURE":    60,
    "COMPETITOR_FRUSTRATION": 60,
    "LEGACY_TECH":            None, # Doesn't decay -- tech debt is persistent
    "TECH_TRANSITION":        120,
    "FRAGMENTED_STACK":       None,
    "CONSTRUCTION_COMPANY":   None, # Doesn't decay -- industry is permanent
    # Deprioritized
    "FUNDING_ROUND":          120,
    "HEADCOUNT_GROWTH":       60,
    "EXPANSION_ANNOUNCED":    60,
    "COMPLIANCE_ISSUE":       90,
    "WEBSITE_VISITOR":        30,
    "HIGH_INTENT_VISITOR":    14,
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
