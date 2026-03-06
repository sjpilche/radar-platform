"""
collectors/tech_stack.py -- Technology stack detection collector.

Identifies companies using specific finance/accounting/ERP tools by
analyzing job postings and public tech stack data. Companies using
outdated or fragmented tools are better prospects.

Data sources:
  - BuiltWith API (if BUILTWITH_API_KEY set) -- website tech detection
  - Job posting analysis (keywords in job descriptions)
  - Google News RSS for tech adoption announcements

Trigger types produced:
  - legacy_tech: company using outdated tools (QuickBooks, spreadsheets, legacy ERP)
  - tech_transition: company actively switching technology
  - fragmented_stack: company using many disconnected tools
"""

import csv
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import quote_plus, urlencode

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, INBOX_DIR
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)

USER_AGENT = "FinanceLeadRadar/1.0 (hello@jakecfo.com)"
REQUEST_DELAY = 0.5

# ---------------------------------------------------------------------------
# Tech stack classification rules
# ---------------------------------------------------------------------------

LEGACY_TOOLS = {
    "quickbooks", "quickbooks desktop", "quickbooks enterprise",
    "peachtree", "sage 50", "sage 100", "sage 300",
    "great plains", "dynamics gp",
    "mas 90", "mas 200",
    "spreadsheets", "excel-based", "manual spreadsheets",
}

MODERN_TOOLS = {
    "netsuite", "sage intacct", "workday", "oracle cloud",
    "sap s/4hana", "microsoft dynamics 365",
}

CONSTRUCTION_LEGACY = {
    "viewpoint vista", "viewpoint spectrum", "foundation software",
    "computer guidance", "maxwell systems", "dexter + chaney",
    "timberline", "master builder",
}


def _classify_tech(tools_mentioned: list[str]) -> str | None:
    """Classify a company's tech situation based on tools mentioned."""
    tools_lower = {t.lower().strip() for t in tools_mentioned}

    legacy_count = len(tools_lower & LEGACY_TOOLS) + len(tools_lower & CONSTRUCTION_LEGACY)
    modern_count = len(tools_lower & MODERN_TOOLS)

    # Transition: mentions both old and new
    if legacy_count > 0 and modern_count > 0:
        return "tech_transition"

    # Legacy only
    if legacy_count > 0:
        return "legacy_tech"

    # Many disconnected tools = fragmented
    if len(tools_mentioned) >= 4:
        return "fragmented_stack"

    return None


def _builtwith_lookup(domain: str) -> list[str]:
    """Look up technologies used by a domain via BuiltWith API."""
    api_key = os.environ.get("BUILTWITH_API_KEY")
    if not api_key:
        return []

    params = urlencode({"KEY": api_key, "LOOKUP": domain})
    url = f"https://api.builtwith.com/free1/api.json?{params}"

    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            techs = []
            for group in data.get("groups", []):
                for cat in group.get("categories", []):
                    for tech in cat.get("live", []):
                        techs.append(tech.get("Name", ""))
            return [t for t in techs if t]
    except Exception as e:
        logger.warning("BuiltWith lookup failed for %s: %s", domain, e)
        return []


