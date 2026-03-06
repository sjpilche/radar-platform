"""
radar/collectors/jobs/jsearch_collector.py

Collects warehouse and logistics job postings via the JSearch API (RapidAPI),
which aggregates from Google Jobs, Indeed, LinkedIn, Glassdoor, ZipRecruiter.

Replaces the dead Indeed RSS collector (deprecated 2023-2024).

Writes to: job_listings (raw table only -- never signals, never events).
Deduplicates by URL.

Setup:
    1. Sign up at https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch
    2. Copy your RapidAPI key
    3. Set in .env:  RAPIDAPI_KEY=your_key_here
    4. Free tier: 100 requests/month, 10/day -- sufficient for daily runs
"""

import logging
import os
import time
from datetime import date, datetime
from typing import Optional

import requests

from radar.config import MAX_RESULTS_PER_SOURCE
from radar.db.database import insert_job_listing, list_companies
from radar.utils.noise_filter import is_noise_company
from radar.utils.retry import retry

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# JSearch API configuration
# ---------------------------------------------------------------------------

JSEARCH_URL = "https://jsearch.p.rapidapi.com/search"

# Primary Chicago Metro queries — core market, run every time
CHICAGO_QUERIES = [
    "warehouse Chicago IL",
    "fulfillment center Chicago IL",
    "distribution center Chicago IL",
    "logistics manager Chicago IL",
    "director of logistics Chicago IL",
    "forklift operator Chicago IL",
]

# Illinois statewide queries — covers all major markets outside Chicago
ILLINOIS_QUERIES = [
    # Rockford
    "warehouse Rockford IL",
    "distribution center Rockford IL",
    # Quad Cities
    "warehouse Moline IL",
    "distribution center Rock Island IL",
    # Peoria
    "warehouse Peoria IL",
    "distribution center Peoria IL",
    # Bloomington-Normal
    "warehouse Bloomington IL",
    "distribution center Normal IL",
    # Champaign-Urbana
    "warehouse Champaign IL",
    # Springfield
    "warehouse Springfield IL",
    "distribution center Springfield IL",
    # Metro East (St. Louis IL side)
    "warehouse Edwardsville IL",
    "distribution center Granite City IL",
    "warehouse Pontoon Beach IL",
    # I-39 Corridor
    "warehouse LaSalle IL",
    "distribution center DeKalb IL",
    "warehouse Rochelle IL",
    # Kankakee / I-57
    "warehouse Kankakee IL",
    # Southern IL
    "warehouse Carbondale IL",
    "distribution center Effingham IL",
    "warehouse Marion IL",
    # Decatur
    "warehouse Decatur IL",
]

# Combined Illinois primary queries
SEARCH_QUERIES = CHICAGO_QUERIES + ILLINOIS_QUERIES

# Regional market queries — catches multi-market expansions
# Companies expanding in these hot markets often plan Illinois simultaneously.
REGIONAL_QUERIES = [
    "distribution center Dallas TX",
    "warehouse Atlanta GA",
    "fulfillment center Phoenix AZ",
    "distribution center Indianapolis IN",
    "warehouse Columbus OH",
    "logistics hub Memphis TN",
]

# Polite delay between requests (seconds)
REQUEST_DELAY = 2.0


def _get_api_key() -> str | None:
    """Load RapidAPI key from environment or .env file."""
    key = os.environ.get("RAPIDAPI_KEY")
    if key:
        return key

    # Try loading from .env in project root
    try:
        from pathlib import Path
        env_path = Path(__file__).parent.parent.parent.parent / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("RAPIDAPI_KEY="):
                    return line.split("=", 1)[1].strip().strip("'\"")
    except Exception:
        pass

    return None


# ---------------------------------------------------------------------------
# Core fetch
# ---------------------------------------------------------------------------

