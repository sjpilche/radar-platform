"""
collectors/news_pr.py -- News & press release collector.

Detects:
  - ERP migration announcements   -> erp_migration trigger
  - Expansion / new HQ / offices  -> expansion_announced trigger
  - Rapid headcount growth         -> headcount_growth trigger
  - M&A activity                   -> ma_activity trigger

Uses Google News RSS (free, no API key). Falls back to NewsAPI.org if
NEWSAPI_KEY is set in environment.
"""

import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import quote_plus

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)

USER_AGENT = "FinanceLeadRadar/1.0 (hello@jakecfo.com)"
REQUEST_DELAY = 0.5

# ---------------------------------------------------------------------------
# Search queries -- each maps to a trigger type
# ---------------------------------------------------------------------------

SEARCH_QUERIES: list[dict] = [
    # ERP migration signals
    {
        "queries": [
            '"implementing NetSuite" OR "migrating to SAP" OR "ERP migration"',
            '"switching to Oracle" OR "implementing Workday" OR "ERP implementation"',
            '"replacing QuickBooks" OR "ERP upgrade" OR "financial system migration"',
        ],
        "trigger_type": "erp_migration",
    },
    # Expansion signals
    {
        "queries": [
            '"new headquarters" OR "opening new office" OR "expanding operations"',
            '"new location" OR "expansion plans" OR "regional expansion"',
        ],
        "trigger_type": "expansion_announced",
    },
    # Headcount / growth signals
    {
        "queries": [
            '"hiring spree" OR "plans to hire" AND "employees"',
            '"rapid growth" OR "headcount growth" OR "workforce expansion"',
        ],
        "trigger_type": "headcount_growth",
    },
    # M&A signals
    {
        "queries": [
            '"acquisition of" OR "acquired by" OR "merger with"',
            '"to acquire" OR "acquisition agreement" OR "definitive agreement"',
        ],
        "trigger_type": "ma_activity",
    },
]


def _http_get(url: str) -> bytes | None:
    """GET request with User-Agent."""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as e:
        logger.warning("HTTP request failed: %s -- %s", url[:100], e)
        return None


def _extract_company_from_title(title: str) -> str | None:
    """
    Heuristic: extract the company name from a news headline.
    Patterns like 'Company Name announces...', 'Company Name to acquire...',
    'Company Name implements...', etc.
    """
    # Try "Company Name verb..." pattern
    patterns = [
        r"^(.+?)\s+(?:announces?|to announce|plans?|launches?|implements?|migrates?|acquires?|expands?|opens?|hires?|selects?|switches?|signs?|partners?|completes?)\b",
        r"^(.+?)\s+(?:is hiring|is expanding|is migrating|is implementing|will open|will hire)\b",
        # "Verb by Company" pattern
        r"(?:acquired by|merger with|partnership with|investment in)\s+(.+?)(?:\s+for|\s+in|\s*$)",
    ]
    for pattern in patterns:
        m = re.search(pattern, title, re.IGNORECASE)
        if m:
            name = m.group(1).strip().strip('"\'')
            # Filter out common non-company prefixes
            if len(name) > 3 and not name.lower().startswith(("how ", "why ", "the ", "what ")):
                return name
    return None


def _search_google_news(query: str, days_back: int = 14) -> list[dict]:
    """Search Google News RSS for recent articles matching query."""
    encoded_q = quote_plus(query)
    url = f"https://news.google.com/rss/search?q={encoded_q}+when:{days_back}d&hl=en-US&gl=US&ceid=US:en"

    data = _http_get(url)
    if not data:
        return []

    results = []
    try:
        root = ET.fromstring(data)
        for item in root.findall(".//item")[:20]:
            title_el = item.find("title")
            link_el = item.find("link")
            pubdate_el = item.find("pubDate")

            title = title_el.text if title_el is not None and title_el.text else ""
            link = link_el.text if link_el is not None and link_el.text else ""
            pub_date = pubdate_el.text if pubdate_el is not None and pubdate_el.text else ""

            # Parse date
            filed_date = date.today().isoformat()
            if pub_date:
                try:
                    dt = datetime.strptime(pub_date[:25], "%a, %d %b %Y %H:%M:%S")
                    filed_date = dt.date().isoformat()
                except ValueError:
                    pass

            company = _extract_company_from_title(title)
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


def _search_newsapi(query: str, days_back: int = 14) -> list[dict]:
    """Search NewsAPI.org if NEWSAPI_KEY is set."""
    api_key = os.environ.get("NEWSAPI_KEY")
    if not api_key:
        return []

    from_date = (date.today() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    encoded_q = quote_plus(query)
    url = (
        f"https://newsapi.org/v2/everything?"
        f"q={encoded_q}&from={from_date}&language=en&sortBy=publishedAt&pageSize=20"
        f"&apiKey={api_key}"
    )

    data = _http_get(url)
    if not data:
        return []

    results = []
    try:
        payload = json.loads(data)
        for article in payload.get("articles", []):
            title = article.get("title", "")
            company = _extract_company_from_title(title)
            if company:
                pub = article.get("publishedAt", "")[:10] or date.today().isoformat()
                results.append({
                    "company_name": company,
                    "title": title,
                    "url": article.get("url", ""),
                    "date": pub,
                })
    except (json.JSONDecodeError, KeyError):
        pass

    return results


def _upsert_account(conn, company_name: str) -> int:
    """Upsert account by normalized name, return account_id."""
    name = normalize_name(company_name)
    if not name or len(name) < 3:
        return 0
    cur = conn.execute(
        """INSERT INTO accounts (name)
           VALUES (?)
           ON CONFLICT(name) DO UPDATE SET updated_at = CURRENT_TIMESTAMP
           RETURNING id""",
        (name,),
    )
    return cur.fetchone()[0]


def _insert_trigger(conn, account_id: int, trigger_type: str, trigger_date: str, payload: dict) -> bool:
    """Insert trigger, skip if duplicate exists for same account+type+date."""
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
        (account_id, trigger_type, trigger_date, json.dumps(payload), "news_pr"),
    )
    return True


def run() -> int:
    """Collect news/PR articles and create triggers. Returns count of triggers created."""
    total = 0

    for search_group in SEARCH_QUERIES:
        trigger_type = search_group["trigger_type"]
        all_articles = []

        for query in search_group["queries"]:
            logger.info("news_pr: searching '%s' for %s triggers...", query[:60], trigger_type)

            # Try Google News first
            articles = _search_google_news(query)
            all_articles.extend(articles)
            time.sleep(REQUEST_DELAY)

            # Try NewsAPI as supplement
            newsapi_articles = _search_newsapi(query)
            all_articles.extend(newsapi_articles)
            time.sleep(REQUEST_DELAY)

        logger.info("news_pr: found %d articles for %s", len(all_articles), trigger_type)

        # Deduplicate by company name
        seen_companies: set[str] = set()
        with get_connection(DB_PATH) as conn:
            for article in all_articles:
                norm_name = normalize_name(article["company_name"])
                if not norm_name or norm_name in seen_companies:
                    continue
                seen_companies.add(norm_name)

                account_id = _upsert_account(conn, article["company_name"])
                if not account_id:
                    continue

                if _insert_trigger(conn, account_id, trigger_type, article["date"], {
                    "headline": article["title"][:500],
                    "url": article["url"][:500],
                }):
                    total += 1

    logger.info("news_pr: created %d total triggers", total)
    return total
