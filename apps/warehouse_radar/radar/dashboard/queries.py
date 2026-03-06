"""
radar/dashboard/queries.py

All SQL read queries for the dashboard live here.
The dashboard never imports from radar.db.database directly for reads —
it calls these functions instead.

Every function returns a pandas DataFrame for easy use with st.dataframe / altair.
Write operations (status, notes) still go through radar.db.database.
"""

import sqlite3
import pandas as pd
from datetime import datetime, timedelta
from functools import wraps

from radar.config import DB_PATH, LEAD_TIERS, MIN_DISPLAY_SCORE


def _cache(ttl: int = 300):
    """Apply st.cache_data when running inside Streamlit, otherwise no-op."""
    try:
        import streamlit as st
        return st.cache_data(ttl=ttl)
    except Exception:
        return lambda f: f


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------------------
# Lead board
# ---------------------------------------------------------------------------

@_cache(ttl=120)
def get_ranked_leads(min_score: float = MIN_DISPLAY_SCORE, limit: int = 200) -> pd.DataFrame:
    """Ranked leads joined with company info.

    freshness_days  — integer days since last signal (None if never scored)
    freshness_label — 'Fresh' ≤7d / 'Recent' ≤21d / 'Aging' ≤60d / 'Stale' >60d
    """
    sql = """
        SELECT
            l.company_id,
            c.name           AS company_name,
            c.industry,
            c.hq_city,
            c.website,
            l.score,
            l.signal_count,
            l.last_signal_date,
            CAST(julianday('now') - julianday(l.last_signal_date) AS INTEGER)
                             AS freshness_days,
            CASE
                WHEN l.last_signal_date IS NULL                                       THEN 'Unknown'
                WHEN julianday('now') - julianday(l.last_signal_date) <=  7           THEN 'Fresh'
                WHEN julianday('now') - julianday(l.last_signal_date) <= 21           THEN 'Recent'
                WHEN julianday('now') - julianday(l.last_signal_date) <= 60           THEN 'Aging'
                ELSE                                                                       'Stale'
            END              AS freshness_label,
            l.status,
            l.notes,
            l.updated_at,
            l.target_submarket,
            l.market_region,
            l.estimated_sf,
            l.timeline,
            l.intelligence_summary,
            l.talking_points,
            l.confidence_tier,
            l.first_seen_date,
            CAST(julianday('now') - julianday(l.first_seen_date) AS INTEGER)
                             AS days_since_first_seen,
            lf.status        AS feedback_status
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        LEFT JOIN lead_feedback lf ON lf.company_name = c.name
        WHERE l.score >= ?
        ORDER BY l.score DESC
        LIMIT ?
    """
    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=(min_score, limit))
    return df


@_cache(ttl=120)
def get_todays_call_list(limit: int = 10) -> pd.DataFrame:
    """Top leads to call today: high score, recent signals, not completed.

    Prioritizes:
    1. Companies with signals in the last 7 days
    2. Companies never contacted (no feedback)
    3. High score
    Excludes: signed, not_a_fit
    """
    sql = """
        SELECT
            l.company_id,
            c.name           AS company_name,
            c.industry,
            c.hq_city,
            l.score,
            l.signal_count,
            l.last_signal_date,
            l.target_submarket,
            l.market_region,
            l.estimated_sf,
            l.intelligence_summary,
            l.talking_points,
            l.confidence_tier,
            CAST(julianday('now') - julianday(l.last_signal_date) AS INTEGER)
                             AS freshness_days,
            lf.status        AS feedback_status,
            lf.notes         AS feedback_notes,
            -- Prioritize: recent signals first, then never-contacted, then by score
            CASE WHEN julianday('now') - julianday(l.last_signal_date) <= 7 THEN 1 ELSE 0 END
                             AS has_recent_signal,
            CASE WHEN lf.status IS NULL THEN 1 ELSE 0 END
                             AS never_contacted
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        LEFT JOIN lead_feedback lf ON lf.company_name = c.name
        WHERE l.score >= 40
          AND (lf.status IS NULL OR lf.status NOT IN ('signed', 'not_a_fit'))
        ORDER BY has_recent_signal DESC, never_contacted DESC, l.score DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(limit,))


@_cache(ttl=60)
def get_score_breakdown(company_id: int) -> pd.DataFrame:
    """Return each signal's contribution to a company's score."""
    sql = """
        SELECT
            s.signal_type,
            s.weight,
            s.created_at,
            CAST(julianday('now') - julianday(s.created_at) AS INTEGER) AS days_old,
            s.detail
        FROM signals s
        WHERE s.company_id = ?
        ORDER BY s.weight DESC, s.created_at DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id,))


@_cache(ttl=120)
def get_leads_by_status() -> pd.DataFrame:
    """Count of leads grouped by status — for pipeline/kanban summary."""
    sql = """
        SELECT status, COUNT(*) AS count, ROUND(AVG(score), 1) AS avg_score
        FROM leads
        GROUP BY status
        ORDER BY count DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


@_cache(ttl=120)
def get_score_distribution() -> pd.DataFrame:
    """Score distribution bucketed into tiers — for bar chart."""
    sql = """
        SELECT
            CASE
                WHEN score >= 80 THEN 'Hot (80+)'
                WHEN score >= 60 THEN 'Strong (60-79)'
                WHEN score >= 40 THEN 'Medium (40-59)'
                WHEN score >= 20 THEN 'Watchlist (20-39)'
                ELSE              'Below Threshold'
            END AS tier,
            COUNT(*) AS count
        FROM leads
        GROUP BY tier
        ORDER BY MIN(score) DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


# ---------------------------------------------------------------------------
# Company intelligence
# ---------------------------------------------------------------------------

