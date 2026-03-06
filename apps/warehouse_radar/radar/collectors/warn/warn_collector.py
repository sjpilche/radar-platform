"""
radar/collectors/warn/warn_collector.py

Collects Illinois WARN Act (Worker Adjustment and Retraining Notification) filings.

WARN filings indicate mass layoffs or plant closures — companies restructuring
their workforce frequently need to consolidate into a new, more efficient facility.

Data source: Illinois IDES public WARN notice page
  https://www.ides.illinois.gov/workforce/layoffs-closings.html

Inserts into: news_mentions (source='warn_act')
  The news_processor picks these up and classifies them as 'workforce_restructuring' events.
  The expansion_signals module then fires WORKFORCE_RESTRUCTURING signals.

Deduplication: by URL (IDES page anchor + company+date hash)
"""

import hashlib
import logging
import re
import time
from datetime import date, datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup

from radar.db.database import insert_news_mention

logger = logging.getLogger(__name__)

# Primary and fallback URLs for IDES WARN page
WARN_URLS = [
    "https://www.ides.illinois.gov/workforce/layoffs-closings.html",
    "https://www.ides.illinois.gov/resources/labor-market-information/warn-act.html",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; WarehouseTenantRadar/1.0; "
        "research tool for industrial real estate)"
    )
}

# Keywords indicating warehouse/logistics/distribution operations — higher priority
WAREHOUSE_KEYWORDS = [
    "warehouse", "distribution", "fulfillment", "logistics",
    "manufacturing", "industrial", "plant", "facility",
    "assembly", "packaging", "freight", "shipping",
]


def _make_url(company: str, notice_date: str) -> str:
    """Generate a stable dedup URL from company + date."""
    key = f"warn_act:{company}:{notice_date}"
    return f"https://www.ides.illinois.gov/warn/{hashlib.md5(key.encode()).hexdigest()}"


def _parse_date(date_str: str) -> Optional[date]:
    """Parse common WARN notice date formats."""
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%B %d, %Y", "%m-%d-%Y"):
        try:
            return datetime.strptime(date_str.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _fetch_warn_page() -> Optional[str]:
    """Fetch the Illinois WARN notice page HTML, trying fallback URLs."""
    for url in WARN_URLS:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            if len(resp.text) < 500:
                logger.warning("WARN collector: page at %s too short (%d bytes), trying next", url, len(resp.text))
                continue
            logger.info("WARN collector: fetched from %s", url)
            return resp.text
        except Exception as exc:
            logger.warning("WARN collector: failed to fetch %s: %s", url, exc)
    logger.error("WARN collector: all URLs failed.")
    return None


def _parse_notices(html: str) -> list[dict]:
    """
    Parse WARN notice table from IDES HTML page.

    The IDES page typically has a table with columns:
    Company | Location | Date | Employees Affected | Type

    Returns list of dicts: {company, location, notice_date, employees}
    """
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception as exc:
        logger.error("WARN collector: HTML parsing failed: %s", exc)
        return []

    notices = []

    # Try to find a table with WARN data
    tables = soup.find_all("table")
    if not tables:
        logger.warning("WARN collector: no <table> elements found on page. Layout may have changed.")
        return []

    warn_table_found = False

    for table in tables:
        try:
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue

            # Check if this looks like a WARN table by header content
            header_row = rows[0]
            header_text = header_row.get_text().lower()
            if not any(kw in header_text for kw in ["company", "employer", "firm"]):
                continue

            warn_table_found = True

            # Parse header columns
            headers = [th.get_text(strip=True).lower() for th in header_row.find_all(["th", "td"])]

            if len(headers) < 2:
                logger.warning("WARN collector: table found but fewer than 2 columns. Headers: %s", headers)
                continue

            # Find column indices
            company_col = next((i for i, h in enumerate(headers) if "company" in h or "employer" in h or "firm" in h), 0)
            location_col = next((i for i, h in enumerate(headers) if "location" in h or "city" in h or "address" in h), 1)
            date_col = next((i for i, h in enumerate(headers) if "date" in h), 2)
            emp_col = next((i for i, h in enumerate(headers) if "employee" in h or "worker" in h or "affected" in h), 3)

            parse_errors = 0
            for row in rows[1:]:
                cells = row.find_all(["td", "th"])
                if len(cells) < 2:
                    continue

                try:
                    company = cells[company_col].get_text(strip=True) if company_col < len(cells) else ""
                    location = cells[location_col].get_text(strip=True) if location_col < len(cells) else ""
                    date_str = cells[date_col].get_text(strip=True) if date_col < len(cells) else ""
                    employees = cells[emp_col].get_text(strip=True) if emp_col < len(cells) else ""
                except (IndexError, AttributeError) as exc:
                    parse_errors += 1
                    if parse_errors <= 3:
                        logger.debug("WARN collector: row parse error: %s", exc)
                    continue

                if not company or len(company) < 3:
                    continue

                notice_date = _parse_date(date_str) or date.today()

                notices.append({
                    "company": company,
                    "location": location,
                    "notice_date": notice_date,
                    "employees": employees,
                })

            if parse_errors > 3:
                logger.warning("WARN collector: %d row parse errors (showing first 3)", parse_errors)

        except Exception as exc:
            logger.error("WARN collector: error parsing table: %s", exc)
            continue

    if not warn_table_found:
        logger.warning(
            "WARN collector: found %d tables but none matched WARN format. "
            "Page structure may have changed.", len(tables)
        )

    return notices


def run() -> int:
    """
    Fetch and insert Illinois WARN notices.

    Returns count of new notices inserted.
    """
    logger.info("WARN collector: fetching Illinois WARN notices from IDES...")
    html = _fetch_warn_page()

    if not html:
        logger.warning("WARN collector: no page content returned. Skipping.")
        return 0

    notices = _parse_notices(html)

    if not notices:
        logger.info("WARN collector: no notices parsed from page (page structure may have changed).")
        return 0

    logger.info("WARN collector: found %d notices on page.", len(notices))

    inserted = 0
    for notice in notices:
        company = notice["company"]
        location = notice["location"]
        notice_date = notice["notice_date"]
        employees = notice["employees"]

        # Build a descriptive headline
        emp_part = f"{employees} employees" if employees else "workforce"
        headline = (
            f"WARN Act: {company} — {emp_part} affected"
            f"{', ' + location if location else ''}"
            f" ({notice_date})"
        )

        url = _make_url(company, str(notice_date))

        new_id = insert_news_mention(
            company_name=company,
            headline=headline,
            source="warn_act",
            url=url,
            published_date=notice_date,
        )

        if new_id is not None:
            inserted += 1
            logger.debug("  WARN  %s  %s  employees=%s", company, location, employees)

    logger.info("WARN collector: %d new notices inserted.", inserted)
    return inserted
