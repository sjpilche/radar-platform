"""
radar/db/database.py — Data access layer for the Warehouse Tenant Radar.

All database I/O goes through this module.
Other modules must never open sqlite3 connections directly.

Layer responsibilities enforced here:
  - Collectors  → write: job_listings, news_mentions
  - Processors  → write: company_events
  - Signal eng. → write: signals
  - Scorer      → write: leads
  - Dashboard   → write: leads.status / leads.notes only
"""

import logging
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Generator, Optional

from radar.config import CITY_TO_SUBMARKET, DB_PATH, SUBMARKET_TO_REGION

logger = logging.getLogger(__name__)

_SCHEMA_PATH = Path(__file__).parent / "schema.sql"


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

def init_db() -> None:
    """Create the database file and apply schema. Safe to call on every startup."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    schema = _SCHEMA_PATH.read_text(encoding="utf-8")
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(schema)
        # Migrations: add columns that may not exist in older databases
        _migrate_add_columns(conn)
    logger.info("Database ready: %s", DB_PATH)


def _migrate_add_columns(conn: sqlite3.Connection) -> None:
    """Add new columns to existing tables if they don't exist yet."""
    migrations = [
        ("leads", "market_region", "TEXT"),
        ("submarket_metrics", "market_region", "TEXT"),
        ("developments", "market_region", "TEXT"),
        ("lease_expirations", "leased_sf", "INTEGER"),
        ("lease_expirations", "confidence", "TEXT DEFAULT 'medium'"),
        ("leads", "first_seen_date", "TEXT"),
    ]
    for table, column, col_type in migrations:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
            logger.info("Migration: added %s.%s", table, column)
        except sqlite3.OperationalError:
            pass  # column already exists

    # Backfill first_seen_date for pre-existing leads (set to 60 days ago so they don't show as NEW)
    conn.execute(
        "UPDATE leads SET first_seen_date = date('now', '-60 days') WHERE first_seen_date IS NULL"
    )

    # Broker feedback table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS lead_feedback (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT    NOT NULL,
            status       TEXT    NOT NULL,
            notes        TEXT,
            created_at   TEXT    DEFAULT (date('now')),
            updated_at   TEXT    DEFAULT (date('now'))
        )
    """)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_lead_feedback_company ON lead_feedback(company_name)"
    )


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

@contextmanager
def get_connection() -> Generator[sqlite3.Connection, None, None]:
    """Yield a SQLite connection with Row factory and FK enforcement."""
    conn = sqlite3.connect(DB_PATH)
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


def _date_str(d: date | str | None) -> str | None:
    if d is None:
        return None
    return d.isoformat() if isinstance(d, date) else d


import re as _re

# Only strip clearly legal-entity suffixes with punctuation: Inc., LLC, Ltd., L.P.
# Keep "Corp", "Co", "Corporation" — they're part of too many real names.
_SUFFIX_RE = _re.compile(
    r",?\s+\b(inc\.?|llc\.?|ltd\.?|l\.?p\.?)\s*$",
    _re.IGNORECASE,
)


def _normalize_company_name(name: str) -> str:
    """Normalize company name for dedup: strip suffixes, trim whitespace, title case."""
    n = name.strip()
    # Strip trailing punctuation before suffix removal (e.g. "Mondelez International .")
    n = n.rstrip(".,;:!?").strip()
    n = _SUFFIX_RE.sub("", n).strip()
    # Collapse multiple spaces
    n = " ".join(n.split())
    # Title case, but preserve known acronyms
    if n.isupper() or n.islower():
        n = n.title()
    return n


# ---------------------------------------------------------------------------
# Layer 0: Companies
# ---------------------------------------------------------------------------

def _region_from_city(city_str: str | None) -> tuple[str | None, str | None]:
    """Try to resolve (submarket, region) from a city string like 'Joliet, IL'."""
    if not city_str:
        return None, None
    city = city_str.lower().split(",")[0].strip()
    submarket = CITY_TO_SUBMARKET.get(city)
    if submarket:
        return submarket, SUBMARKET_TO_REGION.get(submarket)
    return None, None


def upsert_company(
    name: str,
    industry: Optional[str] = None,
    hq_city: Optional[str] = None,
    website: Optional[str] = None,
) -> int:
    """Insert or update a company. Returns company id."""
    name = _normalize_company_name(name)
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO companies (name, industry, hq_city, website)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                industry = COALESCE(excluded.industry, industry),
                hq_city  = COALESCE(excluded.hq_city,  hq_city),
                website  = COALESCE(excluded.website,   website)
            RETURNING id
            """,
            (name, industry, hq_city, website),
        )
        company_id = cur.fetchone()[0]

        # Auto-tag lead market_region from HQ city if lead exists and has no region
        if hq_city:
            submarket, region = _region_from_city(hq_city)
            if region:
                conn.execute(
                    """
                    UPDATE leads
                    SET market_region    = COALESCE(market_region, ?),
                        target_submarket = COALESCE(target_submarket, ?),
                        updated_at       = CURRENT_TIMESTAMP
                    WHERE company_id = ? AND market_region IS NULL
                    """,
                    (region, submarket, company_id),
                )

        return company_id


def _fuzzy_match_company(
    name: str, conn: sqlite3.Connection, threshold: float = 85.0
) -> Optional[int]:
    """Try to match name against existing companies using rapidfuzz.

    Returns company_id of best match above threshold, or None.
    Gracefully returns None if rapidfuzz is not installed.
    """
    try:
        from rapidfuzz import fuzz, process
    except ImportError:
        return None

    rows = conn.execute("SELECT id, name FROM companies").fetchall()
    if not rows:
        return None

    choices = {row["id"]: row["name"] for row in rows}
    result = process.extractOne(
        name,
        choices,
        scorer=fuzz.token_sort_ratio,
        score_cutoff=threshold,
    )
    if result:
        matched_name, score, company_id = result
        logger.debug("Fuzzy match: '%s' -> '%s' (score=%.1f, id=%d)",
                      name, matched_name, score, company_id)
        return company_id
    return None


def get_or_create_company(name: str) -> int:
    """Look up a company by name (exact then fuzzy), creating a bare record if not found."""
    name = _normalize_company_name(name)
    with get_connection() as conn:
        # Exact match
        row = conn.execute(
            "SELECT id FROM companies WHERE name = ?", (name,)
        ).fetchone()
        if row:
            return row[0]

        # Fuzzy fallback
        fuzzy_id = _fuzzy_match_company(name, conn)
        if fuzzy_id is not None:
            return fuzzy_id

    return upsert_company(name)


def list_companies() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM companies ORDER BY name"
        ).fetchall()


# ---------------------------------------------------------------------------
# Layer 0b: Daily Job Posting Rollups (for surge detection)
# ---------------------------------------------------------------------------

def upsert_daily_rollup(
    company_id: int,
    post_date: date,
    count: int,
    wh_count: int = 0,
    mgr_count: int = 0,
    exec_count: int = 0,
) -> None:
    """Insert or update a job_posting_daily row."""
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO job_posting_daily (company_id, post_date, count, wh_count, mgr_count, exec_count)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, post_date) DO UPDATE SET
                count      = excluded.count,
                wh_count   = excluded.wh_count,
                mgr_count  = excluded.mgr_count,
                exec_count = excluded.exec_count
            """,
            (company_id, _date_str(post_date), count, wh_count, mgr_count, exec_count),
        )


def get_daily_rollups(company_id: int, lookback_days: int = 120) -> list[sqlite3.Row]:
    """Return daily rollup rows for a company, ordered by post_date DESC."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT company_id, post_date, count, wh_count, mgr_count, exec_count
            FROM job_posting_daily
            WHERE company_id = ?
              AND post_date >= DATE('now', ?)
            ORDER BY post_date DESC
            """,
            (company_id, f"-{lookback_days} days"),
        ).fetchall()


def get_all_company_ids_with_rollups() -> list[int]:
    """Return distinct company_ids that have at least one job_posting_daily row."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT company_id FROM job_posting_daily"
        ).fetchall()
        return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Layer 1: Raw data — job_listings