def get_company_detail(company_id: int) -> dict | None:
    """Full company record merged with its lead row."""
    sql = """
        SELECT
            c.id, c.name, c.industry, c.hq_city, c.website, c.created_at,
            l.score, l.signal_count, l.last_signal_date,
            l.status, l.notes, l.updated_at,
            l.target_submarket, l.estimated_sf, l.timeline,
            l.intelligence_summary, l.talking_points, l.confidence_tier
        FROM companies c
        LEFT JOIN leads l ON l.company_id = c.id
        WHERE c.id = ?
    """
    conn = _conn()
    row = conn.execute(sql, (company_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_signals_for_company(company_id: int, lookback_days: int = 180) -> pd.DataFrame:
    """All signals for one company, newest first."""
    sql = """
        SELECT
            signal_type,
            weight,
            source,
            week_bucket,
            detail,
            created_at
        FROM signals
        WHERE company_id = ?
          AND created_at >= DATE('now', ? || ' days')
        ORDER BY created_at DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id, f"-{lookback_days}"))


def get_signal_timeline(company_id: int, lookback_days: int = 90) -> pd.DataFrame:
    """
    Signals per week for one company — used for the timeline bar chart.

    Returns columns: week_start (date str), signal_type, count, total_weight
    """
    sql = """
        SELECT
            DATE(created_at, 'weekday 1', '-6 days') AS week_start,
            signal_type,
            COUNT(*)      AS count,
            SUM(weight)   AS total_weight
        FROM signals
        WHERE company_id = ?
          AND created_at >= DATE('now', ? || ' days')
        GROUP BY week_start, signal_type
        ORDER BY week_start
    """
    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=(company_id, f"-{lookback_days}"))
    return df


def get_events_for_company(company_id: int, limit: int = 50) -> pd.DataFrame:
    """Company events log — normalized event records."""
    sql = """
        SELECT
            event_type,
            source_table,
            source_id,
            occurred_at,
            detail,
            created_at
        FROM company_events
        WHERE company_id = ?
        ORDER BY occurred_at DESC, created_at DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id, limit))


def get_raw_jobs_for_company(company_name: str, limit: int = 20) -> pd.DataFrame:
    """Raw job listings for a company by name."""
    sql = """
        SELECT job_title, location, source, date_posted, url, processed
        FROM job_listings
        WHERE LOWER(company_name) LIKE LOWER(?)
        ORDER BY date_posted DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(f"%{company_name}%", limit))


def get_raw_news_for_company(company_name: str, limit: int = 20) -> pd.DataFrame:
    """Raw news mentions for a company by name."""
    sql = """
        SELECT headline, source, published_date, url, processed
        FROM news_mentions
        WHERE LOWER(company_name) LIKE LOWER(?)
        ORDER BY published_date DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(f"%{company_name}%", limit))


def get_all_companies() -> pd.DataFrame:
    """All companies ordered by name — for company selector."""
    sql = """
        SELECT c.id, c.name, c.industry, c.hq_city,
               COALESCE(l.score, 0) AS score,
               COALESCE(l.status, 'unscored') AS status
        FROM companies c
        LEFT JOIN leads l ON l.company_id = c.id
        ORDER BY COALESCE(l.score, 0) DESC, c.name
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


# ---------------------------------------------------------------------------
# Pipeline admin
# ---------------------------------------------------------------------------

def get_db_stats() -> dict:
    """Row counts for every table."""
    tables = [
        "companies", "job_listings", "news_mentions",
        "company_events", "signals", "leads",
        "market_reports", "submarket_metrics", "lease_expirations",
        "developments", "pipeline_runs",
    ]
    conn = _conn()
    stats = {}
    for t in tables:
        stats[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]

    stats["unprocessed_jobs"]  = conn.execute("SELECT COUNT(*) FROM job_listings  WHERE processed=FALSE").fetchone()[0]
    stats["unprocessed_news"]  = conn.execute("SELECT COUNT(*) FROM news_mentions WHERE processed=FALSE").fetchone()[0]
    conn.close()
    return stats


def get_recent_pipeline_runs(limit: int = 20) -> pd.DataFrame:
    """Recent pipeline runs for the admin dashboard."""
    sql = """
        SELECT stage, status, records, detail,
               started_at, finished_at,
               ROUND((julianday(finished_at) - julianday(started_at)) * 86400, 1) AS duration_sec
        FROM pipeline_runs
        ORDER BY started_at DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(limit,))


@_cache(ttl=120)
def get_signal_type_breakdown() -> pd.DataFrame:
    """Signal counts grouped by type — for breakdown bar chart."""
    sql = """
        SELECT
            signal_type,
            COUNT(*)            AS total_signals,
            COUNT(DISTINCT company_id) AS companies_affected,
            MAX(created_at)     AS latest,
            AVG(weight)         AS avg_weight
        FROM signals
        GROUP BY signal_type
        ORDER BY total_signals DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_pipeline_activity(lookback_days: int = 30) -> pd.DataFrame:
    """
    Daily collection activity — job listings + news mentions per day.
    Used for pipeline activity chart.
    """
    sql = """
        SELECT DATE(collected_at) AS day, 'job_listing' AS type, COUNT(*) AS count
        FROM job_listings
        WHERE collected_at >= DATE('now', ? || ' days')
        GROUP BY day

        UNION ALL

        SELECT DATE(collected_at) AS day, 'news_mention' AS type, COUNT(*) AS count
        FROM news_mentions
        WHERE collected_at >= DATE('now', ? || ' days')
        GROUP BY day

        ORDER BY day DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(
            sql, conn, params=(f"-{lookback_days}", f"-{lookback_days}")
        )


def get_signal_activity(lookback_days: int = 30) -> pd.DataFrame:
    """Daily signal creation — for the pipeline activity chart."""
    sql = """
        SELECT DATE(created_at) AS day, signal_type, COUNT(*) AS count
        FROM signals
        WHERE created_at >= DATE('now', ? || ' days')
        GROUP BY day, signal_type
        ORDER BY day DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(f"-{lookback_days}",))


def get_recently_scored_leads(limit: int = 10) -> pd.DataFrame:
    """Leads updated most recently — for the 'recently changed' feed."""
    sql = """
        SELECT c.name AS company_name, l.score, l.status, l.updated_at
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        ORDER BY l.updated_at DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(limit,))


def get_last_run_timestamp() -> dict:
    """
    Return the most recent activity timestamps from the DB.

    Used to show 'Data as of ...' in the dashboard header.
    Returns: {
        last_signal:  ISO string or None,
        last_lead:    ISO string or None,
        last_job:     ISO string or None,
        last_news:    ISO string or None,
    }
    """
    conn = _conn()
    def _max(table: str, col: str) -> str | None:
        row = conn.execute(f"SELECT MAX({col}) FROM {table}").fetchone()
        return row[0] if row and row[0] else None

    result = {
        "last_signal": _max("signals",      "created_at"),
        "last_lead":   _max("leads",        "updated_at"),
        "last_job":    _max("job_listings", "collected_at"),
        "last_news":   _max("news_mentions","collected_at"),
    }
    conn.close()
    return result


