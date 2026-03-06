"""
collectors/utils.py -- Shared utilities for all collectors.

Centralizes common patterns to eliminate duplication:
  - HTTP requests with retry and rate limiting
  - Google News RSS parsing
  - Company name extraction from headlines
  - Account / trigger upsert helpers
"""

import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import quote_plus

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from radar_core.db.database import normalize_name

logger = logging.getLogger(__name__)

USER_AGENT = "FinanceLeadRadar/1.0 (hello@jakecfo.com)"

# Rate limiting: track last request time per domain
_last_request_time: dict[str, float] = {}
MIN_REQUEST_INTERVAL = 0.5  # seconds between requests to same domain


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def http_get(url: str, headers: dict | None = None, timeout: int = 15,
             max_retries: int = 2) -> bytes | None:
    """GET request with User-Agent, rate limiting, and retry on transient errors."""
    # Rate limit per domain
    from urllib.parse import urlparse
    domain = urlparse(url).netloc
    now = time.monotonic()
    last = _last_request_time.get(domain, 0)
    wait = MIN_REQUEST_INTERVAL - (now - last)
    if wait > 0:
        time.sleep(wait)

    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)

    req = Request(url, headers=hdrs)

    for attempt in range(max_retries + 1):
        try:
            _last_request_time[domain] = time.monotonic()
            with urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except HTTPError as e:
            if e.code == 429:  # Rate limited
                retry_after = int(e.headers.get("Retry-After", 5))
                logger.warning("Rate limited by %s, waiting %ds", domain, retry_after)
                time.sleep(min(retry_after, 30))
                continue
            if e.code >= 500 and attempt < max_retries:
                time.sleep(2 ** attempt)
                continue
            logger.warning("HTTP %d from %s", e.code, url[:100])
            return None
        except (URLError, OSError) as e:
            if attempt < max_retries:
                time.sleep(2 ** attempt)
                continue
            logger.warning("HTTP request failed: %s -- %s", url[:100], e)
            return None

    return None


def http_get_json(url: str, headers: dict | None = None, timeout: int = 15) -> dict | None:
    """GET request returning parsed JSON, or None on failure."""
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    data = http_get(url, headers=hdrs, timeout=timeout)
    if not data:
        return None
    try:
        return json.loads(data)
    except json.JSONDecodeError as e:
        logger.warning("JSON decode failed from %s: %s", url[:100], e)
        return None


# ---------------------------------------------------------------------------
# Google News RSS helper
# ---------------------------------------------------------------------------

def search_google_news(query: str, days_back: int = 14, max_items: int = 20) -> list[dict]:
    """Search Google News RSS. Returns list of {company_name, title, url, date}."""
    encoded_q = quote_plus(query)
    url = f"https://news.google.com/rss/search?q={encoded_q}+when:{days_back}d&hl=en-US&gl=US&ceid=US:en"

    data = http_get(url)
    if not data:
        return []

    results = []
    try:
        root = ET.fromstring(data)
        for item in root.findall(".//item")[:max_items]:
            title = _el_text(item, "title")
            link = _el_text(item, "link")
            pub_date = _el_text(item, "pubDate")

            filed_date = date.today().isoformat()
            if pub_date:
                filed_date = _parse_rss_date(pub_date) or filed_date

            company = extract_company_from_title(title)
            if company:
                results.append({
                    "company_name": company,
                    "title": title,
                    "url": link,
                    "date": filed_date,
                })
    except ET.ParseError as e:
        logger.warning("Failed to parse Google News RSS: %s", e)

    return results


def _el_text(parent, tag: str) -> str:
    """Safely get text from an XML element."""
    el = parent.find(tag)
    return el.text if el is not None and el.text else ""


def _parse_rss_date(pub_date: str) -> str | None:
    """Parse RSS pubDate to ISO date string."""
    try:
        dt = datetime.strptime(pub_date[:25], "%a, %d %b %Y %H:%M:%S")
        return dt.date().isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Company name extraction
# ---------------------------------------------------------------------------

# Compiled regex patterns for reuse
_COMPANY_PATTERNS = [
    re.compile(
        r"^(.+?)\s+(?:announces?|to announce|plans?|launches?|implements?|migrates?|"
        r"acquires?|expands?|opens?|hires?|appoints?|names?|selects?|switches?|"
        r"signs?|partners?|completes?|reports?|discloses?|faces?|receives?|"
        r"files?|evaluates?|replaces?|drops?|ditches?|upgrades?|adopts?|"
        r"raises?|secures?|closes?|lands?|gets?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(.+?)\s+(?:is hiring|is expanding|is migrating|is implementing|is switching|"
        r"is replacing|is evaluating|will open|will hire|will switch|will replace|"
        r"has|had)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:acquired by|merger with|partnership with|investment in|at|from)\s+(.+?)"
        r"(?:\s+for|\s+in|\s+says?|\s+reports?|\s+announces?|\s*$)",
        re.IGNORECASE,
    ),
]

# Prefixes that indicate the match is not a company name
_BAD_PREFIXES = ("how ", "why ", "the ", "what ", "top ", "new ", "best ")


def extract_company_from_title(title: str) -> str | None:
    """Extract company name from a news headline using heuristic patterns."""
    for pattern in _COMPANY_PATTERNS:
        m = pattern.search(title)
        if m:
            name = m.group(1).strip().strip('"\'')
            if len(name) > 3 and not name.lower().startswith(_BAD_PREFIXES):
                # Remove trailing " - Source Name" common in Google News
                dash_idx = name.rfind(" - ")
                if dash_idx > 5:
                    name = name[:dash_idx].strip()
                return name
    return None


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def upsert_account(conn, company_name: str, industry: str | None = None) -> int:
    """Upsert an account by normalized name. Returns account_id or 0."""
    name = normalize_name(company_name)
    if not name or len(name) < 3:
        return 0
    cur = conn.execute(
        """INSERT INTO accounts (name, industry)
           VALUES (?, ?)
           ON CONFLICT(name) DO UPDATE SET
               industry = COALESCE(excluded.industry, industry),
               updated_at = CURRENT_TIMESTAMP
           RETURNING id""",
        (name, industry),
    )
    return cur.fetchone()[0]


def insert_trigger(conn, account_id: int, trigger_type: str, trigger_date: str,
                   payload: dict, source: str) -> bool:
    """Insert trigger if no duplicate exists for (account, type, date). Returns True if inserted."""
    existing = conn.execute(
        """SELECT 1 FROM triggers
           WHERE account_id = ? AND trigger_type = ? AND trigger_date = ?
           LIMIT 1""",
        (account_id, trigger_type, trigger_date),
    ).fetchone()
    if existing:
        return False

    conn.execute(
        """INSERT INTO triggers (account_id, trigger_type, trigger_date, payload_json, source)
           VALUES (?, ?, ?, ?, ?)""",
        (account_id, trigger_type, trigger_date, json.dumps(payload), source),
    )
    return True


def truncate(s: str, max_len: int = 500) -> str:
    """Truncate string to max length."""
    return s[:max_len] if len(s) > max_len else s
