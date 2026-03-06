"""
signals/trigger_signals.py -- Convert triggers into materialized signals.

Idempotent: one signal per account + type + week bucket.
"""

import logging
from pathlib import Path

import sys
_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, SIGNAL_WEIGHTS
from radar_core.db.database import get_connection
from radar_core.signals.base import fire_signal
from radar_core.utils.time import iso_week_bucket

logger = logging.getLogger(__name__)

# Map trigger_type -> signal_type
TRIGGER_TO_SIGNAL = {
    "cfo_hire":              "CFO_HIRE",
    "controller_hire":       "CONTROLLER_HIRE",
    "finance_exec_hire":     "FINANCE_EXEC_HIRE",
    "ipo_filing":            "IPO_FILING",
    "restatement":           "RESTATEMENT",
    "audit_change":          "AUDIT_CHANGE",
    "funding_round":         "FUNDING_ROUND",
    "growth_funding":        "GROWTH_FUNDING",
    "pe_acquisition":        "PE_ACQUISITION",
    "erp_migration":         "ERP_MIGRATION",
    "expansion_announced":   "EXPANSION_ANNOUNCED",
    "headcount_growth":      "HEADCOUNT_GROWTH",
    "construction_company":  "CONSTRUCTION_COMPANY",
    "data_quality_pain":     "DATA_QUALITY_PAIN",
    "compliance_pressure":   "COMPLIANCE_PRESSURE",
    "ma_activity":           "M_AND_A_ACTIVITY",
    "cfo_departure":         "CFO_DEPARTURE",
    "accounting_firm_change":"ACCOUNTING_FIRM_CHANGE",
    # Competitive intelligence
    "competitor_frustration": "COMPETITOR_FRUSTRATION",
    # Website visitor intent
    "website_visitor":       "WEBSITE_VISITOR",
    "high_intent_visitor":   "HIGH_INTENT_VISITOR",
    # Filing monitor
    "late_filing":           "LATE_FILING",
    "material_weakness":     "MATERIAL_WEAKNESS",
    "compliance_issue":      "COMPLIANCE_ISSUE",
    # Tech stack
    "legacy_tech":           "LEGACY_TECH",
    "tech_transition":       "TECH_TRANSITION",
    "fragmented_stack":      "FRAGMENTED_STACK",
}


def run() -> int:
    """Convert unprocessed triggers into signals. Returns count fired."""
    fired = 0

    with get_connection(DB_PATH) as conn:
        # Get all triggers not yet converted (simple approach: try to fire, dedup handles rest)
        rows = conn.execute("""
            SELECT t.id, t.account_id, t.trigger_type, t.trigger_date, t.payload_json
            FROM triggers t
            ORDER BY t.trigger_date
        """).fetchall()

    for row in rows:
        signal_type = TRIGGER_TO_SIGNAL.get(row["trigger_type"])
        if not signal_type:
            continue

        weight = SIGNAL_WEIGHTS.get(signal_type, 10)
        week = iso_week_bucket()

        inserted = fire_signal(
            db_path=DB_PATH,
            entity_id=row["account_id"],
            signal_type=signal_type,
            weight=weight,
            source="trigger_signals",
            detail=row["payload_json"],
            week_bucket=week,
            entity_id_column="account_id",
        )
        if inserted:
            fired += 1

    logger.info("trigger_signals: fired %d new signals from %d triggers", fired, len(rows))
    return fired