def get_pipeline_health() -> dict:
    """Return pipeline health summary for the dashboard banner.

    Returns: {
        last_success: ISO string or None,
        hours_ago: float or None,
        error_count: int (errors in last 24h),
        total_runs: int (runs in last 24h),
        is_stale: bool (no successful run in 48h),
    }
    """
    conn = _conn()
    # Most recent successful run
    row = conn.execute(
        "SELECT MAX(finished_at) FROM pipeline_runs WHERE status = 'success'"
    ).fetchone()
    last_success = row[0] if row and row[0] else None

    hours_ago = None
    is_stale = True
    if last_success:
        try:
            dt = datetime.fromisoformat(last_success[:19])
            hours_ago = (datetime.now() - dt).total_seconds() / 3600
            is_stale = hours_ago > 48
        except Exception:
            pass

    # Errors in last 24h
    row = conn.execute(
        "SELECT COUNT(*) FROM pipeline_runs WHERE status = 'error' "
        "AND started_at >= datetime('now', '-1 day')"
    ).fetchone()
    error_count = row[0] if row else 0

    row = conn.execute(
        "SELECT COUNT(*) FROM pipeline_runs "
        "WHERE started_at >= datetime('now', '-1 day')"
    ).fetchone()
    total_runs = row[0] if row else 0

    conn.close()
    return {
        "last_success": last_success,
        "hours_ago": hours_ago,
        "error_count": error_count,
        "total_runs": total_runs,
        "is_stale": is_stale,
    }


def get_leads_csv(min_score: float = 0.0) -> str:
    """
    Return leads as a CSV string for the download button.
    Includes all broker-relevant fields, strips internal IDs.
    """
    sql = """
        SELECT
            c.name           AS "Company",
            c.industry       AS "Industry",
            c.hq_city        AS "HQ City",
            c.website        AS "Website",
            ROUND(l.score,1) AS "Score",
            CASE
                WHEN l.score >= 80 THEN 'Hot'
                WHEN l.score >= 60 THEN 'Strong'
                WHEN l.score >= 40 THEN 'Medium'
                ELSE 'Watchlist'
            END              AS "Tier",
            l.signal_count   AS "Signals",
            l.last_signal_date AS "Last Signal",
            l.status         AS "Status",
            l.target_submarket AS "Target Submarket",
            l.timeline       AS "Timeline",
            l.notes          AS "Notes",
            l.updated_at     AS "Last Updated"
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        WHERE l.score >= ?
        ORDER BY l.score DESC
    """
    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=(min_score,))
    return df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Market Intelligence
# ---------------------------------------------------------------------------

def get_available_reports() -> pd.DataFrame:
    """All uploaded market reports, newest first."""
    sql = """
        SELECT id, quarter, publisher, report_date, source_file, uploaded_at
        FROM market_reports
        ORDER BY quarter DESC, publisher
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_latest_market_snapshot() -> pd.DataFrame:
    """Most recent 2 reports' OVERALL metrics — current + prior for delta calc."""
    sql = """
        SELECT
            mr.id           AS report_id,
            mr.quarter,
            mr.publisher,
            sm.vacancy_rate_pct,
            sm.direct_vacancy_pct,
            sm.net_absorption_msf,
            sm.asking_rent_psf,
            sm.under_construction_msf,
            sm.deliveries_msf,
            sm.rent_growth_yoy_pct,
            sm.total_inventory_msf
        FROM market_reports mr
        JOIN submarket_metrics sm ON sm.report_id = mr.id
        WHERE sm.submarket = 'OVERALL'
        ORDER BY mr.quarter DESC
        LIMIT 2
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_submarket_comparison(report_id: int) -> pd.DataFrame:
    """All submarkets for one report, sorted by vacancy (tightest first)."""
    sql = """
        SELECT
            sm.submarket,
            sm.total_inventory_msf,
            sm.vacancy_rate_pct,
            sm.direct_vacancy_pct,
            sm.net_absorption_msf,
            sm.asking_rent_psf,
            sm.under_construction_msf,
            sm.deliveries_msf,
            sm.rent_growth_yoy_pct
        FROM submarket_metrics sm
        WHERE sm.report_id = ?
          AND sm.submarket != 'OVERALL'
        ORDER BY sm.vacancy_rate_pct ASC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(report_id,))