def _process_job_csv() -> list[dict]:
    """Process job posting CSVs looking for tech stack mentions."""
    results = []
    csv_files = list(INBOX_DIR.glob("techstack*.csv")) + list(INBOX_DIR.glob("jobs_tech*.csv"))

    for csv_file in csv_files:
        logger.info("tech_stack: reading %s", csv_file.name)
        with open(csv_file, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                company = row.get("company_name", "").strip() or row.get("company", "").strip()
                if not company:
                    continue

                tools = []
                tools_raw = row.get("tools", "") or row.get("technologies", "") or row.get("tech_stack", "")
                if tools_raw:
                    tools = [t.strip() for t in tools_raw.split(",") if t.strip()]

                desc = row.get("description", "") or row.get("job_description", "")
                if desc:
                    tools.extend(_extract_tools_from_text(desc))

                if tools:
                    trigger_type = _classify_tech(tools)
                    if trigger_type:
                        results.append({
                            "company_name": company,
                            "trigger_type": trigger_type,
                            "tools": list(set(tools)),
                            "date": row.get("date", date.today().isoformat()),
                        })

        processed = csv_file.with_suffix(".csv.done")
        csv_file.rename(processed)

    return results


def _extract_tools_from_text(text: str) -> list[str]:
    """Extract finance tool mentions from text."""
    text_lower = text.lower()
    found = []

    all_tools = LEGACY_TOOLS | MODERN_TOOLS | CONSTRUCTION_LEGACY
    for tool in all_tools:
        if tool in text_lower:
            found.append(tool)

    return found


def _search_news_for_tech() -> list[dict]:
    """Search Google News for companies discussing finance tech changes."""
    queries = [
        '"replacing QuickBooks" OR "outgrowing QuickBooks" OR "upgrading from spreadsheets"',
        '"implementing NetSuite" OR "migrating to Sage Intacct" OR "construction accounting software"',
    ]

    results = []
    for query in queries:
        encoded_q = quote_plus(query)
        url = f"https://news.google.com/rss/search?q={encoded_q}+when:14d&hl=en-US&gl=US&ceid=US:en"

        data_bytes = _http_get(url)
        if not data_bytes:
            continue

        try:
            root = ET.fromstring(data_bytes)
            for item in root.findall(".//item")[:10]:
                title_el = item.find("title")
                title = title_el.text if title_el is not None and title_el.text else ""

                company = _extract_company(title)
                if not company:
                    continue

                tools = _extract_tools_from_text(title)
                trigger_type = _classify_tech(tools) if tools else "tech_transition"

                pubdate_el = item.find("pubDate")
                pub_date = pubdate_el.text if pubdate_el is not None and pubdate_el.text else ""
                filed_date = date.today().isoformat()
                if pub_date:
                    try:
                        dt = datetime.strptime(pub_date[:25], "%a, %d %b %Y %H:%M:%S")
                        filed_date = dt.date().isoformat()
                    except ValueError:
                        pass

                results.append({
                    "company_name": company,
                    "trigger_type": trigger_type,
                    "tools": tools,
                    "date": filed_date,
                    "headline": title,
                })
        except ET.ParseError:
            pass
        time.sleep(REQUEST_DELAY)

    return results


def _http_get(url: str) -> bytes | None:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as e:
        logger.warning("HTTP request failed: %s -- %s", url[:100], e)
        return None


def _extract_company(title: str) -> str | None:
    patterns = [
        r"^(.+?)\s+(?:announces?|implements?|migrates?|selects?|switches?|replaces?|upgrades?|adopts?)\b",
        r"^(.+?)\s+(?:is switching|is replacing|is migrating|is implementing|will switch)\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, title, re.IGNORECASE)
        if m:
            name = m.group(1).strip().strip('"\'')
            if len(name) > 3 and not name.lower().startswith(("how ", "why ", "the ", "what ", "top ")):
                return name
    return None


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
        (account_id, trigger_type, trigger_date, json.dumps(payload), "tech_stack"),
    )
    return True


def run() -> int:
    """Detect technology stack signals. Returns trigger count."""
    total = 0
    all_items: list[dict] = []

    # Source 1: Job posting CSVs
    all_items.extend(_process_job_csv())

    # Source 2: Google News
    all_items.extend(_search_news_for_tech())

    if not all_items:
        logger.info("tech_stack: no tech stack signals found.")
        return 0

    logger.info("tech_stack: processing %d items.", len(all_items))

    seen: set[str] = set()
    with get_connection(DB_PATH) as conn:
        for item in all_items:
            norm = normalize_name(item["company_name"])
            key = f"{norm}:{item['trigger_type']}"
            if not norm or key in seen:
                continue
            seen.add(key)

            account_id = _upsert_account(conn, item["company_name"])
            if not account_id:
                continue

            if _insert_trigger(conn, account_id, item["trigger_type"], item.get("date", date.today().isoformat()), {
                "tools": item.get("tools", []),
                "headline": item.get("headline", ""),
            }):
                total += 1

    logger.info("tech_stack: created %d triggers", total)
    return total
