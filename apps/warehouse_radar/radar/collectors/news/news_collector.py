"""
radar/collectors/news/news_collector.py

Collects expansion, funding, and logistics news from Google News RSS
for Chicago industrial real estate signal detection.

Writes to: news_mentions (raw table only — never signals, never events).
Deduplicates by URL.

Google News RSS: https://news.google.com/rss/search?q=QUERY&hl=en-US&gl=US&ceid=US:en
"""

import logging
import random
import re
import time
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Optional

import feedparser
import requests

from radar.config import MAX_RESULTS_PER_SOURCE
from radar.db.database import insert_news_mention, list_companies
from radar.utils.retry import retry

logger = logging.getLogger(__name__)

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; WarehouseTenantRadar/1.0; "
        "research tool for industrial real estate)"
    )
}

REQUEST_DELAY = 3.5   # base seconds between requests
RATE_LIMIT_BACKOFF = 60  # seconds to back off on HTTP 429
_rate_limited_until = 0.0  # monotonic time when we can resume


def _sleep_with_jitter(base: float = REQUEST_DELAY) -> None:
    """Sleep for base +/- 30% random jitter to look less like a bot."""
    jitter = base * 0.3
    time.sleep(base + random.uniform(-jitter, jitter))

# ---------------------------------------------------------------------------
# Search query strategy
#
# Two tiers:
#   1. GEOGRAPHIC queries — broad Chicago industrial signals (company TBD by processor)
#   2. COMPANY queries   — targeted searches for companies already in our DB
# ---------------------------------------------------------------------------

# -- Chicago Metro geographic queries --
CHICAGO_GEO_QUERIES = [
    "Chicago warehouse expansion",
    "Chicago distribution center new",
    "Chicago fulfillment center opening",
    "Chicago logistics hub",
    "Chicagoland industrial real estate",
    "Chicago manufacturing expansion",
    "Chicago cold storage warehouse",
    "Joliet distribution center",
    "O'Hare logistics",
    "I-55 warehouse",
]

# -- Illinois statewide geographic queries --
ILLINOIS_GEO_QUERIES = [
    "Illinois distribution center expansion",
    "Midwest supply chain expansion",
    "Illinois warehouse development",
    "Illinois industrial real estate",
    # Rockford
    "Rockford warehouse expansion",
    "Rockford distribution center",
    # Quad Cities
    "Quad Cities warehouse logistics",
    "Moline distribution center",
    # Peoria
    "Peoria warehouse distribution center",
    "Peoria industrial development",
    # Bloomington-Normal
    "Bloomington Illinois warehouse",
    "Normal IL distribution center",
    # Champaign-Urbana
    "Champaign warehouse logistics",
    # Springfield
    "Springfield Illinois warehouse expansion",
    "Springfield IL distribution center",
    # Metro East / St. Louis IL
    "Edwardsville warehouse expansion",
    "Granite City distribution center",
    "Metro East Illinois industrial",
    "Pontoon Beach logistics",
    # I-39 Corridor
    "LaSalle Illinois warehouse",
    "DeKalb distribution center",
    "Rochelle Illinois logistics",
    # Kankakee
    "Kankakee warehouse expansion",
    # Southern IL
    "Southern Illinois warehouse",
    "Marion Illinois distribution center",
    "Effingham warehouse logistics",
    # Decatur
    "Decatur Illinois warehouse",
]

GEOGRAPHIC_QUERIES = CHICAGO_GEO_QUERIES + ILLINOIS_GEO_QUERIES

FUNDING_QUERIES = [
    "logistics company Chicago funding",
    "supply chain startup Chicago Series",
    "fulfillment company funding round Chicago",
    "Illinois distribution company investment",
    "Illinois logistics company funding",
    "Midwest warehouse startup funding",
]

