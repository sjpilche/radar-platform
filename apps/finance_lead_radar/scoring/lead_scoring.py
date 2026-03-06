"""
scoring/lead_scoring.py -- Score accounts using radar_core decay utilities.

Produces an "Intent Score" per account based on signal weights with
exponential decay, convergence multiplier, and freshness penalty.
"""

import logging
from pathlib import Path

import sys
_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import (
    DB_PATH,
    SIGNAL_DECAY_DAYS,
    DECAY_FLOOR,
    CONVERGENCE_MAX,
    CONVERGENCE_STEP,
    FRESHNESS_PENALTY_DAYS,
    FRESHNESS_PENALTY_FACTOR,
)
from radar_core.db.database import get_connection
from radar_core.signals.scoring import (
    decay_factor,
    convergence_multiplier,
    apply_freshness_penalty,
)

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 180


def run() -> int:
    """Score all accounts with signals. Returns count of leads upserted."""
    with get_connection(DB_PATH) as conn:
        account_ids = [
            r[0] for r in conn.execute(
                "SELECT DISTINCT account_id FROM signals WHERE created_at >= date('now', ?)",
                (f"-{LOOKBACK_DAYS} days",),
            ).fetchall()
        ]

    if not account_ids:
        logger.info("Scorer: no signals found.")
        return 0

    logger.info("Scorer: scoring %d accounts.", len(account_ids))
    upserted = 0

    for account_id in account_ids:
        with get_connection(DB_PATH) as conn:
            signals = conn.execute(
                """SELECT signal_type, weight, created_at
                   FROM signals
                   WHERE account_id = ? AND created_at >= date('now', ?)""",
                (account_id, f"-{LOOKBACK_DAYS} days"),
            ).fetchall()

        if not signals:
            continue

        total_score = 0.0
        last_date = None
        signal_types = set()

        for sig in signals:
            df = decay_factor(
                sig["signal_type"], sig["created_at"],
                SIGNAL_DECAY_DAYS, DECAY_FLOOR,
            )
            total_score += sig["weight"] * df
            signal_types.add(sig["signal_type"])

            sig_date = sig["created_at"][:10] if sig["created_at"] else None
            if sig_date and (last_date is None or sig_date > last_date):
                last_date = sig_date

        # Convergence
        conv = convergence_multiplier(len(signal_types), CONVERGENCE_STEP, CONVERGENCE_MAX)
        total_score *= conv

        # Freshness
        total_score = apply_freshness_penalty(
            total_score, last_date, FRESHNESS_PENALTY_DAYS, FRESHNESS_PENALTY_FACTOR,
        )

        final_score = round(total_score, 4)

        with get_connection(DB_PATH) as conn:
            conn.execute(
                """INSERT INTO leads (account_id, score, signal_count, last_signal_date)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(account_id) DO UPDATE SET
                       score = excluded.score,
                       signal_count = excluded.signal_count,
                       last_signal_date = excluded.last_signal_date,
                       updated_at = CURRENT_TIMESTAMP""",
                (account_id, final_score, len(signals), last_date),
            )
        upserted += 1

    logger.info("Scorer: %d leads upserted.", upserted)
    return upserted
