"""
radar/scoring/lead_scoring.py

Computes a weighted, decay-adjusted score per company from their signals
and upserts the result into the leads table.

Formula (see docs/scoring.md):
    score = Σ (signal.weight × decay_factor)
    decay_factor = max(DECAY_FLOOR, 1.0 - days_old / decay_days)

Reads from:  signals, companies
Writes to:   leads
"""

import logging
import math
from datetime import date, datetime

from radar.config import (
    CONVERGENCE_MAX,
    CONVERGENCE_STEP,
    DECAY_FLOOR,
    FRESHNESS_PENALTY_DAYS,
    FRESHNESS_PENALTY_FACTOR,
    MIN_DISPLAY_SCORE,
    SIGNAL_DECAY_DAYS,
    SIGNAL_WEIGHTS,
)
from radar.db.database import (
    get_active_signals,
    get_all_company_ids_with_signals,
    get_ranked_leads,
    snapshot_lead_scores,
    upsert_lead,
    get_connection,
)

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 180  # ignore signals older than this

# Feedback multipliers — how much broker feedback adjusts scoring
FEEDBACK_BOOST = 1.10    # companies matching "signed" signal patterns
FEEDBACK_PENALTY = 0.92  # companies matching "not_a_fit" signal patterns


# ---------------------------------------------------------------------------
# Feedback learning
# ---------------------------------------------------------------------------

_feedback_cache: dict | None = None


def _get_feedback_patterns() -> dict[str, set[str]]:
    """Learn which signal types correlate with signed vs not_a_fit outcomes.

    Returns: {
        'boost_types': set of signal types common in signed deals,
        'penalty_types': set of signal types common in not_a_fit leads,
    }
    """
    global _feedback_cache
    if _feedback_cache is not None:
        return _feedback_cache

    with get_connection() as conn:
        # Get signal types for companies with positive outcomes
        signed_types = set()
        rows = conn.execute("""
            SELECT DISTINCT s.signal_type
            FROM signals s
            JOIN companies c ON c.id = s.company_id
            JOIN lead_feedback lf ON lf.company_name = c.name
            WHERE lf.status IN ('signed', 'deal_in_progress', 'qualified')
        """).fetchall()
        for r in rows:
            signed_types.add(r[0])

        # Get signal types only seen in not_a_fit (and not in signed)
        naf_types = set()
        rows = conn.execute("""
            SELECT DISTINCT s.signal_type
            FROM signals s
            JOIN companies c ON c.id = s.company_id
            JOIN lead_feedback lf ON lf.company_name = c.name
            WHERE lf.status = 'not_a_fit'
        """).fetchall()
        for r in rows:
            naf_types.add(r[0])

        # Only penalize types that appear in not_a_fit but NOT in signed
        penalty_only = naf_types - signed_types

    _feedback_cache = {
        "boost_types": signed_types,
        "penalty_types": penalty_only,
    }
    return _feedback_cache


def _feedback_multiplier(signal_types: set[str]) -> float:
    """Compute a feedback-based adjustment multiplier for a company's signals."""
    patterns = _get_feedback_patterns()

    if not patterns["boost_types"] and not patterns["penalty_types"]:
        return 1.0

    boost_overlap = len(signal_types & patterns["boost_types"])
    penalty_overlap = len(signal_types & patterns["penalty_types"])

    if boost_overlap > penalty_overlap:
        return FEEDBACK_BOOST
    elif penalty_overlap > boost_overlap:
        return FEEDBACK_PENALTY
    return 1.0


# ---------------------------------------------------------------------------
# Decay calculation
# ---------------------------------------------------------------------------

def _decay_factor(signal_type: str, created_at_str: str) -> float:
    """Compute the time-decay multiplier for a signal."""
    decay_days = SIGNAL_DECAY_DAYS.get(signal_type)

    # No decay configured for this signal type
    if decay_days is None:
        return 1.0

    try:
        created = datetime.fromisoformat(created_at_str[:19])
        days_old = (datetime.now() - created).days
    except (ValueError, TypeError):
        days_old = 0

    # Exponential decay: half-life = decay_window / 2
    # At day 0: 1.0, at half_life: 0.5, at decay_days: 0.25
    half_life = decay_days / 2.0
    factor = math.exp(-math.log(2) * days_old / half_life)
    return max(DECAY_FLOOR, factor)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def _freshness_days(last_signal_date: str | None) -> int | None:
    """Return the number of days since the most recent signal, or None."""
    if not last_signal_date:
        return None
    try:
        last = date.fromisoformat(last_signal_date[:10])
        return (date.today() - last).days
    except ValueError:
        return None


