"""
collectors/visitor_intent.py -- Website visitor intent collector.

Reverse-IP lookup to identify companies visiting the Jake CFO website.
If a company visits key pages (pricing, demo, data-rehab), they're warm leads.

Data sources:
  - Leadfeeder / Clearbit Reveal API (if LEADFEEDER_API_KEY or CLEARBIT_KEY set)
  - CSV export from analytics tools (manual drops in inbox)
  - Server access logs with IP-based company resolution

Trigger types produced:
  - website_visitor: company visited the website
  - high_intent_visitor: company visited pricing/demo/contact pages
"""

import csv
import json
import logging
import os
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, INBOX_DIR
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)

# Pages that indicate high purchase intent
HIGH_INTENT_PAGES = {
    "/pricing", "/demo", "/data-rehab", "/contact", "/diagnostic",
    "/live-demo", "/schedule", "/book", "/trial", "/signup",
    "/solutions", "/case-study", "/roi",
}


def _is_high_intent(pages_visited: list[str]) -> bool:
    """Check if any visited pages indicate purchase intent."""
    for page in pages_visited:
        path = page.strip().lower().split("?")[0]
        if path in HIGH_INTENT_PAGES or any(hp in path for hp in HIGH_INTENT_PAGES):
            return True
    return False


def _leadfeeder_fetch() -> list[dict]:
    """Fetch recent visitors from Leadfeeder API."""
    api_key = os.environ.get("LEADFEEDER_API_KEY")
    if not api_key:
        return []

    url = "https://api.leadfeeder.com/accounts?sort=-latest_visit&page_size=50"
    req = Request(url, headers={
        "Authorization": f"Token token={api_key}",
        "Accept": "application/vnd.api+json",
    })

    try:
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            visitors = []
            for item in data.get("data", []):
                attrs = item.get("attributes", {})
                name = attrs.get("name", "")
                if not name or name.lower() in ("isp", "unknown"):
                    continue
                visitors.append({
                    "company_name": name,
                    "industry": attrs.get("industry", {}).get("value", ""),
                    "employee_count": attrs.get("employee_count", 0),
                    "pages": [v.get("url", "") for v in attrs.get("visits", [])],
                    "visit_count": attrs.get("visit_count", 1),
                    "date": attrs.get("last_visit_date", date.today().isoformat()),
                })
            return visitors
    except Exception as e:
        logger.warning("Leadfeeder API failed: %s", e)
        return []


def _clearbit_reveal(ip_address: str) -> dict | None:
    """Reveal company from IP via Clearbit."""
    api_key = os.environ.get("CLEARBIT_KEY")
    if not api_key:
        return None

    url = f"https://reveal.clearbit.com/v1/companies/find?ip={ip_address}"
    req = Request(url, headers={"Authorization": f"Bearer {api_key}"})

    try:
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            company = data.get("company", {})
            if company and company.get("name"):
                return {
                    "company_name": company["name"],
                    "industry": company.get("category", {}).get("industry", ""),
                    "employee_count": company.get("metrics", {}).get("employees", 0),
                }
    except Exception:
        pass
    return None


def _process_csv_exports() -> list[dict]:
    """Process visitor CSV exports from inbox."""
    visitors = []
    csv_files = list(INBOX_DIR.glob("visitor*.csv")) + list(INBOX_DIR.glob("analytics*.csv"))

    for csv_file in csv_files:
        logger.info("visitor_intent: reading %s", csv_file.name)
        with open(csv_file, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                company = row.get("company_name", "").strip() or row.get("company", "").strip()
                if not company:
                    continue

                pages = []
                pages_raw = row.get("pages_visited", "") or row.get("pages", "")
                if pages_raw:
                    pages = [p.strip() for p in pages_raw.split("|")]

                visitors.append({
                    "company_name": company,
                    "industry": row.get("industry", "").strip(),
                    "pages": pages,
                    "visit_count": int(row.get("visit_count", "1") or "1"),
                    "date": row.get("date", date.today().isoformat()),
                })

        processed = csv_file.with_suffix(".csv.done")
        csv_file.rename(processed)

    return visitors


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
        (name, industry or None),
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
        (account_id, trigger_type, trigger_date, json.dumps(payload), "visitor_intent"),
    )
    return True


def run() -> int:
    """Collect website visitor signals. Returns trigger count."""
    total = 0
    all_visitors: list[dict] = []

    # Source 1: Leadfeeder API
    all_visitors.extend(_leadfeeder_fetch())

    # Source 2: CSV exports
    all_visitors.extend(_process_csv_exports())

    if not all_visitors:
        logger.info("visitor_intent: no visitor data available. Set LEADFEEDER_API_KEY or drop visitor*.csv in inbox.")
        return 0

    logger.info("visitor_intent: processing %d visitors.", len(all_visitors))

    seen: set[str] = set()
    with get_connection(DB_PATH) as conn:
        for visitor in all_visitors:
            norm = normalize_name(visitor["company_name"])
            if not norm or norm in seen:
                continue
            seen.add(norm)

            account_id = _upsert_account(conn, visitor["company_name"], visitor.get("industry") or None)
            if not account_id:
                continue

            pages = visitor.get("pages", [])
            high_intent = _is_high_intent(pages)
            trigger_type = "high_intent_visitor" if high_intent else "website_visitor"

            payload = {
                "visit_count": visitor.get("visit_count", 1),
                "pages": pages[:10],
                "high_intent": high_intent,
            }

            if _insert_trigger(conn, account_id, trigger_type, visitor.get("date", date.today().isoformat()), payload):
                total += 1

    logger.info("visitor_intent: created %d triggers (%d visitors processed).", total, len(seen))
    return total