@retry(max_attempts=3, base_delay=2.0)
def _fetch_jsearch(query: str, num_pages: int = 1) -> list[dict]:
    """Fetch job listings from JSearch API. Returns list of normalized job dicts."""
    api_key = _get_api_key()
    if not api_key:
        raise RuntimeError(
            "RAPIDAPI_KEY not set. Get a free key at "
            "https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch "
            "and add RAPIDAPI_KEY=your_key to .env"
        )

    headers = {
        "X-RapidAPI-Key": api_key,
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
    }
    params = {
        "query": query,
        "page": "1",
        "num_pages": str(num_pages),
        "date_posted": "week",  # only recent postings
        "country": "us",
    }

    resp = requests.get(JSEARCH_URL, headers=headers, params=params, timeout=15)
    resp.raise_for_status()

    data = resp.json()
    jobs_raw = data.get("data", [])

    results = []
    for job in jobs_raw:
        company_name = (job.get("employer_name") or "Unknown").strip()
        job_title = (job.get("job_title") or "").strip()
        if not job_title:
            continue

        # Location: city + state
        city = job.get("job_city") or ""
        state = job.get("job_state") or ""
        location = f"{city}, {state}".strip(", ") if city or state else "Chicago, IL"

        # URL
        url = job.get("job_apply_link") or job.get("job_google_link") or None

        # Date posted
        posted = None
        date_str = job.get("job_posted_at_datetime_utc")
        if date_str:
            try:
                posted = datetime.fromisoformat(date_str.replace("Z", "+00:00")).date()
            except (ValueError, TypeError):
                pass

        results.append({
            "company_name": company_name,
            "job_title": job_title,
            "location": location,
            "url": url,
            "date_posted": posted,
        })

    logger.debug("JSearch q=%r -> %d entries", query, len(results))
    return results


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _collect_queries(queries: list[str], known_companies: set[str] | None = None) -> int:
    """Run a list of JSearch queries and persist new job listings.

    If known_companies is provided, only keep results from companies already in our DB
    (used for regional queries to catch multi-market expansions).

    Returns inserted count.
    """
    inserted = 0
    for query in queries:
        logger.info("JSearch  ->  q=%r", query)

        jobs = _fetch_jsearch(query=query, num_pages=1)

        new_count = 0
        noise_count = 0
        regional_skip = 0
        for job in jobs:
            noise, reason = is_noise_company(job["company_name"])
            if noise:
                logger.debug("  NOISE  q=%r  company=%r  -- %s", query, job["company_name"], reason)
                noise_count += 1
                continue

            # For regional queries, only keep companies already in our Chicago DB
            if known_companies is not None:
                if job["company_name"].lower() not in known_companies:
                    regional_skip += 1
                    continue

            row_id = insert_job_listing(
                company_name=job["company_name"],
                job_title=job["job_title"],
                location=job["location"],
                source="jsearch",
                url=job["url"],
                date_posted=job["date_posted"],
            )
            if row_id is not None:
                new_count += 1

        if known_companies is not None:
            logger.info("  -> %d new, %d noise, %d not-in-Chicago-DB (q=%r)",
                        new_count, noise_count, regional_skip, query)
        else:
            logger.info("  -> %d new listings, %d noise-filtered (q=%r)",
                        new_count, noise_count, query)
        inserted += new_count

        time.sleep(REQUEST_DELAY)

    return inserted


def run() -> int:
    """Run all JSearch queries and persist new job listings.

    Returns the count of newly inserted rows.
    """
    api_key = _get_api_key()
    if not api_key:
        logger.error(
            "RAPIDAPI_KEY not set. Skipping job collection. "
            "Get a free key at https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch "
            "and add RAPIDAPI_KEY=your_key to .env"
        )
        return 0

    inserted_total = 0

    # Primary: Illinois-wide queries (always run)
    logger.info("JSearch: running %d Illinois queries (%d Chicago + %d statewide).",
                len(SEARCH_QUERIES), len(CHICAGO_QUERIES), len(ILLINOIS_QUERIES))
    inserted_total += _collect_queries(SEARCH_QUERIES)

    # Regional: only keep jobs from companies already in our DB
    # This catches multi-market expansions (e.g., Amazon hiring in Dallas = also expanding Chicago)
    companies = list_companies()
    if companies:
        known = {c["name"].lower() for c in companies}
        logger.info("JSearch: running %d regional queries (filtering for %d known companies).",
                     len(REGIONAL_QUERIES), len(known))
        inserted_total += _collect_queries(REGIONAL_QUERIES, known_companies=known)
    else:
        logger.info("JSearch: skipping regional queries (no companies in DB yet).")

    logger.info("JSearch collector done. New listings: %d", inserted_total)
    return inserted_total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    run()
