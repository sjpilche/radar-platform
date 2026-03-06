"""
radar/collectors/bls/bls_collector.py

Collects Bureau of Labor Statistics QCEW (Quarterly Census of Employment & Wages)
data for warehouse/logistics industries in Illinois counties.

Free API, no auth required. Detects QoQ employment growth > 5% as INDUSTRY_GROWTH
signals at the county/industry level.

Data source: BLS QCEW API
  https://data.bls.gov/cew/data/api/YEAR/QTR/industry/NAICS.csv

Target NAICS codes:
  493  - Warehousing and Storage
  484  - Truck Transportation
  488  - Support Activities for Transportation

Target counties (FIPS):
  17031 - Cook       17197 - Will       17043 - DuPage
  17089 - Kane       17097 - Lake       17093 - Kendall

Inserts into: signals (INDUSTRY_GROWTH) via company_events
"""

import csv
import io
import logging
from datetime import date

import requests

from radar.db.database import get_connection

logger = logging.getLogger(__name__)

BLS_QCEW_URL = "https://data.bls.gov/cew/data/api/{year}/{qtr}/industry/{naics}.csv"

HEADERS = {
    "User-Agent": "WarehouseTenantRadar/1.0 (industrial real estate research tool)"
}

# NAICS codes for warehouse/logistics industries
TARGET_NAICS = {
    "493": "Warehousing & Storage",
    "484": "Truck Transportation",
    "488": "Transport Support Activities",
}

# Illinois county FIPS -> name and submarket
TARGET_COUNTIES = {
    "17031": ("Cook County", "Chicago South"),
    "17197": ("Will County", "I-80 Corridor"),
    "17043": ("DuPage County", "DuPage"),
    "17089": ("Kane County", "Western Kane"),
    "17097": ("Lake County", "Lake County"),
    "17093": ("Kendall County", "I-55 Corridor"),
}

# Minimum QoQ growth percentage to trigger a signal
GROWTH_THRESHOLD_PCT = 5.0


def _get_latest_quarters() -> list[tuple[int, int]]:
    """Return the two most recent QCEW quarters (year, qtr) to compare.

    QCEW data lags ~6 months, so we look back from current date.
    """
    today = date.today()
    # Current quarter minus 2 (for lag) and minus 3 (previous)
    year = today.year
    month = today.month
    current_qtr = (month - 1) // 3 + 1

    # Go back 2 quarters for latest available data
    q2_year, q2_qtr = year, current_qtr - 2
    if q2_qtr <= 0:
        q2_qtr += 4
        q2_year -= 1

    q1_year, q1_qtr = q2_year, q2_qtr - 1
    if q1_qtr <= 0:
        q1_qtr += 4
        q1_year -= 1

    return [(q1_year, q1_qtr), (q2_year, q2_qtr)]


def _fetch_qcew_data(year: int, qtr: int, naics: str) -> list[dict]:
    """Fetch QCEW CSV for a given year/quarter/NAICS. Returns parsed rows."""
    url = BLS_QCEW_URL.format(year=year, qtr=qtr, naics=naics)

    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 404:
            logger.debug("BLS QCEW: no data for %d Q%d NAICS %s", year, qtr, naics)
            return []
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("BLS QCEW fetch failed for %d Q%d NAICS %s: %s", year, qtr, naics, exc)
        return []

    reader = csv.DictReader(io.StringIO(resp.text))
    rows = []
    for row in reader:
        area_fips = row.get("area_fips", "")
        if area_fips in TARGET_COUNTIES:
            rows.append(row)
    return rows


def _employment_by_county(rows: list[dict]) -> dict[str, int]:
    """Extract total employment by county FIPS from QCEW rows."""
    result = {}
    for row in rows:
        fips = row.get("area_fips", "")
        # own_code=0 is "all ownerships" (total)
        if row.get("own_code", "") != "0":
            continue
        try:
            emp = int(row.get("month3_emplvl", 0) or 0)
            result[fips] = result.get(fips, 0) + emp
        except (ValueError, TypeError):
            continue
    return result


def run() -> int:
    """Fetch BLS QCEW data, detect QoQ employment growth, insert signals.

    Returns count of INDUSTRY_GROWTH signals inserted.
    """
    logger.info("BLS QCEW collector: checking employment trends...")

    quarters = _get_latest_quarters()
    if len(quarters) < 2:
        logger.warning("BLS QCEW: could not determine quarters to compare.")
        return 0

    (q1_year, q1_qtr), (q2_year, q2_qtr) = quarters
    logger.info("  Comparing %dQ%d vs %dQ%d", q1_year, q1_qtr, q2_year, q2_qtr)

    inserted = 0

    for naics, industry_name in TARGET_NAICS.items():
        q1_rows = _fetch_qcew_data(q1_year, q1_qtr, naics)
        q2_rows = _fetch_qcew_data(q2_year, q2_qtr, naics)

        q1_emp = _employment_by_county(q1_rows)
        q2_emp = _employment_by_county(q2_rows)

        for fips, (county_name, submarket) in TARGET_COUNTIES.items():
            prev = q1_emp.get(fips, 0)
            curr = q2_emp.get(fips, 0)

            if prev <= 0 or curr <= 0:
                continue

            growth_pct = ((curr - prev) / prev) * 100

            if growth_pct >= GROWTH_THRESHOLD_PCT:
                logger.info(
                    "  GROWTH: %s %s — %s: +%.1f%% (%d -> %d)",
                    county_name, industry_name, submarket, growth_pct, prev, curr,
                )

                detail = (
                    f"{industry_name} employment in {county_name} grew "
                    f"{growth_pct:.1f}% QoQ ({prev:,} -> {curr:,} workers) "
                    f"in {q2_year}Q{q2_qtr} — {submarket} submarket"
                )

                _insert_industry_growth_signal(
                    submarket=submarket,
                    detail=detail,
                    naics=naics,
                    county=county_name,
                    growth_pct=growth_pct,
                )
                inserted += 1

    logger.info("BLS QCEW collector: %d industry growth signals inserted.", inserted)
    return inserted


def _insert_industry_growth_signal(
    submarket: str,
    detail: str,
    naics: str,
    county: str,
    growth_pct: float,
) -> None:
    """Insert an INDUSTRY_GROWTH signal into the signals table.

    Since this is a market-level signal (not company-specific), we attach it
    to a synthetic 'market' company or skip if no companies are in that submarket.
    """
    from radar.config import SIGNAL_WEIGHTS

    weight = SIGNAL_WEIGHTS.get("INDUSTRY_GROWTH", 8)
    week_bucket = date.today().strftime("%Y-W%W")

    with get_connection() as conn:
        # Find companies in this submarket to attach the signal to
        rows = conn.execute(
            """SELECT l.company_id FROM leads l
               WHERE l.target_submarket = ? AND l.score > 0
               LIMIT 20""",
            (submarket,),
        ).fetchall()

        if not rows:
            # No companies in this submarket, store as a note but don't create signals
            logger.debug("  No companies in %s submarket, skipping signal", submarket)
            return

        for row in rows:
            company_id = row[0]
            # Deduplicate: one INDUSTRY_GROWTH per company per week
            existing = conn.execute(
                "SELECT id FROM signals WHERE company_id = ? AND signal_type = ? AND week_bucket = ?",
                (company_id, "INDUSTRY_GROWTH", week_bucket),
            ).fetchone()

            if existing:
                continue

            conn.execute(
                """INSERT INTO signals (company_id, signal_type, weight, detail, week_bucket)
                   VALUES (?, 'INDUSTRY_GROWTH', ?, ?, ?)""",
                (company_id, weight, detail, week_bucket),
            )
