"""
radar/collectors/jobs/indeed_collector.py

Collects warehouse and logistics job postings from Indeed's public RSS feed
for the Chicago metro area.

Writes to: job_listings (raw table only — never signals, never events).
Deduplicates by URL.
"""

import logging
import re
import time
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Optional

import feedparser
import requests

from radar.config import MAX_RESULTS_PER_SOURCE
from radar.db.database import insert_job_listing
from radar.utils.noise_filter import is_noise_company
from radar.utils.retry import retry

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Indeed RSS configuration
# ---------------------------------------------------------------------------

INDEED_RSS_BASE = "https://www.indeed.com/rss"

# Search queries to run. Each produces one RSS request.
SEARCH_QUERIES = [
    "warehouse",
    "fulfillment center",
    "distribution center",
    "logistics manager",
    "director of logistics",
    "supply chain director",
    "forklift operator",
]

CHICAGO_LOCATION = "Chicago, IL"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; WarehouseTenantRadar/1.0; "
        "research tool for industrial real estate)"
    )
}

# Polite delay between requests (seconds)
REQUEST_DELAY = 2.0


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_title(raw_title: str) -> tuple[str, str]:
    """Split 'Job Title - Company Name (Location)' into (job_title, company_name).

    Indeed RSS titles follow the pattern:
        "Warehouse Manager - Acme Corp (Chicago, IL)"
    or sometimes:
        "Warehouse Manager - Acme Corp"
    """
    # Strip trailing location in parens
    title_no_loc = re.sub(r"\s*\([^)]*\)\s*$", "", raw_title).strip()

    # Split on first " - "
    parts = title_no_loc.split(" - ", 1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()

    # Fallback: whole thing is the title, company unknown
    return title_no_loc, "Unknown"


def _parse_date(entry: feedparser.FeedParserDict) -> Optional[date]:
    """Extract publication date from RSS entry."""
    try:
        if hasattr(entry, "published"):
            dt = parsedate_to_datetime(entry.published)
            return dt.date()
    except Exception:
        pass
    return None  # Let processors handle missing dates explicitly


def _extract_location(entry: feedparser.FeedParserDict) -> Optional[str]:
    """Try to pull a location string from the RSS entry."""
    # Indeed sometimes includes location in the title parens
    if hasattr(entry, "title"):
        match = re.search(r"\(([^)]+)\)\s*$", entry.title)
        if match:
            return match.group(1)
    return CHICAGO_LOCATION


# ---------------------------------------------------------------------------
# Core fetch
# ---------------------------------------------------------------------------

@retry(max_attempts=3, base_delay=2.0)
def _fetch_indeed_rss(query: str, location: str, limit: int) -> list[dict]:
    """Fetch and parse one Indeed RSS feed. Returns a list of job dicts."""
    params = {
        "q":     query,
        "l":     location,
        "sort":  "date",
        "limit": min(limit, 50),   # Indeed caps at 50 per request
    }
    resp = requests.get(
        INDEED_RSS_BASE,
        params=params,
        headers=HEADERS,
        timeout=15,
    )
    resp.raise_for_status()

    feed = feedparser.parse(resp.text)
    if feed.bozo:
        logger.warning("Indeed RSS returned malformed XML (q=%r): %s", query, feed.bozo_exception)

    results = []

    for entry in feed.entries:
        raw_title = getattr(entry, "title", "")
        job_title, company_name = _parse_title(raw_title)
        url = getattr(entry, "link", None)
        location_str = _extract_location(entry)
        posted = _parse_date(entry)

        results.append({
            "company_name": company_name,
            "job_title":    job_title,
            "location":     location_str,
            "url":          url,
            "date_posted":  posted,
        })

    logger.debug("Indeed RSS q=%r → %d entries", query, len(results))
    return results


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run(location: str = CHICAGO_LOCATION) -> int:
    """Run all Indeed search queries and persist new job listings.

    Returns the count of newly inserted rows.
    """
    inserted_total = 0

    for query in SEARCH_QUERIES:
        logger.info("Indeed  →  q=%r  l=%r", query, location)

        jobs = _fetch_indeed_rss(
            query=query,
            location=location,
            limit=MAX_RESULTS_PER_SOURCE,
        )

        new_count   = 0
        noise_count = 0
        for job in jobs:
            noise, reason = is_noise_company(job["company_name"])
            if noise:
                logger.debug("  NOISE  q=%r  company=%r  — %s", query, job["company_name"], reason)
                noise_count += 1
                continue

            row_id = insert_job_listing(
                company_name=job["company_name"],
                job_title=job["job_title"],
                location=job["location"],
                source="indeed",
                url=job["url"],
                date_posted=job["date_posted"],
            )
            if row_id is not None:
                new_count += 1

        logger.info("  → %d new listings, %d noise-filtered (q=%r)", new_count, noise_count, query)
        inserted_total += new_count

        time.sleep(REQUEST_DELAY)

    logger.info("Indeed collector done. New listings: %d", inserted_total)
    return inserted_total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    run()
