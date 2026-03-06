"""
radar/collectors/permits/permits_collector.py

Collects Chicago building permit filings for warehouse and distribution work.

Companies pulling permits for warehouse/distribution facility work are actively
expanding or renovating their operations — a high-confidence expansion signal.

Data source: Chicago Data Portal — Building Permits dataset (Socrata JSON API)
  https://data.cityofchicago.org/resource/ydr8-5enu.json

Inserts into: news_mentions (source='building_permit')
  The news_processor picks these up and classifies them as 'expansion_permit' events.
  The expansion_signals module then fires EXPANSION_PERMIT signals.

Deduplication: by permit number (stable per filing)
"""

import hashlib
import logging
from datetime import date, datetime
from typing import Optional

import requests

from radar.db.database import insert_news_mention

logger = logging.getLogger(__name__)

PERMITS_API_URL = "https://data.cityofchicago.org/resource/ydr8-5enu.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; WarehouseTenantRadar/1.0; "
        "research tool for industrial real estate)"
    )
}

# Work type / description keywords indicating warehouse or distribution use
WAREHOUSE_KEYWORDS = [
    "warehouse", "distribution", "fulfillment", "logistics",
    "storage facility", "cold storage", "refrigerated",
    "loading dock", "dock leveler", "freight",
    "industrial", "manufacturing", "assembly",
    "mezzanine", "racking", "conveyor",
]

# Minimum permit valuation to bother recording (filters noise renovations)
MIN_PERMIT_VALUE = 50_000.0

# How many permits to fetch per API call (Socrata default limit = 1000)
PAGE_LIMIT = 1000

# How many days back to look for permits
LOOKBACK_DAYS = 90


def _make_url(permit_number: str) -> str:
    """Generate a stable dedup URL from permit number."""
    key = f"building_permit:{permit_number}"
    return f"https://data.cityofchicago.org/permits/{hashlib.md5(key.encode()).hexdigest()}"


def _is_warehouse_permit(work_description: str, permit_type: str) -> bool:
    """Return True if the permit looks like warehouse/distribution work."""
    text = (work_description + " " + permit_type).lower()
    return any(kw in text for kw in WAREHOUSE_KEYWORDS)


def _parse_value(val_str) -> float:
    """Parse permit valuation to float, returning 0.0 on failure."""
    if not val_str:
        return 0.0
    try:
        return float(str(val_str).replace(",", "").replace("$", "").strip())
    except (ValueError, TypeError):
        return 0.0


def _parse_date(date_str: str) -> Optional[date]:
    """Parse Socrata ISO date strings."""
    if not date_str:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_str[:26], fmt).date()
        except ValueError:
            continue
    return None


def _fetch_permits(lookback_days: int = LOOKBACK_DAYS) -> list[dict]:
    """
    Fetch recent warehouse-related building permits from Chicago Data Portal.

    Uses Socrata SoQL to filter by issue date and order by most recent.
    Returns raw JSON records.
    """
    from datetime import timedelta
    cutoff = (date.today() - timedelta(days=lookback_days)).isoformat()

    params = {
        "$limit": PAGE_LIMIT,
        "$order": "issue_date DESC",
        "$where": f"issue_date >= '{cutoff}T00:00:00.000'",
        "$select": ",".join([
            "permit_",          # permit number
            "permit_type",
            "work_description",
            "contact_1_name",   # applicant / company name
            "contact_1_city",
            "contact_1_state",
            "street_number",
            "street_direction",
            "street_name",
            "issue_date",
            "reported_cost",
        ]),
    }

    try:
        resp = requests.get(PERMITS_API_URL, params=params, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.warning("Permits collector: failed to fetch permits: %s", exc)
        return []


def run() -> int:
    """
    Fetch Chicago building permits and insert warehouse-related ones.

    Returns count of new permits inserted.
    """
    logger.info("Permits collector: fetching Chicago building permits...")
    records = _fetch_permits()

    if not records:
        logger.warning("Permits collector: no records returned from API.")
        return 0

    logger.info("Permits collector: %d raw permits fetched, filtering...", len(records))

    inserted = 0
    skipped_type = 0
    skipped_value = 0

    for rec in records:
        work_desc   = rec.get("work_description", "") or ""
        permit_type = rec.get("permit_type", "") or ""

        # Filter to warehouse-related work
        if not _is_warehouse_permit(work_desc, permit_type):
            skipped_type += 1
            continue

        # Filter by minimum valuation
        value = _parse_value(rec.get("reported_cost"))
        if value < MIN_PERMIT_VALUE:
            skipped_value += 1
            continue

        permit_number = rec.get("permit_", "") or rec.get("id", "")
        company_name  = rec.get("contact_1_name", "") or "UNKNOWN"
        issue_date    = _parse_date(rec.get("issue_date", "")) or date.today()

        # Build address
        parts = [
            rec.get("street_number", ""),
            rec.get("street_direction", ""),
            rec.get("street_name", ""),
        ]
        address = " ".join(p for p in parts if p).strip()
        location = address or rec.get("contact_1_city", "Chicago")

        # Build headline
        value_str = f"${value:,.0f}" if value else ""
        desc_short = work_desc[:80] + ("..." if len(work_desc) > 80 else "")
        headline = (
            f"Building Permit: {company_name} — {permit_type}"
            f"{', ' + value_str if value_str else ''}"
            f" at {location} ({issue_date})"
            f" — {desc_short}"
        )

        url = _make_url(permit_number or f"{company_name}:{issue_date}")

        new_id = insert_news_mention(
            company_name=company_name,
            headline=headline,
            source="building_permit",
            url=url,
            published_date=issue_date,
        )

        if new_id is not None:
            inserted += 1
            logger.debug(
                "  PERMIT  %s  %s  value=%s  date=%s",
                company_name, location, value_str, issue_date,
            )

    logger.info(
        "Permits collector: %d new permits inserted  (skipped: %d non-warehouse, %d low-value).",
        inserted, skipped_type, skipped_value,
    )
    return inserted
