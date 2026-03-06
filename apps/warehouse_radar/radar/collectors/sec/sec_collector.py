"""
radar/collectors/sec/sec_collector.py

Collects SEC EDGAR 8-K filings mentioning warehouse/distribution expansion
in Illinois and the Midwest.

Companies filing 8-Ks about new DCs, fulfillment centers, or logistics
capacity are public-company expansion signals — typically 3-18 month lead
time before a lease commitment.

Data source: SEC EDGAR Full-Text Search API (free, no auth required)
  https://efts.sec.gov/LATEST/search-index?q=...&forms=8-K

Inserts into: news_mentions (source='sec_filing')
  The news_processor picks these up and classifies them as 'corporate_expansion' events.
  The expansion_signals module then fires CORPORATE_EXPANSION signals.

Deduplication: by accession number (stable per filing)
"""

import hashlib
import logging
import time
from datetime import date, timedelta
from typing import Optional

import requests

from radar.db.database import insert_news_mention

logger = logging.getLogger(__name__)

EDGAR_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"

HEADERS = {
    "User-Agent": (
        "WarehouseTenantRadar/1.0 research@warehousetenantintel.com "
        "(industrial real estate research tool)"
    ),
    "Accept": "application/json",
}

# How many days back to look for filings
LOOKBACK_DAYS = 90

# Max results per query
PAGE_SIZE = 20

# Search queries: (query_string, geo_context)
# Each query targets a specific expansion keyword + Illinois/Midwest geography
QUERIES = [
    ('"distribution center" "Chicago"',       "Chicago"),
    ('"distribution center" "Illinois"',      "Illinois"),
    ('"fulfillment center" "Illinois"',       "Illinois"),
    ('"warehouse" "Chicagoland"',             "Chicagoland"),
    ('"logistics facility" "Illinois"',       "Illinois"),
    ('"warehouse expansion" "Midwest"',       "Midwest"),
    ('"distribution network" "Illinois"',     "Illinois"),
    ('"fulfillment center" "Chicago"',        "Chicago"),
]


def _make_url(accession_no: str) -> str:
    """Generate a stable dedup URL from the EDGAR accession number."""
    clean = accession_no.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{clean}"


def _fetch_filings(query: str, cutoff: str) -> list[dict]:
    """
    Query EDGAR full-text search for 8-K filings matching the query since cutoff.

    Returns list of hit dicts from the EDGAR response.
    """
    params = {
        "q": query,
        "forms": "8-K",
        "dateRange": "custom",
        "startdt": cutoff,
        "from": "0",
        "size": str(PAGE_SIZE),
    }

    try:
        resp = requests.get(
            EDGAR_SEARCH_URL,
            params=params,
            headers=HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        hits = data.get("hits", {}).get("hits", [])
        return hits
    except Exception as exc:
        logger.warning("SEC collector: query '%s' failed: %s", query[:50], exc)
        return []


def run() -> int:
    """
    Fetch SEC 8-K filings mentioning warehouse/distribution in Illinois/Midwest.

    Returns count of new filings inserted.
    """
    logger.info("SEC collector: fetching EDGAR 8-K filings...")
    cutoff = (date.today() - timedelta(days=LOOKBACK_DAYS)).isoformat()

    seen_accessions: set[str] = set()
    inserted = 0

    for query, geo_label in QUERIES:
        hits = _fetch_filings(query, cutoff)
        logger.debug("  Query %r → %d hits", query[:50], len(hits))

        for hit in hits:
            source = hit.get("_source", {})
            # EDGAR uses 'adsh' for accession number
            accession_no = source.get("adsh", "") or hit.get("_id", "").split(":")[0]
            if not accession_no:
                continue

            # Filter by date — only include filings on or after cutoff
            file_date_str = source.get("file_date", "") or ""
            if file_date_str and file_date_str[:10] < cutoff:
                continue

            # Deduplicate within this run
            if accession_no in seen_accessions:
                continue
            seen_accessions.add(accession_no)

            # EDGAR uses 'display_names' list for entity names
            display_names = source.get("display_names", [])
            if display_names:
                company_name = display_names[0]
                # Strip CIK annotation like "Company Name (CIK 0001234567)"
                if " (CIK" in company_name:
                    company_name = company_name.split(" (CIK")[0].strip()
            else:
                company_name = "UNKNOWN"

            # EDGAR uses 'root_forms' for the parent form type
            root_forms = source.get("root_forms", [])
            form_type = root_forms[0] if root_forms else (source.get("form", "8-K") or "8-K")

            # Parse filing date
            try:
                filing_date = date.fromisoformat(file_date_str[:10]) if file_date_str else date.today()
            except ValueError:
                filing_date = date.today()

            headline = (
                f"SEC {form_type}: {company_name} — filing references "
                f"{geo_label} warehouse/distribution activity ({filing_date})"
            )

            url = _make_url(accession_no)

            new_id = insert_news_mention(
                company_name=company_name,
                headline=headline,
                source="sec_filing",
                url=url,
                published_date=filing_date,
            )

            if new_id is not None:
                inserted += 1
                logger.debug(
                    "  SEC FILING  %s  %s  accession=%s",
                    company_name, filing_date, accession_no,
                )

        # Be polite to SEC servers — brief pause between queries
        time.sleep(0.5)

    logger.info("SEC collector: %d new filings inserted.", inserted)
    return inserted
