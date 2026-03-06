"""
radar_core/resolution/entity_resolution.py -- Generic entity matching helpers.

Provides fuzzy name matching using rapidfuzz (optional dependency).
"""

import logging
import sqlite3
from typing import Optional

from radar_core.db.database import normalize_name

logger = logging.getLogger(__name__)


def fuzzy_match(
    name: str,
    conn: sqlite3.Connection,
    table: str = "companies",
    name_column: str = "name",
    threshold: float = 85.0,
) -> Optional[int]:
    """Try to match a name against existing records using rapidfuzz.

    Args:
        name: The name to match.
        conn: Active SQLite connection.
        table: Table to search in.
        name_column: Column containing entity names.
        threshold: Minimum match score (0-100).

    Returns:
        ID of best match above threshold, or None.
    """
    try:
        from rapidfuzz import fuzz, process
    except ImportError:
        return None

    rows = conn.execute(f"SELECT id, {name_column} FROM {table}").fetchall()
    if not rows:
        return None

    choices = {r["id"]: r[name_column] for r in rows}
    result = process.extractOne(
        normalize_name(name),
        choices,
        scorer=fuzz.token_sort_ratio,
        score_cutoff=threshold,
    )
    if result:
        matched_name, score, matched_id = result
        logger.debug("Fuzzy match: %r -> %r (score=%.1f)", name, matched_name, score)
        return matched_id
    return None
