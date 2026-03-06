"""
collectors/competitive_intel.py -- Competitive intelligence collector.

Monitors competitor activity to find companies that may be underserved
or switching providers:
  1. Google News RSS for competitor mentions (QuickBooks pain, ERP complaints)
  2. G2/Capterra review signals via news mentions
  3. Detects companies publicly discussing finance tool frustrations

Trigger types produced:
  - competitor_frustration: company expressing pain with current tools
  - erp_migration: company switching/evaluating ERPs (supplements news_pr)
"""

import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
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
# Search queries targeting competitor pain points
# ---------------------------------------------------------------------------

COMPETITOR_QUERIES: list[dict] = [
    # QuickBooks pain / outgrowing
    {
        "queries": [
            '"outgrowing QuickBooks" OR "QuickBooks limitations" OR "replacing QuickBooks"',
            '"QuickBooks frustration" OR "QuickBooks problems" OR "need better than QuickBooks"',
        ],
        "trigger_type": "competitor_frustration",
        "tool_mentioned": "QuickBooks",
    },
    # Sage pain
    {
        "queries": [
            '"switching from Sage" OR "Sage 300 problems" OR "replacing Sage"',
            '"Sage Intacct migration" OR "outgrowing Sage" OR "Sage limitations"',
        ],
        "trigger_type": "competitor_frustration",
        "tool_mentioned": "Sage",
    },
    # Construction-specific ERP pain (Viewpoint, Procore, Foundation)
    {
        "queries": [
            '"Viewpoint Vista problems" OR "replacing Viewpoint" OR "Viewpoint frustration"',
            '"Procore accounting" OR "Foundation Software problems" OR "construction ERP issues"',
        ],
        "trigger_type": "competitor_frustration",
        "tool_mentioned": "Construction ERP",
    },
    # General finance automation search (people looking for solutions)
    {
        "queries": [
            '"automate accounts receivable" OR "AR automation" AND "construction"',
            '"finance automation" OR "automate month end close" OR "reconciliation automation"',
        ],
        "trigger_type": "competitor_frustration",
        "tool_mentioned": "manual_process",
    },
    # Companies explicitly evaluating new finance tools
    {
        "queries": [
            '"evaluating ERP" OR "ERP selection" OR "ERP RFP"',
            '"finance software evaluation" OR "accounting system RFP"',
        ],
        "trigger_type": "erp_migration",
        "tool_mentioned": "ERP evaluation",
    },
]


def _http_get(url: str) -> bytes | None:
    """GET with User-Agent."""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as e:
        logger.warning("HTTP request failed: %s -- %s", url[:100], e)
        return None


def _extract_company_from_title(title: str) -> str | None:
    """Heuristic: pull company name from a news headline."""
    patterns = [
        r"^(.+?)\s+(?:announces?|to announce|plans?|launches?|implements?|migrates?|selects?|switches?|signs?|evaluates?|replaces?|drops?|ditches?|complains?)\b",
        r"^(.+?)\s+(?:is switching|is replacing|is evaluating|is migrating|will switch|will replace)\b",
        r"(?:at|from)\s+(.+?)(?:\s+says?|\s+reports?|\s+announces?|\s*$)",
    ]
    for pattern in patterns:
        m = re.search(pattern, title, re.IGNORECASE)
        if m:
            name = m.group(1).strip().strip('"\'')
            if len(name) > 3 and not name.lower().startswith(("how ", "why ", "the ", "what ", "top ")):
                return name
    return None


def _search_google_news(query: str, days_back: int = 14) -> list[dict]:
    """Search Google News RSS."""
    encoded_q = quote_plus(query)
    url = f"https://news.google.com/rss/search?q={encoded_q}+when:{days_back}d&hl=en-US&gl=US&ceid=US:en"

    data = _http_get(url)
    if not data:
        return []

    results = []
    try:
        root = ET.fromstring(data)
        for item in root.findall(".//item")[:15]:
            title_el = item.find("title")
            link_el = item.find("link")
            pubdate_el = item.find("pubDate")

            title = title_el.text if title_el is not None and title_el.text else ""
            link = link_el.text if link_el is not None and link_el.text else ""
            pub_date = pubdate_el.text if pubdate_el is not None and pubdate_el.text else ""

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


def _upsert_account(conn, company_name: str) -> int:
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
        (account_id, trigger_type, trigger_date, json.dumps(payload), "competitive_intel"),
    )
    return True


def run() -> int:
    """Collect competitive intelligence signals. Returns trigger count."""
    total = 0

    for group in COMPETITOR_QUERIES:
        trigger_type = group["trigger_type"]
        tool_mentioned = group["tool_mentioned"]
        all_articles = []

        for query in group["queries"]:
            logger.info("competitive_intel: searching '%s'...", query[:60])
            articles = _search_google_news(query)
            all_articles.extend(articles)
            time.sleep(REQUEST_DELAY)

        logger.info("competitive_intel: found %d articles for %s (%s)", len(all_articles), trigger_type, tool_mentioned)

        seen: set[str] = set()
        with get_connection(DB_PATH) as conn:
            for article in all_articles:
                norm = normalize_name(article["company_name"])
                if not norm or norm in seen:
                    continue
                seen.add(norm)

                account_id = _upsert_account(conn, article["company_name"])
                if not account_id:
                    continue

                if _insert_trigger(conn, account_id, trigger_type, article["date"], {
                    "headline": article["title"][:500],
                    "url": article["url"][:500],
                    "tool_mentioned": tool_mentioned,
                }):
                    total += 1

    logger.info("competitive_intel: created %d triggers", total)
    return total
