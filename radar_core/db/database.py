"""
radar_core/db/database.py -- Shared database helpers.

Provides SQLite connection management, schema initialization, and audit
utilities. Domain-specific tables live in each app's schema_app.sql.
"""

import logging
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Generator, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

@contextmanager
def get_connection(db_path: Path) -> Generator[sqlite3.Connection, None, None]:
    """Yield a SQLite connection with Row factory and FK enforcement."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path, schema_files: list[Path]) -> None:
    """Create the database and apply schema files in order.

    Safe to call on every startup (uses CREATE IF NOT EXISTS).
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        for schema_file in schema_files:
            sql = schema_file.read_text(encoding="utf-8")
            conn.executescript(sql)
    logger.info("Database ready: %s", db_path)


# ---------------------------------------------------------------------------
# Pipeline run tracking
# ---------------------------------------------------------------------------

def start_pipeline_run(db_path: Path, stage: str) -> int:
    """Record the start of a pipeline stage. Returns the run_id."""
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO pipeline_runs (stage, status) VALUES (?, 'running')",
            (stage,),
        )
        return cur.lastrowid


def finish_pipeline_run(
    db_path: Path,
    run_id: int,
    *,
    records: int = 0,
    status: str = "success",
    detail: str | None = None,
) -> None:
    """Record the completion of a pipeline stage."""
    with get_connection(db_path) as conn:
        conn.execute(
            """UPDATE pipeline_runs
               SET status=?, records=?, detail=?, finished_at=CURRENT_TIMESTAMP
               WHERE id=?""",
            (status, records, detail, run_id),
        )


# ---------------------------------------------------------------------------
# Entity helpers (generic)
# ---------------------------------------------------------------------------

def normalize_name(name: str) -> str:
    """Normalize an entity name: strip CIK tags, suffixes, collapse whitespace, title case."""
    import re

    n = name.strip()

    # Strip SEC CIK suffixes like "(CIK 0001234567)" or "(TICKER) (CIK ...)"
    n = re.sub(r"\s*\(CIK\s+\d+\)", "", n, flags=re.IGNORECASE).strip()

    # Strip trailing ticker/exchange info in parens like "(NGTF)", "(Aray)", "(Mobx, Mobxw)"
    # but only if there's meaningful text before it
    if len(n) > 10:
        n = re.sub(r"\s*\([A-Za-z,\s]{1,20}\)\s*$", "", n).strip()

    # Strip state designators like /WY/ /DE/ /NV/
    n = re.sub(r"\s*/[A-Z]{2}/\s*", " ", n).strip()

    # Strip common suffixes
    _SUFFIX_RE = re.compile(
        r",?\s+\b(inc\.?|llc\.?|ltd\.?|l\.?p\.?|corp\.?|co\.?)\s*$",
        re.IGNORECASE,
    )
    n = n.rstrip(".,;:!?").strip()
    n = _SUFFIX_RE.sub("", n).strip()
    # Second pass for chained suffixes like "Corp Inc"
    n = _SUFFIX_RE.sub("", n).strip()
    n = n.rstrip(".,;:!?").strip()

    n = " ".join(n.split())
    if n.isupper() or n.islower():
        n = n.title()
    return n


def date_str(d: date | str | None) -> str | None:
    """Convert a date or string to ISO date string."""
    if d is None:
        return None
    return d.isoformat() if isinstance(d, date) else d