# ---------------------------------------------------------------------------

def insert_job_listing(
    company_name: str,
    job_title: str,
    source: str,
    location: Optional[str] = None,
    url: Optional[str] = None,
    date_posted: Optional[date] = None,
) -> Optional[int]:
    """Insert a raw job listing. Skips duplicates by URL. Returns new id or None."""
    with get_connection() as conn:
        if url:
            if conn.execute(
                "SELECT id FROM job_listings WHERE url=?", (url,)
            ).fetchone():
                return None
        cur = conn.execute(
            """
            INSERT INTO job_listings (company_name, job_title, location, source, url, date_posted)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_name, job_title, location, source, url, _date_str(date_posted)),
        )
        return cur.lastrowid


def get_unprocessed_job_listings() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM job_listings WHERE processed=FALSE ORDER BY collected_at"
        ).fetchall()


def mark_job_listing_processed(listing_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE job_listings SET processed=TRUE WHERE id=?", (listing_id,)
        )


# ---------------------------------------------------------------------------
# Layer 1: Raw data — news_mentions
# ---------------------------------------------------------------------------

def insert_news_mention(
    company_name: str,
    headline: str,
    source: str,
    url: Optional[str] = None,
    published_date: Optional[date] = None,
) -> Optional[int]:
    """Insert a raw news mention. Skips duplicates by URL. Returns new id or None."""
    with get_connection() as conn:
        if url:
            if conn.execute(
                "SELECT id FROM news_mentions WHERE url=?", (url,)
            ).fetchone():
                return None
        cur = conn.execute(
            """
            INSERT INTO news_mentions (company_name, headline, source, url, published_date)
            VALUES (?, ?, ?, ?, ?)
            """,
            (company_name, headline, source, url, _date_str(published_date)),
        )
        return cur.lastrowid


def get_unprocessed_news_mentions() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM news_mentions WHERE processed=FALSE ORDER BY collected_at"
        ).fetchall()


def mark_news_mention_processed(mention_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE news_mentions SET processed=TRUE WHERE id=?", (mention_id,)
        )


# ---------------------------------------------------------------------------
# Layer 2: Company events
# ---------------------------------------------------------------------------

def insert_company_event(
    company_id: int,
    event_type: str,
    source_table: str,
    source_id: int,
    occurred_at: date,
    detail: Optional[str] = None,
) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO company_events
                (company_id, event_type, source_table, source_id, occurred_at, detail)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_id, event_type, source_table, source_id,
             _date_str(occurred_at), detail),
        )
        return cur.lastrowid


def get_events_for_company(
    company_id: int,
    event_type: Optional[str] = None,
    since_date: Optional[date] = None,
) -> list[sqlite3.Row]:
    with get_connection() as conn:
        query = "SELECT * FROM company_events WHERE company_id=?"
        params: list = [company_id]
        if event_type:
            query += " AND event_type=?"
            params.append(event_type)
        if since_date:
            query += " AND occurred_at >= ?"
            params.append(_date_str(since_date))
        query += " ORDER BY occurred_at DESC"
        return conn.execute(query, params).fetchall()


def count_events_in_window(
    company_id: int,
    event_type: str,
    window_days: int,
) -> int:
    """Count events of a type within the last N days. Used by signal detectors."""
    window_days = abs(window_days)
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) FROM company_events
            WHERE company_id=?
              AND event_type=?
              AND occurred_at >= DATE('now', ? || ' days')
            """,
            (company_id, event_type, f"-{window_days}"),
        ).fetchone()
        return row[0] if row else 0


# ---------------------------------------------------------------------------
# Layer 3: Signals
# ---------------------------------------------------------------------------

def upsert_signal(
    company_id: int,
    signal_type: str,
    weight: int,
    source: str,
    week_bucket: Optional[str] = None,
    detail: Optional[str] = None,
) -> Optional[int]:
    """Insert a signal. Silently skips if (company_id, signal_type, week_bucket) exists.

    week_bucket defaults to current ISO week (YYYY-WW) to enforce one-per-week dedup.
    Returns new id, or None if skipped.
    """
    if week_bucket is None:
        week_bucket = datetime.now().strftime("%Y-%W")

    with get_connection() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO signals (company_id, signal_type, weight, source, week_bucket, detail)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (company_id, signal_type, weight, source, week_bucket, detail),
            )
            return cur.lastrowid
        except sqlite3.IntegrityError:
            # UNIQUE(company_id, signal_type, week_bucket) violated — normal skip
            return None


def get_active_signals(
    company_id: int,
    lookback_days: int = 180,
) -> list[sqlite3.Row]:
    """Return signals for a company within the lookback window."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT * FROM signals
            WHERE company_id=?
              AND created_at >= DATE('now', ? || ' days')
            ORDER BY created_at DESC
            """,
            (company_id, f"-{lookback_days}"),
        ).fetchall()


def get_all_company_ids_with_signals() -> list[int]:
    """Return distinct company_ids that have at least one signal."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT company_id FROM signals"
        ).fetchall()
        return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Layer 4: Leads
# ---------------------------------------------------------------------------

def upsert_lead(
    company_id: int,
    score: float,
    signal_count: int,
    last_signal_date: Optional[date] = None,
    timeline: Optional[str] = None,
    target_submarket: Optional[str] = None,
    estimated_sf: Optional[int] = None,
    intelligence_summary: Optional[str] = None,
    talking_points: Optional[str] = None,
    confidence_tier: Optional[str] = None,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO leads
                (company_id, score, signal_count, last_signal_date,
                 timeline, target_submarket, estimated_sf,
                 intelligence_summary, talking_points, confidence_tier,
                 first_seen_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, date('now'))
            ON CONFLICT(company_id) DO UPDATE SET
                score                = excluded.score,
                signal_count         = excluded.signal_count,
                last_signal_date     = excluded.last_signal_date,
                timeline             = COALESCE(excluded.timeline,             timeline),
                target_submarket     = COALESCE(excluded.target_submarket,     target_submarket),
                estimated_sf         = COALESCE(excluded.estimated_sf,         estimated_sf),
                intelligence_summary = COALESCE(excluded.intelligence_summary, intelligence_summary),
                talking_points       = COALESCE(excluded.talking_points,       talking_points),
                confidence_tier      = COALESCE(excluded.confidence_tier,      confidence_tier),
                updated_at           = CURRENT_TIMESTAMP
            """,
            (company_id, round(score, 4), signal_count,
             _date_str(last_signal_date), timeline, target_submarket,
             estimated_sf, intelligence_summary, talking_points, confidence_tier),
        )


def get_ranked_leads(
    min_score: float = 0.0,
    limit: int = 100,
) -> list[sqlite3.Row]:
    """Return leads joined with company info, ordered by score descending."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT
                l.*,
                c.name     AS company_name,
                c.industry,
                c.hq_city,
                c.website
            FROM leads l
            JOIN companies c ON c.id = l.company_id
            WHERE l.score >= ?
            ORDER BY l.score DESC
            LIMIT ?
            """,
            (min_score, limit),
        ).fetchall()