def score_company(company_id: int) -> tuple[float, int, str | None, int | None]:
    """Compute (score, signal_count, last_signal_date, freshness_days) for one company.

    Freshness penalty: if the most recent signal is older than FRESHNESS_PENALTY_DAYS,
    the entire score is multiplied by FRESHNESS_PENALTY_FACTOR.
    This ensures stale leads don't crowd out fresh ones in broker rankings.
    """
    signals = get_active_signals(company_id, lookback_days=LOOKBACK_DAYS)

    if not signals:
        return 0.0, 0, None, None

    total_score = 0.0
    last_date: str | None = None

    for sig in signals:
        signal_type = sig["signal_type"]
        weight      = sig["weight"]
        created_at  = sig["created_at"]

        decay        = _decay_factor(signal_type, created_at)
        contribution = weight * decay
        total_score += contribution

        logger.debug(
            "    %s  w=%d  decay=%.2f  contrib=%.2f",
            signal_type, weight, decay, contribution,
        )

        sig_date = sig["created_at"][:10] if sig["created_at"] else None
        if sig_date and (last_date is None or sig_date > last_date):
            last_date = sig_date

    # Convergence multiplier — reward companies with diverse signal types
    signal_types = {sig["signal_type"] for sig in signals}
    distinct_count = len(signal_types)
    convergence = min(CONVERGENCE_MAX, 1.0 + CONVERGENCE_STEP * (distinct_count - 1))
    if convergence > 1.0:
        pre_convergence = total_score
        total_score *= convergence
        logger.debug(
            "  CONVERGENCE  company_id=%d  %d types  %.2fx  %.2f -> %.2f",
            company_id, distinct_count, convergence, pre_convergence, total_score,
        )

    # Feedback multiplier — learn from broker outcomes
    fb_mult = _feedback_multiplier(signal_types)
    if fb_mult != 1.0:
        pre_fb = total_score
        total_score *= fb_mult
        logger.debug(
            "  FEEDBACK  company_id=%d  mult=%.2f  %.2f -> %.2f",
            company_id, fb_mult, pre_fb, total_score,
        )

    # Freshness penalty — applied after all signal contributions are summed
    # BUT exempt if all signals are LEASE_EXPIRY_KNOWN (lease signals don't go stale)
    has_only_lease = signal_types == {"LEASE_EXPIRY_KNOWN"}

    freshness = _freshness_days(last_date)
    if freshness is not None and freshness > FRESHNESS_PENALTY_DAYS and not has_only_lease:
        pre_penalty = total_score
        total_score *= FRESHNESS_PENALTY_FACTOR
        logger.debug(
            "  FRESHNESS PENALTY  company_id=%d  days=%d  %.2f → %.2f",
            company_id, freshness, pre_penalty, total_score,
        )

    return round(total_score, 4), len(signals), last_date, freshness


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run() -> int:
    """Score all companies with signals and upsert into leads.

    Returns the number of leads upserted.
    """
    global _feedback_cache
    _feedback_cache = None  # reset cache for fresh feedback data

    company_ids = get_all_company_ids_with_signals()

    if not company_ids:
        logger.info("Scorer: no signals found. Run signal detection first.")
        return 0

    logger.info("Scorer: scoring %d companies.", len(company_ids))
    upserted = 0

    for company_id in company_ids:
        score, signal_count, last_signal_date, freshness = score_company(company_id)
        logger.info(
            "  company_id=%d  score=%.2f  signals=%d  freshness=%s days",
            company_id, score, signal_count,
            freshness if freshness is not None else "—",
        )

        upsert_lead(
            company_id=company_id,
            score=score,
            signal_count=signal_count,
            last_signal_date=date.fromisoformat(last_signal_date) if last_signal_date else None,
        )
        upserted += 1

    # Snapshot scores for delta tracking
    snapshots = snapshot_lead_scores()
    logger.info("Scorer done. %d leads upserted. %d score snapshots recorded.", upserted, snapshots)
    return upserted


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    from radar.db.database import init_db
    init_db()
    run()
