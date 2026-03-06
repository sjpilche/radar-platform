"""
collectors/funding.py -- Funding & PE acquisition collector.

Detects:
  - Funding rounds          -> funding_round trigger
  - Large growth rounds     -> growth_funding trigger
  - PE acquisitions         -> pe_acquisition trigger

Data sources (in priority order):
  1. Crunchbase API (if CRUNCHBASE_API_KEY set)
  2. Google News RSS for funding/PE announcements (free fallback)
  3. CSV inbox files (manual drops)
"""

import csv
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import quote_plus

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
GROWTH_FUNDING_THRESHOLD_M = 20.0  # $20M+ = growth funding

FUNDING_QUERIES = [
    '"series a" OR "series b" OR "series c" OR "raised" AND "million" AND "funding"',
    '"growth equity" OR "growth round" OR "venture funding" AND "million"',
]

PE_QUERIES = [
    '"acquired by" AND "private equity"',
    '"PE acquisition" OR "leveraged buyout" OR "management buyout"',
    '"portfolio company" AND ("acquired" OR "acquisition")',
]


def _http_get(url: str) -> bytes | None:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as e:
        logger.warning("HTTP request failed: %s -- %s", url[:100], e)
        return None


def _extract_amount_millions(text: str) -> float | None:
    """Extract dollar amount in millions from text. Returns value in millions."""
    # Order matters: check billion patterns before million to avoid false matches
    billion_patterns = [
        r"\$(\d+(?:\.\d+)?)\s*(?:billion|bn|b)\b",
        r"(\d+(?:\.\d+)?)\s*(?:billion|bn)\s*(?:dollar|usd|\$)",
    ]
    million_patterns = [
        r"\$(\d+(?:\.\d+)?)\s*(?:million|mm|m)\b",
        r"(\d+(?:\.\d+)?)\s*(?:million|mm)\s*(?:dollar|usd|\$)",
    ]
    for pattern in billion_patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return float(m.group(1)) * 1000

    for pattern in million_patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return float(m.group(1))

    return None


def _extract_company_from_headline(title: str) -> str | None:
    """Extract company name from funding/PE headline."""
    patterns = [
        r"^(.+?)\s+(?:raises?|secures?|closes?|lands?|receives?|gets?)\s+\$",
        r"^(.+?)\s+(?:raises?|secures?|closes?)\s+(?:series|round|funding)",
        r"^(.+?)\s+(?:acquired by|bought by|purchased by)",
        r"(?:acquires?|buys?|purchases?)\s+(.+?)(?:\s+for|\s+in|\s*$)",
    ]
    for pattern in patterns:
        m = re.search(pattern, title, re.IGNORECASE)
        if m:
            name = m.group(1).strip().strip('"\'')
            if len(name) > 3 and not name.lower().startswith(("how ", "why ", "the ")):
                return name
    return None


def _search_google_news_rss(query: str, days_back: int = 14) -> list[dict]:
    """Search Google News RSS."""
    encoded_q = quote_plus(query)
    url = f"https://news.google.com/rss/search?q={encoded_q}+when:{days_back}d&hl=en-US&gl=US&ceid=US:en"

    data = _http_get(url)
    if not data:
        return []

    results = []
    try:
        from datetime import datetime
        root = ET.fromstring(data)
        for item in root.findall(".//item")[:20]:
            title = item.findtext("title", "")
            link = item.findtext("link", "")
            pub_date = item.findtext("pubDate", "")

            filed_date = date.today().isoformat()
            if pub_date:
                try:
                    dt = datetime.strptime(pub_date[:25], "%a, %d %b %Y %H:%M:%S")
                    filed_date = dt.date().isoformat()
                except ValueError:
                    pass

            company = _extract_company_from_headline(title)
            if company:
                amount = _extract_amount_millions(title)
                results.append({
                    "company_name": company,
                    "headline": title,
                    "url": link,
                    "date": filed_date,
                    "amount_m": amount,
                })
    except ET.ParseError:
        pass

    return results