def snapshot_lead_scores() -> int:
    """Record current scores for all leads into lead_score_history.

    Called after scoring runs. Inserts one row per lead per day.
    Returns the number of snapshots recorded.
    """
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO lead_score_history (company_id, score, signal_count, snapshot_date)
            SELECT company_id, score, signal_count, DATE('now')
            FROM leads
            WHERE score > 0
            """
        )
        return cur.rowcount


def get_lead_score_delta(company_id: int, days_back: int = 7) -> float | None:
    """Return score change for a lead over the last N days.

    Returns delta (current - previous), or None if no prior snapshot.
    """
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT score FROM lead_score_history
            WHERE company_id = ?
              AND snapshot_date <= DATE('now', ? || ' days')
            ORDER BY snapshot_date DESC
            LIMIT 1
            """,
            (company_id, f"-{days_back}"),
        ).fetchone()
        if not row:
            return None
        current = conn.execute(
            "SELECT score FROM leads WHERE company_id = ?",
            (company_id,),
        ).fetchone()
        if not current:
            return None
        return round(current[0] - row[0], 2)


def get_all_score_deltas(days_back: int = 7) -> dict[int, float]:
    """Return {company_id: score_delta} for all leads with prior snapshots."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT h.company_id, l.score - h.score AS delta
            FROM (
                SELECT company_id, score,
                       ROW_NUMBER() OVER (PARTITION BY company_id ORDER BY snapshot_date DESC) AS rn
                FROM lead_score_history
                WHERE snapshot_date <= DATE('now', ? || ' days')
            ) h
            JOIN leads l ON l.company_id = h.company_id
            WHERE h.rn = 1
            """,
            (f"-{days_back}",),
        ).fetchall()
        return {r[0]: round(r[1], 2) for r in rows}


def update_lead_status(
    company_id: int,
    status: str,
    notes: Optional[str] = None,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE leads
            SET status     = ?,
                notes      = COALESCE(?, notes),
                updated_at = CURRENT_TIMESTAMP
            WHERE company_id = ?
            """,
            (status, notes, company_id),
        )


# ---------------------------------------------------------------------------
# Layer 5: Market Intelligence
# ---------------------------------------------------------------------------

def insert_market_report(
    quarter: str,
    publisher: str = "Cushman & Wakefield",
    report_date: Optional[date] = None,
    source_file: Optional[str] = None,
) -> int:
    """Insert or update a market report. Returns report id."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO market_reports (quarter, publisher, report_date, source_file)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(quarter, publisher) DO UPDATE SET
                report_date  = COALESCE(excluded.report_date,  report_date),
                source_file  = COALESCE(excluded.source_file,  source_file),
                uploaded_at  = CURRENT_TIMESTAMP
            RETURNING id
            """,
            (quarter, publisher, _date_str(report_date), source_file),
        )
        return cur.fetchone()[0]


def upsert_submarket_metrics(
    report_id: int,
    submarket: str,
    total_inventory_msf: Optional[float] = None,
    vacancy_rate_pct: Optional[float] = None,
    direct_vacancy_pct: Optional[float] = None,
    net_absorption_msf: Optional[float] = None,
    asking_rent_psf: Optional[float] = None,
    under_construction_msf: Optional[float] = None,
    deliveries_msf: Optional[float] = None,
    rent_growth_yoy_pct: Optional[float] = None,
) -> int:
    """Insert or update metrics for one submarket within a report."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO submarket_metrics
                (report_id, submarket, total_inventory_msf, vacancy_rate_pct,
                 direct_vacancy_pct, net_absorption_msf, asking_rent_psf,
                 under_construction_msf, deliveries_msf, rent_growth_yoy_pct)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(report_id, submarket) DO UPDATE SET
                total_inventory_msf    = COALESCE(excluded.total_inventory_msf,    total_inventory_msf),
                vacancy_rate_pct       = COALESCE(excluded.vacancy_rate_pct,       vacancy_rate_pct),
                direct_vacancy_pct     = COALESCE(excluded.direct_vacancy_pct,     direct_vacancy_pct),
                net_absorption_msf     = COALESCE(excluded.net_absorption_msf,     net_absorption_msf),
                asking_rent_psf        = COALESCE(excluded.asking_rent_psf,        asking_rent_psf),
                under_construction_msf = COALESCE(excluded.under_construction_msf, under_construction_msf),
                deliveries_msf         = COALESCE(excluded.deliveries_msf,         deliveries_msf),
                rent_growth_yoy_pct    = COALESCE(excluded.rent_growth_yoy_pct,    rent_growth_yoy_pct)
            RETURNING id
            """,
            (report_id, submarket, total_inventory_msf, vacancy_rate_pct,
             direct_vacancy_pct, net_absorption_msf, asking_rent_psf,
             under_construction_msf, deliveries_msf, rent_growth_yoy_pct),
        )
        return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# Layer 6: Lease Expirations
# ---------------------------------------------------------------------------

def insert_lease_audit(
    company_id: int,
    action: str,
    lease_id: Optional[int] = None,
    field_changed: Optional[str] = None,
    old_value: Optional[str] = None,
    new_value: Optional[str] = None,
    actor: str = "system",
    *,
    conn: Optional["sqlite3.Connection"] = None,
) -> int:
    """Record an audit entry for a lease operation.

    If a connection is supplied the INSERT runs inside that transaction;
    otherwise a new connection is opened.
    """
    params = (lease_id, company_id, action, field_changed,
              old_value, new_value, actor)
    sql = """
        INSERT INTO lease_audit_log
            (lease_id, company_id, action, field_changed,
             old_value, new_value, actor)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    if conn is not None:
        cur = conn.execute(sql, params)
        return cur.lastrowid
    with get_connection() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


# ---------------------------------------------------------------------------
# Lease Import Run Tracking
# ---------------------------------------------------------------------------

def create_import_run(
    filename: Optional[str] = None,
    source: str = "csv_import",
    notes: Optional[str] = None,
) -> int:
    """Start a new lease import run. Returns run_id."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO lease_import_runs (filename, source, notes)
            VALUES (?, ?, ?)
            """,
            (filename, source, notes),
        )
        return cur.lastrowid


def finish_import_run(
    run_id: int,
    rows_total: int,
    rows_inserted: int,
    rows_updated: int,
    rows_failed: int,
) -> None:
    """Finalize an import run with stats."""
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE lease_import_runs
            SET rows_total = ?, rows_inserted = ?, rows_updated = ?,
                rows_failed = ?, finished_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (rows_total, rows_inserted, rows_updated, rows_failed, run_id),
        )


def log_import_error(
    run_id: int,
    row_number: int,
    error_message: str,
    raw_row_json: Optional[str] = None,
) -> int:
    """Log a per-row error for an import run. Returns error_id."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO lease_import_errors (run_id, row_number, raw_row_json, error_message)
            VALUES (?, ?, ?, ?)
            """,
            (run_id, row_number, raw_row_json, error_message),
        )
        return cur.lastrowid