def get_metric_trend(metric: str, n_quarters: int = 8) -> pd.DataFrame:
    """Time series for one metric across quarters — for trend line charts."""
    valid_metrics = {
        "vacancy_rate_pct", "direct_vacancy_pct", "net_absorption_msf",
        "asking_rent_psf", "under_construction_msf", "deliveries_msf",
        "rent_growth_yoy_pct", "total_inventory_msf",
    }
    if metric not in valid_metrics:
        return pd.DataFrame()

    sql = f"""
        SELECT
            mr.quarter,
            sm.submarket,
            sm.{metric} AS value
        FROM market_reports mr
        JOIN submarket_metrics sm ON sm.report_id = mr.id
        WHERE sm.{metric} IS NOT NULL
        ORDER BY mr.quarter DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(n_quarters * 15,))


def get_market_csv(report_id: int) -> str:
    """Export submarket comparison as CSV for the download button."""
    sql = """
        SELECT
            sm.submarket              AS "Submarket",
            sm.total_inventory_msf    AS "Inventory (MSF)",
            sm.vacancy_rate_pct       AS "Vacancy %",
            sm.direct_vacancy_pct     AS "Direct Vacancy %",
            sm.net_absorption_msf     AS "Net Absorption (MSF)",
            sm.asking_rent_psf        AS "Asking Rent ($/SF)",
            sm.under_construction_msf AS "Under Construction (MSF)",
            sm.deliveries_msf         AS "Deliveries (MSF)",
            sm.rent_growth_yoy_pct    AS "Rent Growth YoY %"
        FROM submarket_metrics sm
        WHERE sm.report_id = ?
        ORDER BY sm.submarket
    """
    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=(report_id,))
    return df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Lease Expirations
# ---------------------------------------------------------------------------

def get_lease_expirations(
    months_ahead: int = 24,
    submarket: str | None = None,
    min_sf: int | None = None,
    max_sf: int | None = None,
    landlord: str | None = None,
) -> pd.DataFrame:
    """
    All leases expiring within `months_ahead` months, with computed urgency.

    Returns columns: id, company_name, building_name, building_address,
    square_feet, submarket, lease_start, lease_end, landlord, source, notes,
    days_to_expiry, months_to_expiry, urgency_tier
    """
    sql = """
        SELECT
            le.id,
            c.name                AS company_name,
            le.building_name,
            le.building_address,
            le.square_feet,
            le.submarket,
            le.lease_start,
            le.lease_end,
            le.landlord,
            le.source,
            le.notes,
            CAST(julianday(le.lease_end) - julianday('now') AS INTEGER)   AS days_to_expiry,
            ROUND((julianday(le.lease_end) - julianday('now')) / 30.0, 1) AS months_to_expiry,
            CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0    THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') <= 183 THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') <= 365 THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') <= 548 THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') <= 730 THEN 'Planning'
                ELSE 'Long-term'
            END AS urgency_tier
        FROM lease_expirations le
        JOIN companies c ON c.id = le.company_id
        WHERE julianday(le.lease_end) - julianday('now') <= ? * 30.0
          AND julianday(le.lease_end) - julianday('now') >= -30
    """
    params: list = [months_ahead]

    if submarket:
        sql += " AND le.submarket = ?"
        params.append(submarket)
    if min_sf is not None:
        sql += " AND le.square_feet >= ?"
        params.append(min_sf)
    if max_sf is not None:
        sql += " AND le.square_feet <= ?"
        params.append(max_sf)
    if landlord:
        sql += " AND le.landlord = ?"
        params.append(landlord)

    sql += " ORDER BY le.lease_end ASC"

    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


@_cache(ttl=120)
def get_lease_urgency_counts() -> pd.DataFrame:
    """
    Count and total SF per urgency tier — for hero cards.

    Returns: urgency_tier, lease_count, total_sf
    """
    sql = """
        SELECT
            CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0    THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') <= 183 THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') <= 365 THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') <= 548 THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') <= 730 THEN 'Planning'
                ELSE 'Long-term'
            END AS urgency_tier,
            COUNT(*)             AS lease_count,
            COALESCE(SUM(le.square_feet), 0) AS total_sf
        FROM lease_expirations le
        WHERE julianday(le.lease_end) - julianday('now') >= -30
          AND julianday(le.lease_end) - julianday('now') <= 730
        GROUP BY urgency_tier
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_lease_timeline_data() -> pd.DataFrame:
    """Lease end dates + SF + submarket + urgency — for scatter timeline chart."""
    sql = """
        SELECT
            c.name            AS company_name,
            le.building_name,
            le.lease_end,
            le.square_feet,
            le.submarket,
            CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0    THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') <= 183 THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') <= 365 THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') <= 548 THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') <= 730 THEN 'Planning'
                ELSE 'Long-term'
            END AS urgency_tier
        FROM lease_expirations le
        JOIN companies c ON c.id = le.company_id
        WHERE julianday(le.lease_end) - julianday('now') >= -30
          AND julianday(le.lease_end) - julianday('now') <= 730
        ORDER BY le.lease_end
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_lease_csv(
    months_ahead: int = 24,
    submarket: str | None = None,
) -> str:
    """Export filtered leases as CSV for the download button."""
    sql = """
        SELECT
            c.name               AS "Company",
            le.building_name     AS "Building",
            le.building_address  AS "Address",
            le.square_feet       AS "Square Feet",
            le.submarket         AS "Submarket",
            le.lease_start       AS "Lease Start",
            le.lease_end         AS "Lease End",
            le.landlord          AS "Landlord",
            le.source            AS "Source",
            le.notes             AS "Notes",
            CAST(julianday(le.lease_end) - julianday('now') AS INTEGER) AS "Days to Expiry"
        FROM lease_expirations le
        JOIN companies c ON c.id = le.company_id
        WHERE julianday(le.lease_end) - julianday('now') <= ? * 30.0
          AND julianday(le.lease_end) - julianday('now') >= -30
    """
    params: list = [months_ahead]
    if submarket:
        sql += " AND le.submarket = ?"
        params.append(submarket)
    sql += " ORDER BY le.lease_end ASC"

    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=params)
    return df.to_csv(index=False)


def get_unique_landlords() -> list[str]:
    """Distinct landlords for the filter dropdown."""
    sql = """
        SELECT DISTINCT landlord
        FROM lease_expirations
        WHERE landlord IS NOT NULL AND landlord != ''
        ORDER BY landlord
    """
    conn = _conn()
    rows = conn.execute(sql).fetchall()
    conn.close()
    return [r[0] for r in rows]


def get_lease_stats() -> dict:
    """Quick stats: total leases, expiring within 24 months."""
    conn = _conn()
    total = conn.execute("SELECT COUNT(*) FROM lease_expirations").fetchone()[0]
    expiring_24 = conn.execute(
        "SELECT COUNT(*) FROM lease_expirations "
        "WHERE julianday(lease_end) - julianday('now') BETWEEN 0 AND 730"
    ).fetchone()[0]
    conn.close()
    return {"total": total, "expiring_24mo": expiring_24}


def get_leases_for_company(company_id: int) -> pd.DataFrame:
    """All leases for a single company with urgency info."""
    sql = """
        SELECT
            le.id,
            le.building_name,
            le.building_address,
            le.square_feet,
            le.submarket,
            le.lease_start,
            le.lease_end,
            le.landlord,
            le.source,
            le.notes,
            CAST(julianday(le.lease_end) - julianday('now') AS INTEGER) AS days_to_expiry,
            ROUND((julianday(le.lease_end) - julianday('now')) / 30.0, 1) AS months_to_expiry,
            CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0     THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') < 183   THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') < 365   THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') < 548   THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') < 730   THEN 'Planning'
                ELSE 'Long-term'
            END AS urgency_tier
        FROM lease_expirations le
        WHERE le.company_id = ?
        ORDER BY le.lease_end ASC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id,))


