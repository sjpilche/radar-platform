"""
radar_core/signals/base.py -- Generic signal fire/refresh helpers.

Provides idempotent signal insertion (one per entity + type + time bucket).
"""

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)


def fire_signal(
    db_path: Path,
    entity_id: int,
    signal_type: str,
    weight: int,
    source: str,
    detail: str | None = None,
    week_bucket: str | None = None,
    entity_id_column: str = "company_id",
) -> bool:
    """Insert a signal idempotently (one per entity + type + week).

    Args:
        db_path: Path to the SQLite database.
        entity_id: The entity (company/account) ID.
        signal_type: Signal type string.
        weight: Integer weight.
        source: Originating collector/module.
        detail: Human-readable summary.
        week_bucket: ISO week string (YYYY-WNN). Auto-computed if None.
        entity_id_column: Column name for entity FK (default "company_id").

    Returns:
        True if a new signal was inserted, False if duplicate.
    """
    if week_bucket is None:
        now = datetime.now()
        week_bucket = f"{now.year}-W{now.isocalendar()[1]:02d}"

    with get_connection(db_path) as conn:
        try:
            conn.execute(
                f"""INSERT INTO signals ({entity_id_column}, signal_type, weight, source, week_bucket, detail)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (entity_id, signal_type, weight, source, week_bucket, detail),
            )
            return True
        except sqlite3.IntegrityError:
            return False  # duplicate signal for this entity + type + week