def upsert_lease_expiration(
    company_id: int,
    building_address: str,
    lease_end: date,
    building_name: Optional[str] = None,
    square_feet: Optional[int] = None,
    leased_sf: Optional[int] = None,
    submarket: Optional[str] = None,
    lease_start: Optional[date] = None,
    landlord: Optional[str] = None,
    source: str = "manual",
    confidence: str = "medium",
    notes: Optional[str] = None,
) -> int:
    """Insert or update a lease expiration. Returns lease id.

    Auto-fills submarket from address when not provided.
    Writes an audit trail entry on every create/update.
    """
    # Auto-map submarket from address if not supplied
    if submarket is None:
        from radar.parsers.submarket_mapper import map_address_to_submarket
        submarket = map_address_to_submarket(building_address)

    with get_connection() as conn:
        # Check if this is an update (for audit trail)
        existing = conn.execute(
            "SELECT id, lease_end, square_feet, submarket FROM lease_expirations "
            "WHERE company_id = ? AND building_address = ?",
            (company_id, building_address),
        ).fetchone()

        cur = conn.execute(
            """
            INSERT INTO lease_expirations
                (company_id, building_name, building_address, square_feet, leased_sf,
                 submarket, lease_start, lease_end, landlord, source, confidence, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, building_address) DO UPDATE SET
                building_name = COALESCE(excluded.building_name, building_name),
                square_feet   = COALESCE(excluded.square_feet,   square_feet),
                leased_sf     = COALESCE(excluded.leased_sf,     leased_sf),
                submarket     = COALESCE(excluded.submarket,     submarket),
                lease_start   = COALESCE(excluded.lease_start,   lease_start),
                lease_end     = excluded.lease_end,
                landlord      = COALESCE(excluded.landlord,      landlord),
                source        = excluded.source,
                confidence    = COALESCE(excluded.confidence,    confidence),
                notes         = COALESCE(excluded.notes,         notes),
                updated_at    = CURRENT_TIMESTAMP
            RETURNING id
            """,
            (company_id, building_name, building_address, square_feet, leased_sf,
             submarket, _date_str(lease_start), _date_str(lease_end),
             landlord, source, confidence, notes),
        )
        lease_id = cur.fetchone()[0]

        # Audit trail
        actor = "csv_import" if source == "csv_import" else ("manual" if source == "manual" else "system")
        if existing:
            insert_lease_audit(company_id, "updated", lease_id=lease_id,
                               field_changed="lease_end",
                               old_value=str(existing["lease_end"]),
                               new_value=_date_str(lease_end),
                               actor=actor, conn=conn)
        else:
            insert_lease_audit(company_id, "created", lease_id=lease_id,
                               new_value=f"{building_address} expires {_date_str(lease_end)}",
                               actor=actor, conn=conn)

        return lease_id


def fire_lease_signal(
    company_id: int,
    building_name: Optional[str],
    square_feet: Optional[int],
    lease_end: date,
    submarket: Optional[str],
) -> Optional[int]:
    """Fire LEASE_EXPIRY_KNOWN signal if lease expires within 24 months.

    Also enriches the lead's estimated_sf, timeline, and target_submarket.
    Returns signal id or None if not within window.
    """
    from radar.config import LEASE_EXPIRY_WEIGHTS

    if isinstance(lease_end, str):
        lease_end = date.fromisoformat(lease_end[:10])

    days_to_expiry = (lease_end - date.today()).days
    months_to_expiry = days_to_expiry / 30.0

    if months_to_expiry > 24 or days_to_expiry < 0:
        return None

    # Build detail string
    parts = []
    if building_name:
        parts.append(building_name)
    if square_feet:
        parts.append(f"{square_feet:,} SF")
    parts.append(f"expires {lease_end.isoformat()}")
    detail = " — ".join(parts)

    # Tiered weight based on urgency band (spec: 0-6=80, 6-12=60, 12-24=40)
    if months_to_expiry <= 6:
        timeline = "0-6 months"
        weight = LEASE_EXPIRY_WEIGHTS["0-6"]
    elif months_to_expiry <= 12:
        timeline = "6-12 months"
        weight = LEASE_EXPIRY_WEIGHTS["6-12"]
    else:
        timeline = "12-24 months"
        weight = LEASE_EXPIRY_WEIGHTS["12-24"]

    with get_connection() as conn:
        # Delete old lease signal
        conn.execute(
            "DELETE FROM signals WHERE company_id = ? AND signal_type = 'LEASE_EXPIRY_KNOWN' AND source = 'lease_radar'",
            (company_id,),
        )

        # Insert new signal with tiered weight
        try:
            cur = conn.execute(
                """
                INSERT INTO signals (company_id, signal_type, weight, source, week_bucket, detail)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (company_id, "LEASE_EXPIRY_KNOWN", weight,
                 "lease_radar", f"LEASE-{company_id}", detail),
            )
            sig_id = cur.lastrowid
        except sqlite3.IntegrityError:
            sig_id = None

        # Update lead
        conn.execute(
            """
            UPDATE leads
            SET estimated_sf     = COALESCE(?, estimated_sf),
                timeline         = ?,
                target_submarket = COALESCE(?, target_submarket),
                updated_at       = CURRENT_TIMESTAMP
            WHERE company_id = ?
            """,
            (square_feet, timeline, submarket, company_id),
        )

        # Audit trail for signal firing
        if sig_id is not None:
            insert_lease_audit(
                company_id, "signal_fired",
                new_value=f"{timeline} — {detail}",
                actor="pipeline", conn=conn,
            )

    return sig_id


# ---------------------------------------------------------------------------
# Layer 7: Industrial Developments
# ---------------------------------------------------------------------------

def upsert_development(
    project_name: str,
    municipality: str,
    status: str = "filed",
    developer: Optional[str] = None,
    address: Optional[str] = None,
    submarket: Optional[str] = None,
    square_feet: Optional[int] = None,
    building_type: str = "spec",
    expected_delivery: Optional[date] = None,
    actual_delivery: Optional[date] = None,
    permit_number: Optional[str] = None,
    zoning_case: Optional[str] = None,
    stories: Optional[int] = 1,
    clear_height_ft: Optional[int] = None,
    dock_doors: Optional[int] = None,
    trailer_parking: Optional[int] = None,
    source: str = "manual",
    source_url: Optional[str] = None,
    notes: Optional[str] = None,
) -> int:
    """Insert or update a development project. Returns development id."""
    addr = address or f"{project_name}, {municipality}"
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO developments
                (project_name, developer, municipality, address, submarket,
                 square_feet, building_type, status, expected_delivery,
                 actual_delivery, permit_number, zoning_case, stories,
                 clear_height_ft, dock_doors, trailer_parking,
                 source, source_url, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(municipality, address) DO UPDATE SET
                project_name      = excluded.project_name,
                developer         = COALESCE(excluded.developer,         developer),
                submarket         = COALESCE(excluded.submarket,         submarket),
                square_feet       = COALESCE(excluded.square_feet,       square_feet),
                building_type     = excluded.building_type,
                status            = excluded.status,
                expected_delivery = COALESCE(excluded.expected_delivery,  expected_delivery),
                actual_delivery   = COALESCE(excluded.actual_delivery,    actual_delivery),
                permit_number     = COALESCE(excluded.permit_number,     permit_number),
                zoning_case       = COALESCE(excluded.zoning_case,       zoning_case),
                stories           = COALESCE(excluded.stories,           stories),
                clear_height_ft   = COALESCE(excluded.clear_height_ft,   clear_height_ft),
                dock_doors        = COALESCE(excluded.dock_doors,        dock_doors),
                trailer_parking   = COALESCE(excluded.trailer_parking,   trailer_parking),
                source            = excluded.source,
                source_url        = COALESCE(excluded.source_url,        source_url),
                notes             = COALESCE(excluded.notes,             notes),
                updated_at        = CURRENT_TIMESTAMP
            RETURNING id
            """,
            (project_name, developer, municipality, addr, submarket,
             square_feet, building_type, status,
             _date_str(expected_delivery), _date_str(actual_delivery),
             permit_number, zoning_case, stories,
             clear_height_ft, dock_doors, trailer_parking,
             source, source_url, notes),
        )
        return cur.fetchone()[0]