def get_lease_with_market_context(
    months_ahead: int = 24,
    submarket: str | None = None,
) -> pd.DataFrame:
    """Leases enriched with submarket vacancy and asking rent from the latest market report."""
    sql = """
        SELECT
            le.id,
            c.name                AS company_name,
            le.building_name,
            le.building_address,
            le.square_feet,
            le.submarket,
            le.lease_end,
            le.landlord,
            CAST(julianday(le.lease_end) - julianday('now') AS INTEGER) AS days_to_expiry,
            CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0     THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') < 183   THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') < 365   THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') < 548   THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') < 730   THEN 'Planning'
                ELSE 'Long-term'
            END AS urgency_tier,
            sm.vacancy_rate_pct,
            sm.asking_rent_psf,
            sm.net_absorption_msf
        FROM lease_expirations le
        JOIN companies c ON c.id = le.company_id
        LEFT JOIN (
            SELECT sm2.submarket, sm2.vacancy_rate_pct, sm2.asking_rent_psf, sm2.net_absorption_msf
            FROM submarket_metrics sm2
            JOIN market_reports mr ON mr.id = sm2.report_id
            WHERE mr.id = (SELECT id FROM market_reports ORDER BY quarter DESC LIMIT 1)
        ) sm ON sm.submarket = le.submarket
        WHERE julianday(le.lease_end) - julianday('now') BETWEEN -30 AND (? * 30.0)
    """
    params: list = [months_ahead]
    if submarket:
        sql += " AND le.submarket = ?"
        params.append(submarket)
    sql += " ORDER BY le.lease_end ASC"

    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def get_outreach_list(
    urgency_tiers: list[str] | None = None,
) -> pd.DataFrame:
    """Lease expirations with primary contact info for proactive outreach.

    Returns a broker-ready list with company, contact, lease details.
    """
    tier_filter = ""
    if urgency_tiers:
        placeholders = ",".join("?" * len(urgency_tiers))
        tier_filter = f"""
        AND (CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0     THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') < 183   THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') < 365   THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') < 548   THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') < 730   THEN 'Planning'
                ELSE 'Long-term'
            END) IN ({placeholders})
        """

    sql = f"""
        SELECT
            c.name                AS company_name,
            ct.name               AS contact_name,
            ct.title              AS contact_title,
            ct.phone              AS contact_phone,
            ct.email              AS contact_email,
            le.building_name,
            le.building_address,
            le.square_feet,
            le.submarket,
            le.lease_end,
            le.landlord,
            CAST(julianday(le.lease_end) - julianday('now') AS INTEGER) AS days_to_expiry,
            CASE
                WHEN julianday(le.lease_end) - julianday('now') < 0     THEN 'Expired'
                WHEN julianday(le.lease_end) - julianday('now') < 183   THEN 'Critical'
                WHEN julianday(le.lease_end) - julianday('now') < 365   THEN 'Active'
                WHEN julianday(le.lease_end) - julianday('now') < 548   THEN 'Approaching'
                WHEN julianday(le.lease_end) - julianday('now') < 730   THEN 'Planning'
                ELSE 'Long-term'
            END AS urgency_tier,
            l.score,
            l.intelligence_summary,
            l.talking_points
        FROM lease_expirations le
        JOIN companies c ON c.id = le.company_id
        LEFT JOIN contacts ct ON ct.company_id = c.id AND ct.is_primary = TRUE
        LEFT JOIN leads l ON l.company_id = c.id
        WHERE julianday(le.lease_end) - julianday('now') BETWEEN -30 AND 730
        {tier_filter}
        ORDER BY le.lease_end ASC
    """
    params = urgency_tiers if urgency_tiers else []
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def get_outreach_csv(urgency_tiers: list[str] | None = None) -> str:
    """Export outreach list as CSV."""
    df = get_outreach_list(urgency_tiers)
    cols = ["company_name", "contact_name", "contact_title", "contact_phone",
            "contact_email", "building_name", "building_address", "square_feet",
            "submarket", "lease_end", "landlord", "days_to_expiry", "urgency_tier", "score"]
    export = df[[c for c in cols if c in df.columns]]
    export.columns = [c.replace("_", " ").title() for c in export.columns]
    return export.to_csv(index=False)


def get_lease_audit_log(
    company_id: int | None = None,
    lease_id: int | None = None,
    limit: int = 50,
) -> pd.DataFrame:
    """Audit log entries for lease operations."""
    sql = """
        SELECT
            la.id, la.lease_id, la.company_id, la.action,
            la.field_changed, la.old_value, la.new_value,
            la.actor, la.created_at,
            c.name AS company_name
        FROM lease_audit_log la
        JOIN companies c ON c.id = la.company_id
        WHERE 1=1
    """
    params: list = []
    if company_id is not None:
        sql += " AND la.company_id = ?"
        params.append(company_id)
    if lease_id is not None:
        sql += " AND la.lease_id = ?"
        params.append(lease_id)
    sql += " ORDER BY la.created_at DESC LIMIT ?"
    params.append(limit)

    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


# ---------------------------------------------------------------------------
# Industrial Developments
# ---------------------------------------------------------------------------

