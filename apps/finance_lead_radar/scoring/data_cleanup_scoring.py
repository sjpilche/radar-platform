"""
scoring/data_cleanup_scoring.py -- Data Cleanup Pain Score.

Calculates a 0-100 pain score per lead based on which cleanup-relevant
signals are present.  Stores the score and a human-readable explanation
on the leads table so outreach can reference it.

Runs AFTER icp_scoring in the pipeline.
"""

import json
import logging
from pathlib import Path

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, CLEANUP_SIGNAL_TYPES, CLEANUP_PAIN_WEIGHTS
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)

# Max raw pain before normalization -- a company hitting all 10 signals
# would score sum(CLEANUP_PAIN_WEIGHTS.values()) which is ~8.05.
# We normalize to 0-100 scale.
_MAX_RAW = sum(CLEANUP_PAIN_WEIGHTS.values())

# Signal type -> human-readable pain reason
PAIN_REASONS: dict[str, str] = {
    "RESTATEMENT":            "filed a financial restatement (data was wrong)",
    "MATERIAL_WEAKNESS":      "disclosed material weakness in internal controls",
    "ERP_MIGRATION":          "migrating ERP systems (data must be cleaned and mapped)",
    "AUDIT_CHANGE":           "changed auditors (must re-prove data integrity)",
    "ACCOUNTING_FIRM_CHANGE": "switching accounting firms (transition pain)",
    "PE_ACQUISITION":         "acquired by PE (post-acquisition data integration)",
    "M_AND_A_ACTIVITY":       "involved in M&A (multi-entity data consolidation)",
    "CFO_DEPARTURE":          "CFO departed (leadership gap, data trust unknown)",
    "CFO_HIRE":               "hiring new CFO (will inherit data they can't trust)",
    "LATE_FILING":            "filed late with SEC (data wasn't ready on time)",
}

# Convergence bonus: multiple cleanup signals compound the pain
CONVERGENCE_THRESHOLDS = [
    (5, 1.40),  # 5+ cleanup signals = 40% bonus
    (4, 1.30),  # 4 cleanup signals = 30% bonus
    (3, 1.20),  # 3 cleanup signals = 20% bonus
    (2, 1.10),  # 2 cleanup signals = 10% bonus
]


def compute_pain_score(signal_types: list[str]) -> tuple[float, list[str]]:
    """
    Compute the data cleanup pain score from a list of signal types.

    Returns (score_0_to_100, list_of_pain_reasons).
    """
    raw = 0.0
    reasons: list[str] = []

    seen = set()
    for sig in signal_types:
        if sig in seen:
            continue
        seen.add(sig)

        pw = CLEANUP_PAIN_WEIGHTS.get(sig)
        if pw is None:
            continue
        raw += pw
        reason = PAIN_REASONS.get(sig, sig.lower().replace("_", " "))
        reasons.append(reason)

    if raw == 0:
        return 0.0, []

    # Normalize to 0-100
    score = min((raw / _MAX_RAW) * 100, 100.0)

    # Convergence bonus for multiple cleanup signals
    n_cleanup = len(reasons)
    for threshold, multiplier in CONVERGENCE_THRESHOLDS:
        if n_cleanup >= threshold:
            score = min(score * multiplier, 100.0)
            break

    return round(score, 1), reasons


def run() -> int:
    """Score all leads for data cleanup pain. Returns count updated."""
    updated = 0

    with get_connection(DB_PATH) as conn:
        # Get all leads
        leads = conn.execute("""
            SELECT l.id, l.account_id
            FROM leads l
            WHERE l.score > 0
        """).fetchall()

    if not leads:
        logger.info("data_cleanup_scoring: no leads to score.")
        return 0

    logger.info("data_cleanup_scoring: scoring %d leads for cleanup pain.", len(leads))

    with get_connection(DB_PATH) as conn:
        for lead in leads:
            # Get this account's signal types
            signals = conn.execute("""
                SELECT DISTINCT signal_type
                FROM signals
                WHERE account_id = ?
            """, (lead["account_id"],)).fetchall()

            signal_types = [s["signal_type"] for s in signals]
            pain_score, reasons = compute_pain_score(signal_types)

            # Build explanation text
            if reasons:
                explanation = f"Pain score: {pain_score}/100. "
                explanation += "This company " + "; ".join(reasons) + "."
            else:
                explanation = "No data cleanup signals detected."

            # Determine confidence tier based on number of cleanup signals
            n_cleanup = sum(1 for s in signal_types if s in CLEANUP_PAIN_WEIGHTS)
            if n_cleanup >= 3:
                tier = "confirmed"
            elif n_cleanup >= 2:
                tier = "strong"
            elif n_cleanup >= 1:
                tier = "emerging"
            else:
                tier = "speculative"

            # Store pain score in leads.notes (JSON), explanation in intent_summary,
            # and confidence tier
            existing_notes = conn.execute(
                "SELECT notes FROM leads WHERE id = ?", (lead["id"],)
            ).fetchone()
            try:
                notes = json.loads(existing_notes["notes"] or "{}") if existing_notes["notes"] else {}
            except (json.JSONDecodeError, TypeError):
                notes = {}

            notes["data_cleanup_pain_score"] = pain_score
            notes["cleanup_signals"] = [s for s in signal_types if s in CLEANUP_PAIN_WEIGHTS]

            conn.execute("""
                UPDATE leads SET
                    intent_summary = ?,
                    confidence_tier = ?,
                    notes = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (explanation, tier, json.dumps(notes), lead["id"]))
            updated += 1

    logger.info("data_cleanup_scoring: updated %d leads with pain scores.", updated)
    return updated