def update_development_status(dev_id: int, status: str, notes: Optional[str] = None) -> None:
    """Update a development's status."""
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE developments
            SET status     = ?,
                notes      = COALESCE(?, notes),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (status, notes, dev_id),
        )


# ---------------------------------------------------------------------------
# Pipeline run logging
# ---------------------------------------------------------------------------

def start_pipeline_run(stage: str) -> int:
    """Log the start of a pipeline stage. Returns run_id."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO pipeline_runs (stage, status) VALUES (?, 'running')",
            (stage,),
        )
        return cur.lastrowid


def finish_pipeline_run(run_id: int, records: int = 0, status: str = "success", detail: str | None = None) -> None:
    """Mark a pipeline run as complete."""
    with get_connection() as conn:
        conn.execute(
            """UPDATE pipeline_runs
               SET status = ?, records = ?, detail = ?, finished_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (status, records, detail, run_id),
        )


def get_last_pipeline_runs(limit: int = 20) -> list[dict]:
    """Return most recent pipeline runs."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM pipeline_runs ORDER BY started_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Layer 10: CRM-Lite (contacts, activities, follow-ups)
# ---------------------------------------------------------------------------

def upsert_contact(
    company_id: int,
    name: str,
    title: Optional[str] = None,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    is_primary: bool = False,
    notes: Optional[str] = None,
) -> int:
    """Insert or update a contact. Returns contact id."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO contacts (company_id, name, title, phone, email, is_primary, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (company_id, name, title, phone, email, is_primary, notes),
        )
        contact_id = cur.lastrowid

        # If marking as primary, unset other primary contacts for this company
        if is_primary:
            conn.execute(
                "UPDATE contacts SET is_primary = FALSE WHERE company_id = ? AND id != ?",
                (company_id, contact_id),
            )
    return contact_id


def update_contact(
    contact_id: int,
    name: Optional[str] = None,
    title: Optional[str] = None,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    is_primary: Optional[bool] = None,
    notes: Optional[str] = None,
) -> None:
    """Update an existing contact."""
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE contacts SET
                name       = COALESCE(?, name),
                title      = COALESCE(?, title),
                phone      = COALESCE(?, phone),
                email      = COALESCE(?, email),
                is_primary = COALESCE(?, is_primary),
                notes      = COALESCE(?, notes),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (name, title, phone, email, is_primary, notes, contact_id),
        )
        if is_primary:
            # Get company_id for this contact
            row = conn.execute("SELECT company_id FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE contacts SET is_primary = FALSE WHERE company_id = ? AND id != ?",
                    (row["company_id"], contact_id),
                )


def delete_contact(contact_id: int) -> None:
    """Delete a contact."""
    with get_connection() as conn:
        conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))


def insert_activity(
    company_id: int,
    activity_type: str,
    subject: str,
    detail: Optional[str] = None,
    outcome: Optional[str] = None,
    contact_id: Optional[int] = None,
    activity_date: Optional[str] = None,
) -> int:
    """Log a CRM activity. Returns activity id."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO activities (company_id, contact_id, activity_type, subject, detail, outcome, activity_date)
            VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
            """,
            (company_id, contact_id, activity_type, subject, detail, outcome, activity_date),
        )
        return cur.lastrowid


def insert_follow_up(
    company_id: int,
    due_date: date | str,
    action: str,
    priority: str = "normal",
    contact_id: Optional[int] = None,
    notes: Optional[str] = None,
) -> int:
    """Create a follow-up reminder. Returns follow_up id."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO follow_ups (company_id, contact_id, due_date, action, priority, notes)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_id, contact_id, _date_str(due_date), action, priority, notes),
        )
        return cur.lastrowid


def complete_follow_up(follow_up_id: int) -> None:
    """Mark a follow-up as completed."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE follow_ups SET completed = TRUE, completed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (follow_up_id,),
        )


def delete_follow_up(follow_up_id: int) -> None:
    """Delete a follow-up."""
    with get_connection() as conn:
        conn.execute("DELETE FROM follow_ups WHERE id = ?", (follow_up_id,))


# ---------------------------------------------------------------------------
# Broker feedback
# ---------------------------------------------------------------------------

# Valid feedback statuses
FEEDBACK_STATUSES = ("contacted", "qualified", "not_a_fit", "deal_in_progress", "signed")


def upsert_lead_feedback(
    company_name: str,
    status: str,
    notes: Optional[str] = None,
) -> None:
    """Insert or update broker feedback for a lead by company name."""
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO lead_feedback (company_name, status, notes, updated_at)
            VALUES (?, ?, ?, date('now'))
            ON CONFLICT(company_name) DO UPDATE SET
                status     = excluded.status,
                notes      = COALESCE(excluded.notes, notes),
                updated_at = date('now')
            """,
            (company_name, status, notes),
        )


def get_lead_feedback(company_name: str) -> dict | None:
    """Return the feedback record for a company, or None if no feedback yet."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT company_name, status, notes, created_at, updated_at FROM lead_feedback WHERE company_name = ?",
            (company_name,),
        ).fetchone()
    return dict(row) if row else None