def get_developments(
    status: str | None = None,
    submarket: str | None = None,
    developer: str | None = None,
    min_sf: int | None = None,
    max_sf: int | None = None,
) -> pd.DataFrame:
    """All developments with computed delivery countdown and phase label."""
    sql = """
        SELECT
            d.*,
            CAST(julianday(d.expected_delivery) - julianday('now') AS INTEGER) AS days_to_delivery,
            ROUND((julianday(d.expected_delivery) - julianday('now')) / 30.0, 1) AS months_to_delivery,
            CASE
                WHEN d.status = 'delivered'                                      THEN 'Delivered'
                WHEN d.status = 'cancelled'                                      THEN 'Cancelled'
                WHEN d.expected_delivery IS NULL                                  THEN 'TBD'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 0       THEN 'Overdue'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 90      THEN 'Imminent'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 180     THEN 'Near-term'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 365     THEN 'Mid-term'
                ELSE                                                                   'Long-term'
            END AS delivery_phase
        FROM developments d
        WHERE 1=1
    """
    params: list = []

    if status:
        sql += " AND d.status = ?"
        params.append(status)
    if submarket:
        sql += " AND d.submarket = ?"
        params.append(submarket)
    if developer:
        sql += " AND d.developer = ?"
        params.append(developer)
    if min_sf is not None:
        sql += " AND d.square_feet >= ?"
        params.append(min_sf)
    if max_sf is not None:
        sql += " AND d.square_feet <= ?"
        params.append(max_sf)

    sql += " ORDER BY d.expected_delivery ASC NULLS LAST"

    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def get_development_status_counts() -> pd.DataFrame:
    """Count and total SF per status for hero cards."""
    sql = """
        SELECT
            status,
            COUNT(*)                          AS project_count,
            COALESCE(SUM(square_feet), 0)     AS total_sf
        FROM developments
        WHERE status NOT IN ('cancelled')
        GROUP BY status
        ORDER BY
            CASE status
                WHEN 'under_construction' THEN 1
                WHEN 'approved'           THEN 2
                WHEN 'filed'              THEN 3
                WHEN 'rumored'            THEN 4
                WHEN 'delivered'          THEN 5
                ELSE 6
            END
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_development_timeline_data() -> pd.DataFrame:
    """Development delivery dates + SF + submarket for scatter chart."""
    sql = """
        SELECT
            d.project_name,
            d.developer,
            d.municipality,
            d.expected_delivery,
            d.square_feet,
            d.submarket,
            d.status,
            d.building_type,
            CASE
                WHEN d.expected_delivery IS NULL                                  THEN 'TBD'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 0       THEN 'Overdue'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 90      THEN 'Imminent'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 180     THEN 'Near-term'
                WHEN julianday(d.expected_delivery) - julianday('now') <= 365     THEN 'Mid-term'
                ELSE                                                                   'Long-term'
            END AS delivery_phase
        FROM developments d
        WHERE d.status NOT IN ('delivered', 'cancelled')
          AND d.expected_delivery IS NOT NULL
        ORDER BY d.expected_delivery
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_submarket_supply_pipeline() -> pd.DataFrame:
    """SF under construction / approved / filed per submarket."""
    sql = """
        SELECT
            d.submarket,
            SUM(CASE WHEN d.status = 'under_construction' THEN d.square_feet ELSE 0 END) AS under_construction_sf,
            SUM(CASE WHEN d.status = 'approved'           THEN d.square_feet ELSE 0 END) AS approved_sf,
            SUM(CASE WHEN d.status IN ('filed','rumored') THEN d.square_feet ELSE 0 END) AS planned_sf,
            SUM(d.square_feet) AS total_pipeline_sf,
            COUNT(*) AS project_count
        FROM developments d
        WHERE d.status NOT IN ('delivered', 'cancelled')
          AND d.submarket IS NOT NULL
        GROUP BY d.submarket
        ORDER BY total_pipeline_sf DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_unique_developers() -> list[str]:
    """Distinct developers for the filter dropdown."""
    sql = """
        SELECT DISTINCT developer
        FROM developments
        WHERE developer IS NOT NULL AND developer != ''
        ORDER BY developer
    """
    conn = _conn()
    rows = conn.execute(sql).fetchall()
    conn.close()
    return [r[0] for r in rows]


def get_development_stats() -> dict:
    """Quick headline stats for the development tracker."""
    conn = _conn()
    total = conn.execute("SELECT COUNT(*) FROM developments WHERE status != 'cancelled'").fetchone()[0]
    under_const = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(square_feet),0) FROM developments WHERE status = 'under_construction'"
    ).fetchone()
    approved = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(square_feet),0) FROM developments WHERE status = 'approved'"
    ).fetchone()
    conn.close()
    return {
        "total": total,
        "under_construction_count": under_const[0],
        "under_construction_sf": under_const[1],
        "approved_count": approved[0],
        "approved_sf": approved[1],
    }


def get_supply_demand_match() -> pd.DataFrame:
    """Cross-reference: tenant demand vs new supply by submarket.

    Shows where tenants are looking for space and what's being built there.
    """
    sql = """
        SELECT
            COALESCE(demand.submarket, supply.submarket) AS submarket,
            COALESCE(demand.tenant_count, 0)             AS tenant_demand_count,
            COALESCE(demand.demand_sf, 0)                AS tenant_demand_sf,
            COALESCE(supply.project_count, 0)            AS supply_project_count,
            COALESCE(supply.supply_sf, 0)                AS supply_pipeline_sf
        FROM (
            SELECT
                l.target_submarket AS submarket,
                COUNT(*)           AS tenant_count,
                SUM(l.estimated_sf) AS demand_sf
            FROM leads l
            WHERE l.target_submarket IS NOT NULL
              AND l.score >= 20
            GROUP BY l.target_submarket
        ) demand
        FULL OUTER JOIN (
            SELECT
                d.submarket,
                COUNT(*)           AS project_count,
                SUM(d.square_feet) AS supply_sf
            FROM developments d
            WHERE d.status NOT IN ('delivered', 'cancelled')
              AND d.submarket IS NOT NULL
            GROUP BY d.submarket
        ) supply ON demand.submarket = supply.submarket
        ORDER BY COALESCE(demand.demand_sf, 0) DESC
    """
    # SQLite doesn't support FULL OUTER JOIN — use UNION approach
    sql = """
        SELECT
            submarket,
            SUM(tenant_count)  AS tenant_demand_count,
            SUM(demand_sf)     AS tenant_demand_sf,
            SUM(project_count) AS supply_project_count,
            SUM(supply_sf)     AS supply_pipeline_sf
        FROM (
            SELECT
                l.target_submarket AS submarket,
                COUNT(*)           AS tenant_count,
                SUM(l.estimated_sf) AS demand_sf,
                0 AS project_count,
                0 AS supply_sf
            FROM leads l
            WHERE l.target_submarket IS NOT NULL
              AND l.score >= 20
            GROUP BY l.target_submarket

            UNION ALL

            SELECT
                d.submarket,
                0 AS tenant_count,
                0 AS demand_sf,
                COUNT(*)           AS project_count,
                SUM(d.square_feet) AS supply_sf
            FROM developments d
            WHERE d.status NOT IN ('delivered', 'cancelled')
              AND d.submarket IS NOT NULL
            GROUP BY d.submarket
        )
        GROUP BY submarket
        ORDER BY tenant_demand_sf DESC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_development_csv(
    status: str | None = None,
    submarket: str | None = None,
) -> str:
    """Export developments as CSV."""
    sql = """
        SELECT
            d.project_name       AS "Project",
            d.developer          AS "Developer",
            d.municipality       AS "Municipality",
            d.address            AS "Address",
            d.submarket          AS "Submarket",
            d.square_feet        AS "Square Feet",
            d.building_type      AS "Type",
            d.status             AS "Status",
            d.expected_delivery  AS "Expected Delivery",
            d.clear_height_ft    AS "Clear Height (ft)",
            d.dock_doors         AS "Dock Doors",
            d.trailer_parking    AS "Trailer Parking",
            d.permit_number      AS "Permit #",
            d.zoning_case        AS "Zoning Case",
            d.source             AS "Source",
            d.notes              AS "Notes"
        FROM developments d
        WHERE d.status != 'cancelled'
    """
    params: list = []
    if status:
        sql += " AND d.status = ?"
        params.append(status)
    if submarket:
        sql += " AND d.submarket = ?"
        params.append(submarket)
    sql += " ORDER BY d.expected_delivery ASC"

    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=params)
    return df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Deal Analyzer -- market rent lookup
# ---------------------------------------------------------------------------