# Municipal & economic development — catches announcements from local government
MUNICIPAL_QUERIES = [
    # Chicago Metro
    "Joliet warehouse approved",
    "Romeoville industrial development",
    "Elwood logistics park",
    "Will County warehouse permit",
    "DuPage County industrial development",
    "Bolingbrook distribution center",
    "Plainfield warehouse construction",
    "Illinois economic development warehouse",
    # Statewide
    "Rockford industrial development approved",
    "Peoria warehouse permit approved",
    "Springfield Illinois economic development",
    "Champaign industrial park development",
    "Bloomington Illinois warehouse approved",
    "Edwardsville industrial development",
    "Madison County Illinois warehouse",
    "Winnebago County industrial development",
    "McLean County warehouse permit",
    "Sangamon County industrial development",
    "Kankakee County warehouse approved",
    "LaSalle County industrial development",
    "DeKalb County warehouse permit",
]

# PE / M&A — catches private equity deals and acquisitions in logistics
PE_QUERIES = [
    "private equity logistics Chicago",
    "private equity warehouse acquisition Midwest",
    "logistics company acquisition Illinois",
    "private equity warehouse Illinois",
]

# Location constraint signals — companies outgrowing their space
CONSTRAINT_QUERIES = [
    "warehouse space shortage Chicago",
    "logistics company relocating Chicago",
    "warehouse lease expiring Illinois",
    "industrial tenant site selection Chicago",
    "warehouse space shortage Illinois",
    "logistics company relocating Illinois",
]


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_date(entry) -> Optional[date]:
    try:
        if hasattr(entry, "published"):
            return parsedate_to_datetime(entry.published).date()
    except Exception:
        pass
    return date.today()


def _clean_title(raw: str) -> str:
    """Google News appends ' - Source Name' to titles. Strip it."""
    # Pattern: " - Source Name" at end (e.g., " - Chicago Tribune")
    cleaned = re.sub(r"\s+-\s+[^-]{2,40}$", "", raw).strip()
    return cleaned or raw


def _extract_source(raw_title: str, entry) -> str:
    """Pull the source name from Google News title suffix or feed metadata."""
    match = re.search(r"\s+-\s+([^-]{2,40})$", raw_title)
    if match:
        return match.group(1).strip()
    if hasattr(entry, "source") and hasattr(entry.source, "title"):
        return entry.source.title
    return "google_news"


def _extract_company_from_headline(headline: str, known_companies: list[str]) -> Optional[str]:
    """
    Best-effort extraction of company name from a headline.

    Strategy (in order):
      1. Check if any known company name appears as a substring (case-insensitive).
      2. Try common headline patterns: "Company X announces/expands/opens/plans..."
      3. Return None if we can't identify a company (processor will also retry).
    """
    lower = headline.lower()

    # 1. Known company match
    for name in known_companies:
        if name.lower() in lower:
            return name

    # 2. Sentence-start patterns
    patterns = [
        r"^([A-Z][A-Za-z0-9&',\.\-]+(?: [A-Z][A-Za-z0-9&',\.\-]+){0,4})\s+(?:announces?|plans?|opens?|expands?|acquires?|raises?|secures?|to open|to expand|will open|is opening)",
        r"^([A-Z][A-Za-z0-9&',\.\-]+(?: [A-Z][A-Za-z0-9&',\.\-]+){0,4})\s+(?:Inc\.|Corp\.|LLC|Co\.)",
    ]
    for pattern in patterns:
        m = re.match(pattern, headline.strip())
        if m:
            candidate = m.group(1).strip().rstrip(".,")
            if len(candidate) > 2:
                return candidate

    return None


# ---------------------------------------------------------------------------
# Core fetch
# ---------------------------------------------------------------------------