def get_all_lead_feedback() -> dict[str, dict]:
    """Return {company_name: feedback_dict} for all companies with feedback."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT company_name, status, notes, created_at, updated_at FROM lead_feedback"
        ).fetchall()
    return {r["company_name"]: dict(r) for r in rows}


# ---------------------------------------------------------------------------
# Dev: seed sample data
# ---------------------------------------------------------------------------

def seed_sample_data() -> None:
    """Populate the DB with enough data to test the full pipeline locally."""
    from datetime import timedelta

    today = date.today()

    companies = [
        {"name": "Midwest Cold Chain Co.",  "industry": "Food & Beverage Logistics",  "hq_city": "Chicago, IL",  "website": "midwestcoldchain.com"},
        {"name": "UrbanBox Fulfillment",    "industry": "E-Commerce Fulfillment",     "hq_city": "Naperville, IL","website": "urbanboxfulfillment.com"},
        {"name": "SteelPath Distribution",  "industry": "Industrial Distribution",    "hq_city": "Joliet, IL",   "website": "steelpathdist.com"},
    ]

    company_ids: dict[str, int] = {}
    for co in companies:
        cid = upsert_company(**co)
        company_ids[co["name"]] = cid
        logger.info("Company '%s' → id=%d", co["name"], cid)

    # Raw job listings
    jobs = [
        ("Midwest Cold Chain Co.", "Warehouse Associate",         "Chicago, IL",   "indeed",  today - timedelta(days=5)),
        ("Midwest Cold Chain Co.", "Forklift Operator",           "Chicago, IL",   "indeed",  today - timedelta(days=5)),
        ("Midwest Cold Chain Co.", "Shipping & Receiving Clerk",  "Chicago, IL",   "indeed",  today - timedelta(days=6)),
        ("Midwest Cold Chain Co.", "Director of Logistics",       "Chicago, IL",   "indeed",  today - timedelta(days=8)),
        ("UrbanBox Fulfillment",   "Logistics Manager",           "Naperville, IL","indeed",  today - timedelta(days=3)),
        ("UrbanBox Fulfillment",   "Warehouse Picker",            "Chicago, IL",   "indeed",  today - timedelta(days=7)),
    ]
    for company_name, title, location, source, posted in jobs:
        jid = insert_job_listing(
            company_name=company_name,
            job_title=title,
            location=location,
            source=source,
            date_posted=posted,
        )
        if jid:
            logger.info("  Job listing id=%d  %s @ %s", jid, title, company_name)

    # Raw news mentions
    news = [
        ("Midwest Cold Chain Co.", "Midwest Cold Chain eyes Chicago-area distribution expansion", "chicago_biz_journal", today - timedelta(days=10)),
        ("Midwest Cold Chain Co.", "Midwest Cold Chain raises $18M Series B",                    "techcrunch",          today - timedelta(days=20)),
        ("SteelPath Distribution", "SteelPath plans new Illinois logistics hub",                  "supply_chain_dive",   today - timedelta(days=2)),
        ("SteelPath Distribution", "Lease at 1400 Touhy Ave expires Q3 2026",                    "internal",            today - timedelta(days=1)),
        ("UrbanBox Fulfillment",   "UrbanBox expands fulfillment network into Midwest",           "dc_velocity",         today - timedelta(days=4)),
    ]
    for company_name, headline, source, pub_date in news:
        nid = insert_news_mention(
            company_name=company_name,
            headline=headline,
            source=source,
            published_date=pub_date,
        )
        if nid:
            logger.info("  News mention id=%d  %s", nid, headline[:60])

    # Lease expirations (seed data for Lease Radar)
    lease_data = [
        {
            "company": "Midwest Cold Chain Co.",
            "building_name": "ColdStar Logistics Center",
            "building_address": "2800 S Mannheim Rd, Des Plaines, IL 60018",
            "square_feet": 185000,
            "submarket": "O'Hare",
            "lease_end": today + timedelta(days=120),   # ~4 months — Critical
            "landlord": "Prologis",
            "source": "manual",
        },
        {
            "company": "UrbanBox Fulfillment",
            "building_name": "DuPage Commerce Park Bldg 3",
            "building_address": "1250 Warrenville Rd, Lisle, IL 60532",
            "square_feet": 95000,
            "submarket": "DuPage",
            "lease_end": today + timedelta(days=300),   # ~10 months — Active
            "landlord": "Duke Realty",
            "source": "manual",
        },
        {
            "company": "SteelPath Distribution",
            "building_name": "Joliet Logistics Hub",
            "building_address": "3100 Channahon Rd, Joliet, IL 60436",
            "square_feet": 240000,
            "submarket": "I-80 Corridor",
            "lease_end": today + timedelta(days=480),   # ~16 months — Approaching
            "landlord": "CenterPoint Properties",
            "source": "manual",
        },
    ]
    for lease in lease_data:
        cid = company_ids[lease["company"]]
        lid = upsert_lease_expiration(
            company_id=cid,
            building_name=lease["building_name"],
            building_address=lease["building_address"],
            square_feet=lease["square_feet"],
            submarket=lease["submarket"],
            lease_end=lease["lease_end"],
            landlord=lease["landlord"],
            source=lease["source"],
        )
        if lid:
            logger.info("  Lease id=%d  %s @ %s (expires %s)",
                        lid, lease["company"], lease["building_address"],
                        lease["lease_end"])
            # Fire signal for each lease
            fire_lease_signal(
                company_id=cid,
                building_name=lease["building_name"],
                square_feet=lease["square_feet"],
                lease_end=lease["lease_end"],
                submarket=lease["submarket"],
            )

    # Industrial developments (seed data for Development Pipeline Tracker)
    developments = [
        {
            "project_name": "NorthPoint Elwood Logistics Park",
            "developer": "NorthPoint Development",
            "municipality": "Elwood",
            "address": "2600 Manhattan Rd, Elwood, IL 60421",
            "submarket": "I-80 Corridor",
            "square_feet": 1_100_000,
            "building_type": "spec",
            "status": "under_construction",
            "expected_delivery": today + timedelta(days=90),
            "clear_height_ft": 40,
            "dock_doors": 185,
            "trailer_parking": 320,
            "source": "manual",
            "notes": "Phase II of master-planned logistics campus. Pad-ready.",
        },
        {
            "project_name": "Bolingbrook Commerce Center",
            "developer": "Hillwood",
            "municipality": "Bolingbrook",
            "address": "500 Crossroads Pkwy, Bolingbrook, IL 60440",
            "submarket": "I-55 Corridor",
            "square_feet": 420_000,
            "building_type": "spec",
            "status": "under_construction",
            "expected_delivery": today + timedelta(days=150),
            "clear_height_ft": 36,
            "dock_doors": 72,
            "trailer_parking": 120,
            "source": "manual",
            "notes": "Cross-dock capable. LEED Silver target.",
        },
        {
            "project_name": "Romeoville Distribution Hub",
            "developer": "CenterPoint Properties",
            "municipality": "Romeoville",
            "address": "700 Airport Rd, Romeoville, IL 60446",
            "submarket": "I-55 Corridor",
            "square_feet": 310_000,
            "building_type": "spec",
            "status": "approved",
            "expected_delivery": today + timedelta(days=270),
            "clear_height_ft": 36,
            "dock_doors": 52,
            "trailer_parking": 90,
            "source": "zoning_board",
            "zoning_case": "ZB-2025-0847",
            "notes": "Zoning approved Jan 2026. Site grading underway.",
        },
        {
            "project_name": "O'Hare Industrial Redevelopment",
            "developer": "Prologis",
            "municipality": "Elk Grove Village",
            "address": "1200 Busse Rd, Elk Grove Village, IL 60007",
            "submarket": "O'Hare",
            "square_feet": 185_000,
            "building_type": "redevelopment",
            "status": "filed",
            "expected_delivery": today + timedelta(days=365),
            "clear_height_ft": 32,
            "dock_doors": 30,
            "source": "permit_feed",
            "permit_number": "BP-2026-1102",
            "notes": "Tear-down of 1970s manufacturing. New last-mile facility.",
        },
        {
            "project_name": "Joliet Gateway Logistics",
            "developer": "Bridge Industrial",
            "municipality": "Joliet",
            "address": "4200 Channahon Rd, Joliet, IL 60436",
            "submarket": "I-80 Corridor",
            "square_feet": 750_000,
            "building_type": "spec",
            "status": "approved",
            "expected_delivery": today + timedelta(days=300),
            "clear_height_ft": 40,
            "dock_doors": 130,
            "trailer_parking": 250,
            "source": "zoning_board",
            "zoning_case": "ZB-2025-1203",
            "notes": "Adjacent to BNSF intermodal. Two buildings (500k + 250k).",
        },
        {
            "project_name": "Aurora West Business Park Bldg 4",
            "developer": "Dermody Properties",
            "municipality": "Aurora",
            "address": "3400 Butterfield Rd, Aurora, IL 60502",
            "submarket": "Western Kane",
            "square_feet": 225_000,
            "building_type": "spec",
            "status": "under_construction",
            "expected_delivery": today + timedelta(days=60),
            "clear_height_ft": 36,
            "dock_doors": 40,
            "trailer_parking": 65,
            "source": "manual",
            "notes": "Final building in 4-building park. Nearly complete.",
        },
        {
            "project_name": "South Chicago Intermodal Center",
            "developer": "CenterPoint Properties",
            "municipality": "Chicago",
            "address": "13500 S Torrence Ave, Chicago, IL 60633",
            "submarket": "Chicago South",
            "square_feet": 550_000,
            "building_type": "build_to_suit",
            "status": "rumored",
            "expected_delivery": today + timedelta(days=540),
            "source": "news",
            "notes": "Rumored BTS for major e-commerce player. Near Norfolk Southern yard.",
        },
    ]
    for dev in developments:
        did = upsert_development(**dev)
        logger.info("  Development id=%d  %s — %s (%s, %s SF)",
                     did, dev["project_name"], dev["municipality"],
                     dev["status"], f'{dev["square_feet"]:,}')

    # Market intelligence — realistic Chicago industrial data (Cushman & Wakefield style)
    # Two quarters: Q3 2025 and Q4 2025 for trend comparisons
    for quarter, report_date_str, metrics in [
        ("2025-Q3", "2025-10-15", {
            "OVERALL":        {"inv": 1_387.2, "vac": 5.8, "dvac": 4.9, "abs": 2.1, "rent": 7.16, "uc": 18.3, "del": 6.2, "rg": 4.2},
            "O'Hare":         {"inv": 198.4,   "vac": 4.2, "dvac": 3.6, "abs": 0.8, "rent": 8.45, "uc": 1.2,  "del": 0.5, "rg": 5.1},
            "I-55 Corridor":  {"inv": 245.6,   "vac": 3.9, "dvac": 3.2, "abs": 1.2, "rent": 6.88, "uc": 4.8,  "del": 1.8, "rg": 3.8},
            "I-80 Corridor":  {"inv": 312.8,   "vac": 6.1, "dvac": 5.3, "abs": -0.3,"rent": 5.92, "uc": 6.5,  "del": 2.1, "rg": 2.9},
            "Chicago South":  {"inv": 178.3,   "vac": 7.4, "dvac": 6.8, "abs": 0.1, "rent": 6.25, "uc": 2.1,  "del": 0.8, "rg": 3.2},
            "Western Kane":   {"inv": 142.7,   "vac": 5.2, "dvac": 4.5, "abs": 0.4, "rent": 6.72, "uc": 1.8,  "del": 0.6, "rg": 4.0},
            "DuPage":         {"inv": 165.9,   "vac": 4.8, "dvac": 4.1, "abs": 0.3, "rent": 7.85, "uc": 0.9,  "del": 0.3, "rg": 4.5},
            "Lake County":    {"inv": 143.5,   "vac": 8.1, "dvac": 7.2, "abs": -0.4,"rent": 7.10, "uc": 1.0,  "del": 0.1, "rg": 2.1},
        }),
        ("2025-Q4", "2026-01-20", {
            "OVERALL":        {"inv": 1_392.5, "vac": 5.5, "dvac": 4.7, "abs": 3.8, "rent": 7.32, "uc": 16.1, "del": 4.8, "rg": 4.5},
            "O'Hare":         {"inv": 199.1,   "vac": 3.9, "dvac": 3.3, "abs": 1.1, "rent": 8.72, "uc": 0.8,  "del": 0.4, "rg": 5.4},
            "I-55 Corridor":  {"inv": 247.2,   "vac": 3.5, "dvac": 2.8, "abs": 1.6, "rent": 7.10, "uc": 4.2,  "del": 1.4, "rg": 4.1},
            "I-80 Corridor":  {"inv": 314.9,   "vac": 5.8, "dvac": 5.0, "abs": 0.5, "rent": 6.05, "uc": 5.8,  "del": 1.5, "rg": 3.2},
            "Chicago South":  {"inv": 179.1,   "vac": 7.1, "dvac": 6.5, "abs": 0.4, "rent": 6.38, "uc": 1.8,  "del": 0.5, "rg": 3.5},
            "Western Kane":   {"inv": 143.3,   "vac": 4.9, "dvac": 4.2, "abs": 0.6, "rent": 6.90, "uc": 1.5,  "del": 0.5, "rg": 4.3},
            "DuPage":         {"inv": 166.4,   "vac": 4.5, "dvac": 3.8, "abs": 0.5, "rent": 8.02, "uc": 0.7,  "del": 0.3, "rg": 4.8},
            "Lake County":    {"inv": 142.5,   "vac": 7.8, "dvac": 6.9, "abs": 0.1, "rent": 7.15, "uc": 1.3,  "del": 0.2, "rg": 2.4},
        }),
    ]:
        report_id = insert_market_report(
            quarter=quarter,
            publisher="Cushman & Wakefield",
            report_date=date.fromisoformat(report_date_str),
            source_file=f"seed_data_{quarter}",
        )
        logger.info("  Market report id=%d  %s", report_id, quarter)
        for submarket, m in metrics.items():
            upsert_submarket_metrics(
                report_id=report_id,
                submarket=submarket,
                total_inventory_msf=m["inv"],
                vacancy_rate_pct=m["vac"],
                direct_vacancy_pct=m["dvac"],
                net_absorption_msf=m["abs"],
                asking_rent_psf=m["rent"],
                under_construction_msf=m["uc"],
                deliveries_msf=m["del"],
                rent_growth_yoy_pct=m["rg"],
            )

    # Statewide market metrics for non-Chicago regions (realistic IL industrial data)
    for quarter, report_date_str, regional_metrics in [
        ("2025-Q3", "2025-10-15", {
            "Rockford":            {"inv": 42.5,  "vac": 7.2, "dvac": 6.5, "abs": 0.3,  "rent": 4.85, "uc": 0.8,  "del": 0.2, "rg": 2.5},
            "Quad Cities IL":      {"inv": 28.3,  "vac": 6.8, "dvac": 6.1, "abs": 0.1,  "rent": 4.20, "uc": 0.3,  "del": 0.1, "rg": 1.8},
            "Peoria":              {"inv": 35.1,  "vac": 8.5, "dvac": 7.8, "abs": -0.1, "rent": 3.95, "uc": 0.2,  "del": 0.0, "rg": 1.2},
            "Bloomington-Normal":  {"inv": 18.7,  "vac": 5.9, "dvac": 5.2, "abs": 0.2,  "rent": 4.50, "uc": 0.4,  "del": 0.1, "rg": 2.8},
            "Champaign-Urbana":    {"inv": 15.2,  "vac": 6.3, "dvac": 5.7, "abs": 0.1,  "rent": 4.10, "uc": 0.2,  "del": 0.1, "rg": 2.0},
            "Springfield":         {"inv": 22.8,  "vac": 7.9, "dvac": 7.1, "abs": 0.0,  "rent": 3.75, "uc": 0.1,  "del": 0.0, "rg": 1.0},
            "Decatur":             {"inv": 14.5,  "vac": 9.2, "dvac": 8.5, "abs": -0.1, "rent": 3.40, "uc": 0.0,  "del": 0.0, "rg": 0.5},
            "Metro East":          {"inv": 52.8,  "vac": 6.5, "dvac": 5.8, "abs": 0.4,  "rent": 4.65, "uc": 1.2,  "del": 0.3, "rg": 3.0},
            "I-39 Corridor":       {"inv": 31.4,  "vac": 4.8, "dvac": 4.2, "abs": 0.3,  "rent": 4.30, "uc": 0.6,  "del": 0.2, "rg": 3.5},
            "Kankakee / I-57":     {"inv": 12.1,  "vac": 7.5, "dvac": 6.8, "abs": 0.0,  "rent": 3.90, "uc": 0.1,  "del": 0.0, "rg": 1.5},
            "Southern Illinois":   {"inv": 10.8,  "vac": 10.1,"dvac": 9.3, "abs": -0.1, "rent": 3.20, "uc": 0.0,  "del": 0.0, "rg": 0.3},
        }),
        ("2025-Q4", "2026-01-20", {
            "Rockford":            {"inv": 43.0,  "vac": 6.9, "dvac": 6.2, "abs": 0.4,  "rent": 4.95, "uc": 0.6,  "del": 0.3, "rg": 2.8},
            "Quad Cities IL":      {"inv": 28.5,  "vac": 6.5, "dvac": 5.8, "abs": 0.2,  "rent": 4.28, "uc": 0.3,  "del": 0.1, "rg": 2.0},
            "Peoria":              {"inv": 35.1,  "vac": 8.2, "dvac": 7.5, "abs": 0.1,  "rent": 4.00, "uc": 0.2,  "del": 0.0, "rg": 1.5},
            "Bloomington-Normal":  {"inv": 19.0,  "vac": 5.5, "dvac": 4.8, "abs": 0.3,  "rent": 4.60, "uc": 0.5,  "del": 0.2, "rg": 3.2},
            "Champaign-Urbana":    {"inv": 15.4,  "vac": 6.0, "dvac": 5.4, "abs": 0.2,  "rent": 4.18, "uc": 0.2,  "del": 0.1, "rg": 2.3},
            "Springfield":         {"inv": 22.8,  "vac": 7.6, "dvac": 6.8, "abs": 0.1,  "rent": 3.80, "uc": 0.1,  "del": 0.0, "rg": 1.2},
            "Decatur":             {"inv": 14.5,  "vac": 9.0, "dvac": 8.3, "abs": 0.0,  "rent": 3.42, "uc": 0.0,  "del": 0.0, "rg": 0.6},
            "Metro East":          {"inv": 53.5,  "vac": 6.2, "dvac": 5.5, "abs": 0.5,  "rent": 4.75, "uc": 1.0,  "del": 0.4, "rg": 3.3},
            "I-39 Corridor":       {"inv": 31.8,  "vac": 4.5, "dvac": 3.9, "abs": 0.4,  "rent": 4.42, "uc": 0.8,  "del": 0.2, "rg": 3.8},
            "Kankakee / I-57":     {"inv": 12.2,  "vac": 7.2, "dvac": 6.5, "abs": 0.1,  "rent": 3.95, "uc": 0.1,  "del": 0.0, "rg": 1.8},
            "Southern Illinois":   {"inv": 10.8,  "vac": 9.8, "dvac": 9.0, "abs": 0.0,  "rent": 3.22, "uc": 0.0,  "del": 0.0, "rg": 0.5},
        }),
    ]:
        # Get existing report id for this quarter
        report_id = insert_market_report(
            quarter=quarter,
            publisher="Cushman & Wakefield",
            report_date=date.fromisoformat(report_date_str),
            source_file=f"seed_data_statewide_{quarter}",
        )
        for submarket, m in regional_metrics.items():
            upsert_submarket_metrics(
                report_id=report_id,
                submarket=submarket,
                total_inventory_msf=m["inv"],
                vacancy_rate_pct=m["vac"],
                direct_vacancy_pct=m["dvac"],
                net_absorption_msf=m["abs"],
                asking_rent_psf=m["rent"],
                under_construction_msf=m["uc"],
                deliveries_msf=m["del"],
                rent_growth_yoy_pct=m["rg"],
            )
        logger.info("  Statewide metrics seeded for %s", quarter)

    # Statewide developments (non-Chicago)
    statewide_devs = [
        {
            "project_name": "Rockford Logistics Center",
            "developer": "Ryan Companies",
            "municipality": "Rockford",
            "address": "4500 Harrison Ave, Rockford, IL 61108",
            "submarket": "Rockford",
            "square_feet": 350_000,
            "building_type": "spec",
            "status": "under_construction",
            "expected_delivery": today + timedelta(days=120),
            "clear_height_ft": 36,
            "dock_doors": 60,
            "trailer_parking": 100,
            "source": "manual",
            "notes": "Adjacent to I-90. Targeting 3PL tenants.",
        },
        {
            "project_name": "Metro East Distribution Park",
            "developer": "TriStar Properties",
            "municipality": "Edwardsville",
            "address": "1200 Gateway Commerce Dr, Edwardsville, IL 62025",
            "submarket": "Metro East",
            "square_feet": 280_000,
            "building_type": "spec",
            "status": "approved",
            "expected_delivery": today + timedelta(days=240),
            "clear_height_ft": 36,
            "dock_doors": 48,
            "trailer_parking": 80,
            "source": "zoning_board",
            "notes": "Near Gateway Commerce Center. I-270 access.",
        },
        {
            "project_name": "I-39 Logistics Hub",
            "developer": "Rochelle Development Group",
            "municipality": "Rochelle",
            "address": "800 Industrial Pkwy, Rochelle, IL 61068",
            "submarket": "I-39 Corridor",
            "square_feet": 200_000,
            "building_type": "spec",
            "status": "under_construction",
            "expected_delivery": today + timedelta(days=90),
            "clear_height_ft": 36,
            "dock_doors": 36,
            "trailer_parking": 60,
            "source": "manual",
            "notes": "BNSF/UP intermodal proximity. Amazon interest rumored.",
        },
        {
            "project_name": "Bloomington Commerce Center",
            "developer": "Midwest Industrial Partners",
            "municipality": "Bloomington",
            "address": "2100 Bunn St, Bloomington, IL 61701",
            "submarket": "Bloomington-Normal",
            "square_feet": 150_000,
            "building_type": "spec",
            "status": "filed",
            "expected_delivery": today + timedelta(days=400),
            "clear_height_ft": 32,
            "dock_doors": 24,
            "source": "permit_feed",
            "permit_number": "BP-2026-0445",
            "notes": "Near I-55/I-74 interchange. Rivian supply chain target area.",
        },
    ]
    for dev in statewide_devs:
        did = upsert_development(**dev)
        logger.info("  Statewide dev id=%d  %s (%s)", did, dev["project_name"], dev["submarket"])

    # Statewide lease expirations
    statewide_leases = [
        {
            "company": "Rockford Cold Storage Co.",
            "building_name": "Alpine Road Freezer Facility",
            "building_address": "3200 Alpine Rd, Rockford, IL 61101",
            "square_feet": 120_000,
            "submarket": "Rockford",
            "lease_end": today + timedelta(days=200),
            "landlord": "STAG Industrial",
            "source": "manual",
        },
        {
            "company": "Gateway Logistics Group",
            "building_name": "Pontoon Beach Warehouse",
            "building_address": "4800 IL Route 111, Pontoon Beach, IL 62040",
            "square_feet": 165_000,
            "submarket": "Metro East",
            "lease_end": today + timedelta(days=150),
            "landlord": "NNN REIT",
            "source": "manual",
        },
        {
            "company": "Prairie State Fulfillment",
            "building_name": "Normal Distribution Center",
            "building_address": "1500 Fort Jesse Rd, Normal, IL 61761",
            "square_feet": 85_000,
            "submarket": "Bloomington-Normal",
            "lease_end": today + timedelta(days=350),
            "landlord": "Inland Western",
            "source": "manual",
        },
    ]
    for lease in statewide_leases:
        cid = upsert_company(name=lease["company"], hq_city=lease["building_address"].split(",")[-2].strip() + ", IL")
        lid = upsert_lease_expiration(
            company_id=cid,
            building_name=lease["building_name"],
            building_address=lease["building_address"],
            square_feet=lease["square_feet"],
            submarket=lease["submarket"],
            lease_end=lease["lease_end"],
            landlord=lease["landlord"],
            source=lease["source"],
        )
        if lid:
            fire_lease_signal(
                company_id=cid,
                building_name=lease["building_name"],
                square_feet=lease["square_feet"],
                lease_end=lease["lease_end"],
                submarket=lease["submarket"],
            )
            logger.info("  Statewide lease id=%d  %s @ %s", lid, lease["company"], lease["submarket"])

    logger.info("Seed complete. Run processors and signal engine to populate signals.")
