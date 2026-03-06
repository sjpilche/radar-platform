"""
collectors/job_classifier.py -- Enhanced job posting classifier.

Extends the basic job_posts_stub with detection for:
  - CONSTRUCTION_COMPANY  -- company is in construction industry
  - DATA_QUALITY_PAIN     -- hiring data analysts/engineers/quality roles
  - COMPLIANCE_PRESSURE   -- hiring SOX/SOC 2/internal audit roles
  - CFO_DEPARTURE         -- signals of CFO leaving (title changes, job posts)

Reads from:
  1. CSV files in data/inbox/ (jobs_*.csv, hiring_*.csv)
  2. Google News RSS for job-related announcements

Expects CSV columns: company_name, job_title, location, source_url, industry
"""

import csv
import json
import logging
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

from config import DB_PATH, INBOX_DIR
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)

USER_AGENT = "FinanceLeadRadar/1.0 (hello@jakecfo.com)"

# ---------------------------------------------------------------------------
# Classification keywords
# ---------------------------------------------------------------------------

CONSTRUCTION_INDUSTRY_KEYWORDS = [
    "construction", "general contractor", "subcontractor", "specialty contractor",
    "engineering & construction", "building", "civil engineering", "infrastructure",
    "electrical contractor", "plumbing contractor", "hvac contractor",
    "concrete", "paving", "roofing", "demolition", "excavation",
    "mechanical contractor", "steel erection", "drywall",
]

DATA_QUALITY_KEYWORDS = [
    "data analyst", "data engineer", "data quality", "data governance",
    "data scientist", "bi analyst", "business intelligence",
    "data migration", "etl developer", "data warehouse",
    "data steward", "data architect", "analytics engineer",
    "data cleanup", "data reconciliation", "master data management",
]

COMPLIANCE_KEYWORDS = [
    "sox compliance", "soc 2", "soc2", "internal audit",
    "compliance officer", "compliance analyst", "compliance manager",
    "risk and compliance", "financial controls", "regulatory compliance",
    "audit manager", "internal controls", "sox analyst",
    "grc analyst", "governance risk compliance",
]

CFO_DEPARTURE_KEYWORDS = [
    "interim cfo", "fractional cfo", "acting cfo",
    "cfo search", "cfo transition", "cfo departure",
    "seeking cfo", "cfo vacancy", "chief financial officer search",
]

ACCOUNTING_FIRM_CHANGE_QUERIES = [
    '"changed auditors" OR "new auditing firm" OR "audit firm transition"',
    '"switched accounting firm" OR "new accounting firm" OR "auditor rotation"',
]


def _classify_for_new_signals(title: str, industry: str | None = None) -> list[str]:
    """Classify a job title/industry into zero or more trigger types."""
    triggers = []
    t = title.lower()
    ind = (industry or "").lower()

    # Construction industry detection
    for kw in CONSTRUCTION_INDUSTRY_KEYWORDS:
        if kw in ind or kw in t:
            triggers.append("construction_company")
            break

    # Data quality pain detection
    for kw in DATA_QUALITY_KEYWORDS:
        if kw in t:
            triggers.append("data_quality_pain")
            break

    # Compliance pressure detection
    for kw in COMPLIANCE_KEYWORDS:
        if kw in t:
            triggers.append("compliance_pressure")
            break

    # CFO departure detection
    for kw in CFO_DEPARTURE_KEYWORDS:
        if kw in t:
            triggers.append("cfo_departure")
            break

    return triggers


def _search_google_news(query: str, days_back: int = 14) -> list[dict]:
    """Search Google News RSS."""
    encoded_q = quote_plus(query)
    url = f"https://news.google.com/rss/search?q={encoded_q}+when:{days_back}d&hl=en-US&gl=US&ceid=US:en"

    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=15) as resp:
            data = resp.read()
    except Exception:
        return []

    results = []
    try:
        root = ET.fromstring(data)
        for item in root.findall(".//item")[:15]:
            title = item.findtext("title", "")
            link = item.findtext("link", "")
            pub = item.findtext("pubDate", "")
            filed_date = date.today().isoformat()
            if pub:
                try:
                    dt = datetime.strptime(pub[:25], "%a, %d %b %Y %H:%M:%S")
                    filed_date = dt.date().isoformat()
                except ValueError:
                    pass

            # Try to extract company name
            import re
            m = re.match(r"^(.+?)\s+(?:announces?|hires?|appoints?|names?|selects?|switches?|changes?)\b", title, re.IGNORECASE)
            if m:
                name = m.group(1).strip().strip('"\'')
                if len(name) > 3:
                    results.append({
                        "company_name": name,
                        "headline": title,
                        "url": link,
                        "date": filed_date,
                    })
    except ET.ParseError:
        pass

    return results