@_cache(ttl=300)
def get_market_rents_by_submarket() -> pd.DataFrame:
    """Latest asking rent per submarket from the most recent market report.

    Returns: submarket, asking_rent_psf, vacancy_rate_pct, quarter
    """
    sql = """
        SELECT
            sm.submarket,
            sm.asking_rent_psf,
            sm.vacancy_rate_pct,
            mr.quarter
        FROM submarket_metrics sm
        JOIN market_reports mr ON mr.id = sm.report_id
        WHERE mr.id = (SELECT id FROM market_reports ORDER BY quarter DESC LIMIT 1)
          AND sm.submarket != 'OVERALL'
          AND sm.asking_rent_psf IS NOT NULL
        ORDER BY sm.submarket
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


# ---------------------------------------------------------------------------
# Lease Import Runs
# ---------------------------------------------------------------------------

def get_import_runs(limit: int = 10) -> pd.DataFrame:
    """Last N lease import runs, newest first."""
    sql = """
        SELECT id, filename, source, rows_total, rows_inserted,
               rows_updated, rows_failed, started_at, finished_at, notes
        FROM lease_import_runs
        ORDER BY started_at DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(limit,))


def get_import_errors(run_id: int) -> pd.DataFrame:
    """All errors for a specific import run."""
    sql = """
        SELECT id, row_number, raw_row_json, error_message, created_at
        FROM lease_import_errors
        WHERE run_id = ?
        ORDER BY row_number
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(run_id,))


# ---------------------------------------------------------------------------
# CRM-Lite: contacts, activities, follow-ups
# ---------------------------------------------------------------------------

def get_contacts_for_company(company_id: int) -> pd.DataFrame:
    """All contacts for a company."""
    sql = """
        SELECT id, name, title, phone, email, is_primary, notes, created_at, updated_at
        FROM contacts
        WHERE company_id = ?
        ORDER BY is_primary DESC, name
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id,))


def get_activities_for_company(company_id: int, limit: int = 50) -> pd.DataFrame:
    """Activity log for a company, newest first."""
    sql = """
        SELECT
            a.id, a.activity_type, a.subject, a.detail, a.outcome,
            a.activity_date,
            c.name AS contact_name
        FROM activities a
        LEFT JOIN contacts c ON c.id = a.contact_id
        WHERE a.company_id = ?
        ORDER BY a.activity_date DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id, limit))


def get_follow_ups_for_company(company_id: int, include_completed: bool = False) -> pd.DataFrame:
    """Follow-ups for a company."""
    sql = """
        SELECT
            f.id, f.due_date, f.action, f.priority, f.completed,
            f.completed_at, f.notes,
            c.name AS contact_name
        FROM follow_ups f
        LEFT JOIN contacts c ON c.id = f.contact_id
        WHERE f.company_id = ?
    """
    if not include_completed:
        sql += " AND f.completed = FALSE"
    sql += " ORDER BY f.completed ASC, f.due_date ASC"
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id,))


def get_all_pending_follow_ups() -> pd.DataFrame:
    """All pending follow-ups across all companies, for the executive brief."""
    sql = """
        SELECT
            f.id, f.company_id, f.due_date, f.action, f.priority, f.notes,
            co.name AS company_name,
            c.name AS contact_name,
            l.score,
            CAST(julianday(f.due_date) - julianday('now') AS INTEGER) AS days_until_due
        FROM follow_ups f
        JOIN companies co ON co.id = f.company_id
        LEFT JOIN contacts c ON c.id = f.contact_id
        LEFT JOIN leads l ON l.company_id = f.company_id
        WHERE f.completed = FALSE
        ORDER BY f.due_date ASC
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn)


