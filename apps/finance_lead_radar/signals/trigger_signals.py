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
    "cfo_hire":          "CFO_HIRE",
    "controller_hire":   "CONTROLLER_HIRE",
    "finance_exec_hire": "FINANCE_EXEC_HIRE",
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