def _collect_crunchbase() -> list[dict]:
    """Collect from Crunchbase API if key is set."""
    api_key = os.environ.get("CRUNCHBASE_API_KEY")
    if not api_key:
        return []

    # Crunchbase Basic API -- recent funding rounds
    url = (
        f"https://api.crunchbase.com/api/v4/searches/funding_rounds?"
        f"user_key={api_key}"
    )

    payload = json.dumps({
        "field_ids": ["funded_organization_identifier", "money_raised", "announced_on", "investment_type"],
        "order": [{"field_id": "announced_on", "sort": "desc"}],
        "limit": 50,
    }).encode("utf-8")

    req = Request(url, data=payload, headers={
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    }, method="POST")

    try:
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
    except Exception as e:
        logger.warning("Crunchbase API failed: %s", e)
        return []

    results = []
    for entity in data.get("entities", []):
        props = entity.get("properties", {})
        org = props.get("funded_organization_identifier", {})
        amount = props.get("money_raised", {}).get("value_usd", 0)

        if org.get("value"):
            results.append({
                "company_name": org["value"],
                "headline": f"{org['value']} raised ${amount / 1_000_000:.1f}M",
                "url": f"https://crunchbase.com/organization/{org.get('permalink', '')}",
                "date": props.get("announced_on", date.today().isoformat()),
                "amount_m": amount / 1_000_000 if amount else None,
            })

    return results


def _collect_csv() -> list[dict]:
    """Collect from CSV inbox files."""
    csv_files = list(INBOX_DIR.glob("funding*.csv")) + list(INBOX_DIR.glob("pe_*.csv"))
    results = []
    for csv_file in csv_files:
        logger.info("funding: reading %s", csv_file.name)
        with open(csv_file, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                company = row.get("company_name", "").strip()
                if not company:
                    continue
                amount = None
                if row.get("amount"):
                    try:
                        amount = float(row["amount"])
                    except ValueError:
                        pass
                results.append({
                    "company_name": company,
                    "headline": row.get("headline", f"{company} funding"),
                    "url": row.get("url", ""),
                    "date": row.get("date", date.today().isoformat()),
                    "amount_m": amount,
                    "type": row.get("type", "funding"),  # "funding" or "pe_acquisition"
                })
        processed = csv_file.with_suffix(".csv.done")
        csv_file.rename(processed)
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
        "SELECT 1 FROM triggers WHERE account_id = ? AND trigger_type = ? AND trigger_date = ? LIMIT 1",
        (account_id, trigger_type, trigger_date),
    ).fetchone()
    if existing:
        return False
    conn.execute(
        "INSERT INTO triggers (account_id, trigger_type, trigger_date, payload_json, source) VALUES (?, ?, ?, ?, ?)",
        (account_id, trigger_type, trigger_date, json.dumps(payload), "funding"),
    )
    return True


def run() -> int:
    """Collect funding & PE data. Returns trigger count."""
    all_items: list[dict] = []

    # 1. Crunchbase
    cb_results = _collect_crunchbase()
    logger.info("funding: %d results from Crunchbase", len(cb_results))
    all_items.extend(cb_results)

    # 2. Google News for funding
    for query in FUNDING_QUERIES:
        results = _search_google_news_rss(query)
        all_items.extend(results)
        time.sleep(0.5)

    # 3. Google News for PE
    pe_items: list[dict] = []
    for query in PE_QUERIES:
        results = _search_google_news_rss(query)
        for r in results:
            r["type"] = "pe_acquisition"
        pe_items.extend(results)
        time.sleep(0.5)

    # 4. CSV inbox
    csv_items = _collect_csv()
    all_items.extend([i for i in csv_items if i.get("type") != "pe_acquisition"])
    pe_items.extend([i for i in csv_items if i.get("type") == "pe_acquisition"])

    logger.info("funding: %d funding items, %d PE items total", len(all_items), len(pe_items))

    total = 0
    seen: set[str] = set()

    # Process funding items
    with get_connection(DB_PATH) as conn:
        for item in all_items:
            norm = normalize_name(item["company_name"])
            if not norm or norm in seen:
                continue
            seen.add(norm)

            account_id = _upsert_account(conn, item["company_name"])
            if not account_id:
                continue

            # Classify: growth_funding if >= threshold, else funding_round
            amount = item.get("amount_m")
            if amount and amount >= GROWTH_FUNDING_THRESHOLD_M:
                trigger_type = "growth_funding"
            else:
                trigger_type = "funding_round"

            if _insert_trigger(conn, account_id, trigger_type, item["date"], {
                "headline": item.get("headline", "")[:500],
                "url": item.get("url", "")[:500],
                "amount_m": amount,
            }):
                total += 1

    # Process PE items
    with get_connection(DB_PATH) as conn:
        for item in pe_items:
            norm = normalize_name(item["company_name"])
            if not norm or norm in seen:
                continue
            seen.add(norm)

            account_id = _upsert_account(conn, item["company_name"])
            if not account_id:
                continue

            if _insert_trigger(conn, account_id, "pe_acquisition", item["date"], {
                "headline": item.get("headline", "")[:500],
                "url": item.get("url", "")[:500],
            }):
                total += 1

    logger.info("funding: created %d triggers", total)
    return total
