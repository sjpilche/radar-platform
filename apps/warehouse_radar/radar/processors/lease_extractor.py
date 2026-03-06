"""
radar/processors/lease_extractor.py

Scans SEC filing mentions (from news_mentions where source='sec_filing')
for lease-related language and attempts to extract lease expiry dates
and locations for auto-populating the lease_expirations table.

This is a best-effort extraction from filing headlines/descriptions.
Full 10-K/10-Q text parsing would require downloading the actual filings,
which is deferred. For now, we query EDGAR full-text search for lease terms
and create low-confidence lease records from the results.

Reads from:  EDGAR full-text search API (10-K, 10-Q forms)
Writes to:   lease_expirations (confidence='low', source='sec_filing')
"""

import logging
import re
import time
from datetime import date, timedelta
from typing import Optional

import requests

from radar.db.database import (
    get_connection,
    upsert_lease_expiration,
)

logger = logging.getLogger(__name__)

EDGAR_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"

HEADERS = {
    "User-Agent": (
        "WarehouseTenantRadar/1.0 research@warehousetenantintel.com "
        "(industrial real estate research tool)"
    ),
    "Accept": "application/json",
}

LOOKBACK_DAYS = 180
PAGE_SIZE = 20

# Queries targeting lease obligations in Illinois
LEASE_QUERIES = [
    ('"lease" "warehouse" "Illinois"', "Illinois"),
    ('"lease" "distribution center" "Chicago"', "Chicago"),
    ('"lease obligation" "Illinois"', "Illinois"),
    ('"operating lease" "warehouse" "Chicago"', "Chicago"),
]

# Regex patterns to extract year from lease expiry mentions
YEAR_PATTERNS = [
    re.compile(r"(?:expir|terminat|end)\w*\s+(?:in\s+)?(\d{4})", re.IGNORECASE),
    re.compile(r"through\s+(\d{4})", re.IGNORECASE),
    re.compile(r"until\s+(\d{4})", re.IGNORECASE),
    re.compile(r"lease\s+(?:term|period)\s+.*?(\d{4})", re.IGNORECASE),
]

# Regex to extract square footage
SF_PATTERN = re.compile(
    r"([\d,]+)\s*(?:square\s*f(?:oo|ee)t|sq\.?\s*ft\.?|SF)", re.IGNORECASE
)


def _extract_lease_year(text: str) -> Optional[int]:
    """Try to extract a lease expiry year from text."""
    for pattern in YEAR_PATTERNS:
        m = pattern.search(text)
        if m:
            year = int(m.group(1))
            if 2024 <= year <= 2040:
                return year
    return None


def _extract_sf(text: str) -> Optional[int]:
    """Try to extract square footage from text."""
    m = SF_PATTERN.search(text)
    if m:
        try:
            sf = int(m.group(1).replace(",", ""))
            if 1000 <= sf <= 5_000_000:
                return sf
        except ValueError:
            pass
    return None


def _fetch_lease_filings(query: str, cutoff: str) -> list[dict]:
    """Query EDGAR for 10-K/10-Q filings with lease mentions."""
    params = {
        "q": query,
        "forms": "10-K,10-Q",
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
        return data.get("hits", {}).get("hits", [])
    except Exception as exc:
        logger.warning("Lease extractor: query '%s' failed: %s", query[:50], exc)
        return []


def _get_company_id_by_name(conn, name: str) -> Optional[int]:
    """Find company_id by fuzzy matching on name."""
    # Exact match first
    row = conn.execute(
        "SELECT id FROM companies WHERE name = ?", (name,)
    ).fetchone()
    if row:
        return row[0]

    # Case-insensitive contains
    row = conn.execute(
        "SELECT id FROM companies WHERE LOWER(name) LIKE ?",
        (f"%{name.lower()[:30]}%",),
    ).fetchone()
    return row[0] if row else None


def run() -> int:
    """Scan EDGAR 10-K/10-Q for lease mentions and create lease records.

    Returns count of lease records created/updated.
    """
    logger.info("Lease extractor: scanning EDGAR 10-K/10-Q for lease data...")
    cutoff = (date.today() - timedelta(days=LOOKBACK_DAYS)).isoformat()

    seen_accessions: set[str] = set()
    inserted = 0

    with get_connection() as conn:
        for query, geo_label in LEASE_QUERIES:
            hits = _fetch_lease_filings(query, cutoff)
            logger.debug("  Lease query %r -> %d hits", query[:50], len(hits))

            for hit in hits:
                source = hit.get("_source", {})
                accession = source.get("adsh", "") or hit.get("_id", "").split(":")[0]
                if not accession or accession in seen_accessions:
                    continue
                seen_accessions.add(accession)

                # Extract company name
                display_names = source.get("display_names", [])
                if not display_names:
                    continue
                company_name = display_names[0]
                if " (CIK" in company_name:
                    company_name = company_name.split(" (CIK")[0].strip()

                company_id = _get_company_id_by_name(conn, company_name)
                if not company_id:
                    continue

                # Try to extract lease details from the filing snippet/title
                snippet = source.get("file_description", "") or ""
                form_type = (source.get("root_forms", [None]) or [None])[0] or "10-K"

                lease_year = _extract_lease_year(snippet)
                sf = _extract_sf(snippet)

                if not lease_year:
                    # Without a year, we can't create a useful lease record
                    continue

                lease_end = date(lease_year, 12, 31)
                address = f"{geo_label} area (from SEC {form_type})"

                try:
                    upsert_lease_expiration(
                        company_id=company_id,
                        building_address=address,
                        lease_end=lease_end,
                        building_name=f"{company_name} — {geo_label}",
                        square_feet=sf,
                        source="sec_filing",
                        confidence="low",
                        notes=f"Auto-extracted from SEC {form_type} filing {accession}. {snippet[:200]}",
                    )
                    inserted += 1
                    logger.info(
                        "  LEASE: %s — expires %s, %s SF",
                        company_name, lease_end, f"{sf:,}" if sf else "unknown",
                    )
                except Exception as exc:
                    logger.warning("  Failed to insert lease for %s: %s", company_name, exc)

            time.sleep(0.5)

    logger.info("Lease extractor: %d lease records created/updated.", inserted)
    return inserted