def _upsert_account(conn, company_name: str, industry: str | None = None) -> int:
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


def _insert_trigger(conn, account_id: int, trigger_type: str, trigger_date: str, payload: dict) -> bool:
    existing = conn.execute(
        "SELECT 1 FROM triggers WHERE account_id = ? AND trigger_type = ? AND trigger_date = ? LIMIT 1",
        (account_id, trigger_type, trigger_date),
    ).fetchone()
    if existing:
        return False
    conn.execute(
        "INSERT INTO triggers (account_id, trigger_type, trigger_date, payload_json, source) VALUES (?, ?, ?, ?, ?)",
        (account_id, trigger_type, trigger_date, json.dumps(payload), "job_classifier"),
    )
    return True


def run() -> int:
    """Classify job postings and news for new signal types. Returns trigger count."""
    total = 0

    # --- 1. Process CSV inbox files ---
    # job_classifier runs BEFORE job_posts_stub in the pipeline, so CSV files
    # are still live .csv (not yet renamed to .done). We do NOT rename them
    # here — job_posts_stub handles that after it processes them.
    csv_files = list(INBOX_DIR.glob("jobs*.csv")) + list(INBOX_DIR.glob("hiring*.csv"))
    for csv_file in csv_files:
        try:
            with open(csv_file, encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                with get_connection(DB_PATH) as conn:
                    for row in reader:
                        company = row.get("company_name", "").strip()
                        title = row.get("job_title", "").strip()
                        industry = row.get("industry", "").strip() or None
                        if not company:
                            continue

                        triggers = _classify_for_new_signals(title, industry)
                        if not triggers:
                            continue

                        account_id = _upsert_account(conn, company, industry)
                        if not account_id:
                            continue

                        for trigger_type in triggers:
                            if _insert_trigger(conn, account_id, trigger_type, date.today().isoformat(), {
                                "title": title[:200],
                                "industry": industry or "",
                            }):
                                total += 1
        except Exception as e:
            logger.warning("job_classifier: error reading %s: %s", csv_file.name, e)

    # --- 2. News-based detection for accounting firm changes ---
    for query in ACCOUNTING_FIRM_CHANGE_QUERIES:
        logger.info("job_classifier: searching news for accounting firm changes...")
        articles = _search_google_news(query)
        time.sleep(0.5)

        with get_connection(DB_PATH) as conn:
            seen: set[str] = set()
            for article in articles:
                norm = normalize_name(article["company_name"])
                if not norm or norm in seen:
                    continue
                seen.add(norm)

                account_id = _upsert_account(conn, article["company_name"])
                if not account_id:
                    continue

                if _insert_trigger(conn, account_id, "accounting_firm_change", article["date"], {
                    "headline": article["headline"][:500],
                    "url": article.get("url", "")[:500],
                }):
                    total += 1

    # --- 3. News-based detection for CFO departures ---
    cfo_departure_queries = [
        '"CFO departure" OR "CFO resigned" OR "CFO steps down"',
        '"interim CFO" OR "CFO vacancy" OR "CFO transition"',
    ]
    for query in cfo_departure_queries:
        logger.info("job_classifier: searching news for CFO departures...")
        articles = _search_google_news(query)
        time.sleep(0.5)

        with get_connection(DB_PATH) as conn:
            seen_dep: set[str] = set()
            for article in articles:
                norm = normalize_name(article["company_name"])
                if not norm or norm in seen_dep:
                    continue
                seen_dep.add(norm)

                account_id = _upsert_account(conn, article["company_name"])
                if not account_id:
                    continue

                if _insert_trigger(conn, account_id, "cfo_departure", article["date"], {
                    "headline": article["headline"][:500],
                    "url": article.get("url", "")[:500],
                }):
                    total += 1

    logger.info("job_classifier: created %d triggers", total)
    return total