@retry(max_attempts=3, base_delay=5.0)
def _fetch_google_news_rss(query: str, known_companies: list[str]) -> list[dict]:
    """Fetch one Google News RSS page and return parsed article dicts."""
    global _rate_limited_until

    # If we were recently rate-limited, wait out the backoff
    now = time.monotonic()
    if now < _rate_limited_until:
        wait = _rate_limited_until - now
        logger.info("Rate-limit backoff: waiting %.0fs before next request", wait)
        time.sleep(wait)

    params = {
        "q":    query,
        "hl":   "en-US",
        "gl":   "US",
        "ceid": "US:en",
    }
    resp = requests.get(
        GOOGLE_NEWS_RSS,
        params=params,
        headers=HEADERS,
        timeout=15,
    )

    if resp.status_code == 429:
        _rate_limited_until = time.monotonic() + RATE_LIMIT_BACKOFF
        logger.warning("HTTP 429 rate-limited on q=%r — backing off %ds", query, RATE_LIMIT_BACKOFF)
        raise requests.exceptions.HTTPError(f"429 Too Many Requests for q={query!r}")

    resp.raise_for_status()

    feed = feedparser.parse(resp.text)
    if feed.bozo:
        logger.warning("Google News RSS malformed XML (q=%r): %s", query, feed.bozo_exception)

    results = []

    for entry in feed.entries[:MAX_RESULTS_PER_SOURCE]:
        raw_title  = getattr(entry, "title", "")
        headline   = _clean_title(raw_title)
        source     = _extract_source(raw_title, entry)
        url        = getattr(entry, "link", None)
        pub_date   = _parse_date(entry)
        company    = _extract_company_from_headline(headline, known_companies)

        results.append({
            "company_name":   company or "UNKNOWN",
            "headline":       headline,
            "source":         source,
            "url":            url,
            "published_date": pub_date,
        })

    logger.debug("Google News q=%r → %d articles", query, len(results))
    return results


# ---------------------------------------------------------------------------
# Company-targeted searches
# ---------------------------------------------------------------------------

def _run_company_targeted_searches(known_companies: list[str]) -> int:
    """For each company in our DB, search Google News for recent mentions."""
    inserted = 0
    for company_name in known_companies:
        query = f'"{company_name}" warehouse OR logistics OR distribution OR expansion'
        logger.info("  Company search: %r", company_name)

        articles = _fetch_google_news_rss(query, known_companies)
        for article in articles:
            # Override company_name with the known company since we searched for it
            if article["company_name"] == "UNKNOWN" or company_name.lower() in article["headline"].lower():
                article["company_name"] = company_name

            row_id = insert_news_mention(
                company_name=article["company_name"],
                headline=article["headline"],
                source=article["source"],
                url=article["url"],
                published_date=article["published_date"],
            )
            if row_id:
                inserted += 1

        _sleep_with_jitter()

    return inserted


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _run_query_batch(label: str, queries: list[str], known_companies: list[str]) -> int:
    """Run a batch of Google News queries and insert mentions. Returns inserted count."""
    logger.info("News collector: running %d %s queries.", len(queries), label)
    inserted = 0
    for query in queries:
        logger.info("  Google News  →  %r", query)
        articles = _fetch_google_news_rss(query, known_companies)

        new_count = 0
        for article in articles:
            row_id = insert_news_mention(
                company_name=article["company_name"],
                headline=article["headline"],
                source=article["source"],
                url=article["url"],
                published_date=article["published_date"],
            )
            if row_id:
                new_count += 1

        logger.info("    → %d new mentions", new_count)
        inserted += new_count
        _sleep_with_jitter()
    return inserted


def run() -> int:
    """Run all news search tiers and store raw mentions.

    Returns total number of newly inserted rows.
    """
    # Load known companies for name matching
    companies = list_companies()
    known_company_names = [c["name"] for c in companies]

    inserted_total = 0

    # Tier 1: geographic / keyword searches
    inserted_total += _run_query_batch("geographic", GEOGRAPHIC_QUERIES, known_company_names)

    # Tier 2: funding keyword searches
    inserted_total += _run_query_batch("funding", FUNDING_QUERIES, known_company_names)

    # Tier 3: municipal & economic development
    inserted_total += _run_query_batch("municipal", MUNICIPAL_QUERIES, known_company_names)

    # Tier 4: PE / M&A
    inserted_total += _run_query_batch("PE/M&A", PE_QUERIES, known_company_names)

    # Tier 5: location constraint signals
    inserted_total += _run_query_batch("constraints", CONSTRAINT_QUERIES, known_company_names)

    # Tier 6: company-targeted searches
    if known_company_names:
        logger.info("News collector: running targeted searches for %d known companies.", len(known_company_names))
        inserted_total += _run_company_targeted_searches(known_company_names)

    logger.info("News collector done. Total new mentions: %d", inserted_total)
    return inserted_total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    run()
