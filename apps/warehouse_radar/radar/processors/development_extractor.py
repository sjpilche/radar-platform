"""
radar/processors/development_extractor.py

Scans building permits in news_mentions (source='building_permit') and
auto-creates development records for high-value warehouse/industrial permits.

Threshold: permits with reported_cost > $1M are assumed to be significant
new development or major renovation worth tracking.

Reads from:  news_mentions (source='building_permit')
Writes to:   developments (source='building_permit')
"""

import logging
import re
from datetime import date, timedelta

from radar.db.database import get_connection, upsert_development

logger = logging.getLogger(__name__)

# Minimum permit value to auto-create a development record
MIN_DEVELOPMENT_VALUE = 1_000_000

# How far back to look for permits
LOOKBACK_DAYS = 90


def _extract_value(headline: str) -> float:
    """Extract dollar value from permit headline."""
    m = re.search(r"\$([0-9,]+)", headline)
    if m:
        try:
            return float(m.group(1).replace(",", ""))
        except ValueError:
            pass
    return 0.0


def _extract_address(headline: str) -> str:
    """Extract address from permit headline (text after 'at' and before '(')."""
    m = re.search(r"\bat\s+(.+?)(?:\s*\(|\s*—)", headline)
    if m:
        return m.group(1).strip()
    return ""


def _extract_company(headline: str) -> str:
    """Extract company name from permit headline."""
    m = re.search(r"Building Permit:\s+(.+?)\s+—", headline)
    if m:
        return m.group(1).strip()
    return "UNKNOWN"


def run() -> int:
    """Scan recent building permits and create development records for large ones.

    Returns count of development records created.
    """
    logger.info("Development extractor: scanning permits for major developments...")
    cutoff = (date.today() - timedelta(days=LOOKBACK_DAYS)).isoformat()

    inserted = 0

    with get_connection() as conn:
        rows = conn.execute(
            """SELECT id, company_name, headline, url, published_date
               FROM news_mentions
               WHERE source = 'building_permit'
                 AND collected_at >= ?
               ORDER BY published_date DESC""",
            (cutoff,),
        ).fetchall()

        if not rows:
            logger.info("Development extractor: no recent permits found.")
            return 0

        logger.info("Development extractor: checking %d permits...", len(rows))

        for row in rows:
            headline = row["headline"] or ""
            value = _extract_value(headline)

            if value < MIN_DEVELOPMENT_VALUE:
                continue

            company = _extract_company(headline)
            address = _extract_address(headline)
            pub_date = row["published_date"]

            if not address:
                address = f"Chicago (permit #{row['id']})"

            # Check if we already have this development
            existing = conn.execute(
                "SELECT id FROM developments WHERE address = ? AND developer = ?",
                (address, company),
            ).fetchone()

            if existing:
                continue

            try:
                upsert_development(
                    project_name=f"{company} — Warehouse/Industrial Permit",
                    municipality="Chicago",
                    status="permitted",
                    developer=company,
                    address=address,
                    square_feet=None,
                    building_type="permit",
                    source="building_permit",
                    source_url=row["url"],
                    notes=f"Auto-created from building permit (${value:,.0f}). {headline[:200]}",
                )
                inserted += 1
                logger.info(
                    "  DEV: %s at %s — $%s",
                    company, address, f"{value:,.0f}",
                )
            except Exception as exc:
                logger.warning("  Failed to insert development: %s", exc)

    logger.info("Development extractor: %d development records created.", inserted)
    return inserted