def get_recent_activities(limit: int = 20) -> pd.DataFrame:
    """Recent activities across all companies, for executive brief."""
    sql = """
        SELECT
            a.id, a.activity_type, a.subject, a.outcome, a.activity_date,
            co.name AS company_name,
            c.name AS contact_name,
            l.score
        FROM activities a
        JOIN companies co ON co.id = a.company_id
        LEFT JOIN contacts c ON c.id = a.contact_id
        LEFT JOIN leads l ON l.company_id = a.company_id
        ORDER BY a.activity_date DESC
        LIMIT ?
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(limit,))


# ---------------------------------------------------------------------------
# Executive Brief aggregate queries
# ---------------------------------------------------------------------------

@_cache(ttl=120)
def get_executive_brief_data() -> dict:
    """Aggregate data for the executive brief page."""
    conn = _conn()

    # Total leads by tier
    tiers = conn.execute("""
        SELECT
            SUM(CASE WHEN score >= 80 THEN 1 ELSE 0 END) AS hot,
            SUM(CASE WHEN score >= 60 AND score < 80 THEN 1 ELSE 0 END) AS strong,
            SUM(CASE WHEN score >= 40 AND score < 60 THEN 1 ELSE 0 END) AS medium,
            SUM(CASE WHEN score >= 20 AND score < 40 THEN 1 ELSE 0 END) AS watchlist,
            COUNT(*) AS total
        FROM leads WHERE score >= 20
    """).fetchone()

    # Leads by status
    status_counts = conn.execute("""
        SELECT status, COUNT(*) AS count
        FROM leads WHERE score >= 20
        GROUP BY status
    """).fetchall()

    # Top 10 leads with intel
    top_leads = conn.execute("""
        SELECT
            c.name, l.score, l.signal_count, l.status,
            l.confidence_tier, l.intelligence_summary,
            l.estimated_sf, l.timeline, l.target_submarket,
            l.market_region, l.last_signal_date
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        WHERE l.score >= 20
        ORDER BY l.score DESC
        LIMIT 10
    """).fetchall()

    # Leads by region
    region_counts = conn.execute("""
        SELECT
            COALESCE(market_region, 'Unassigned') AS region,
            COUNT(*) AS count,
            ROUND(AVG(score), 1) AS avg_score,
            COALESCE(SUM(estimated_sf), 0) AS total_sf
        FROM leads
        WHERE score >= 20
        GROUP BY market_region
        ORDER BY count DESC
    """).fetchall()

    # Upcoming lease expirations (next 12 months)
    upcoming_leases = conn.execute("""
        SELECT COUNT(*) AS count, COALESCE(SUM(square_feet), 0) AS total_sf
        FROM lease_expirations
        WHERE julianday(lease_end) - julianday('now') BETWEEN 0 AND 365
    """).fetchone()

    # Pipeline developments under construction
    pipeline = conn.execute("""
        SELECT COUNT(*) AS count, COALESCE(SUM(square_feet), 0) AS total_sf
        FROM developments
        WHERE status IN ('under_construction', 'approved')
    """).fetchone()

    # Activity stats (last 7 days, 30 days)
    activity_7d = conn.execute("""
        SELECT COUNT(*) FROM activities
        WHERE activity_date >= DATE('now', '-7 days')
    """).fetchone()[0]

    activity_30d = conn.execute("""
        SELECT COUNT(*) FROM activities
        WHERE activity_date >= DATE('now', '-30 days')
    """).fetchone()[0]

    # Follow-ups overdue
    overdue = conn.execute("""
        SELECT COUNT(*) FROM follow_ups
        WHERE completed = FALSE AND due_date < DATE('now')
    """).fetchone()[0]

    # Follow-ups due this week
    due_this_week = conn.execute("""
        SELECT COUNT(*) FROM follow_ups
        WHERE completed = FALSE AND due_date BETWEEN DATE('now') AND DATE('now', '+7 days')
    """).fetchone()[0]

    # Confidence breakdown
    confidence = conn.execute("""
        SELECT
            COALESCE(confidence_tier, 'unscored') AS tier,
            COUNT(*) AS count
        FROM leads WHERE score >= 20
        GROUP BY confidence_tier
    """).fetchall()

    conn.close()

    return {
        "tiers": dict(tiers) if tiers else {},
        "status_counts": {r["status"]: r["count"] for r in status_counts},
        "top_leads": [dict(r) for r in top_leads],
        "region_counts": [dict(r) for r in region_counts],
        "upcoming_leases": dict(upcoming_leases) if upcoming_leases else {},
        "pipeline": dict(pipeline) if pipeline else {},
        "activity_7d": activity_7d,
        "activity_30d": activity_30d,
        "overdue_follow_ups": overdue,
        "due_this_week": due_this_week,
        "confidence": {r["tier"]: r["count"] for r in confidence},
    }


# ---------------------------------------------------------------------------
# Hiring Surge queries
# ---------------------------------------------------------------------------

@_cache(ttl=120)
def get_surge_signals(limit: int = 50) -> pd.DataFrame:
    """Active HIRING_SURGE signals with company info and parsed metrics."""
    sql = """
        SELECT
            s.id,
            s.company_id,
            c.name          AS company_name,
            c.industry,
            s.detail,
            s.weight,
            s.created_at AS detected_at,
            l.score,
            l.status
        FROM signals s
        JOIN companies c ON c.id = s.company_id
        LEFT JOIN leads l ON l.company_id = s.company_id
        WHERE s.signal_type = 'HIRING_SURGE'
        ORDER BY s.created_at DESC
        LIMIT ?
    """
    with _conn() as conn:
        df = pd.read_sql_query(sql, conn, params=(limit,))

    # Parse metrics from detail string: "HIRING_SURGE: V30=18, MoM=+42%, z=2.3, vel=+5/wk"
    if not df.empty and "detail" in df.columns:
        import re
        for col, pattern in [
            ("v30", r"V30=(\d+)"),
            ("mom_pct", r"MoM=\+?([\d.]+)%"),
            ("zscore", r"z=([\d.]+)"),
            ("velocity", r"vel=\+?([\d.]+)/wk"),
        ]:
            df[col] = df["detail"].str.extract(pattern, expand=False).astype(float)

    return df


@_cache(ttl=120)
def get_daily_rollup_chart(company_id: int, days: int = 90) -> pd.DataFrame:
    """Daily rollup rows for charting a single company's posting trend."""
    sql = """
        SELECT post_date, count, wh_count, mgr_count, exec_count
        FROM job_posting_daily
        WHERE company_id = ?
          AND post_date >= DATE('now', ?)
        ORDER BY post_date
    """
    with _conn() as conn:
        return pd.read_sql_query(sql, conn, params=(company_id, f"-{days} days"))


def get_overall_market_rent() -> dict | None:
    """Latest OVERALL asking rent and vacancy from the most recent report.

    Returns: {asking_rent_psf, vacancy_rate_pct, quarter} or None.
    """
    sql = """
        SELECT
            sm.asking_rent_psf,
            sm.vacancy_rate_pct,
            mr.quarter
        FROM submarket_metrics sm
        JOIN market_reports mr ON mr.id = sm.report_id
        WHERE mr.id = (SELECT id FROM market_reports ORDER BY quarter DESC LIMIT 1)
          AND sm.submarket = 'OVERALL'
    """
    conn = _conn()
    row = conn.execute(sql).fetchone()
    conn.close()
    if row:
        return {
            "asking_rent_psf": row[0],
            "vacancy_rate_pct": row[1],
            "quarter": row[2],
        }
    return None


# ---------------------------------------------------------------------------
# What changed since last visit (delta view)
# ---------------------------------------------------------------------------

@_cache(ttl=60)
def get_new_signals_since(since_hours: int = 24) -> pd.DataFrame:
    """
    Signals created within the last `since_hours` hours.

    Returns: company_name, signal_type, weight, detail, created_at
    """
    sql = """
        SELECT
            c.name          AS company_name,
            s.signal_type,
            s.weight,
            s.detail,
            s.created_at
        FROM signals s
        JOIN companies c ON c.id = s.company_id
        WHERE s.created_at >= datetime('now', :offset)
        ORDER BY s.created_at DESC
    """
    conn = _conn()
    df = pd.read_sql_query(sql, conn, params={"offset": f"-{since_hours} hours"})
    conn.close()
    return df


@_cache(ttl=60)
def get_score_movers(since_hours: int = 24, limit: int = 20) -> pd.DataFrame:
    """
    Companies whose lead score changed (up or down) in the last `since_hours` hours.

    Joins the current score against score as of `since_hours` ago by looking at
    the pipeline_runs timestamps to find the most recent pre-cutoff score snapshot.

    Because we don't store score history, we approximate:
    companies re-scored within the window whose signal mix has recently changed
    (new signals created in the window → likely movers).

    Returns: company_name, score, signal_count, new_signal_count, last_signal_date
    """
    sql = """
        SELECT
            c.name          AS company_name,
            l.score,
            l.signal_count,
            l.last_signal_date,
            COUNT(s_new.id) AS new_signal_count
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        LEFT JOIN signals s_new
            ON s_new.company_id = l.company_id
           AND s_new.created_at >= datetime('now', :offset)
        GROUP BY l.company_id
        HAVING new_signal_count > 0
        ORDER BY new_signal_count DESC, l.score DESC
        LIMIT :lim
    """
    conn = _conn()
    df = pd.read_sql_query(sql, conn, params={"offset": f"-{since_hours} hours", "lim": limit})
    conn.close()
    return df
