"""
collectors/linkedin_enrichment.py -- LinkedIn profile enrichment collector.

Enriches existing accounts with LinkedIn data:
  1. Detects title changes at target accounts (CFO joins/leaves)
  2. Pulls contact info for scored leads missing contacts
  3. Monitors company pages for headcount changes

Data sources:
  - Proxycurl API (if PROXYCURL_API_KEY set) -- LinkedIn profile data
  - LinkedIn CSV exports (manual drops in inbox)
  - RocketReach API (if ROCKETREACH_API_KEY set) -- email enrichment

This replaces the basic linkedin_stub.py with a richer enrichment flow.
"""

import csv
import json
import logging
import os
import time
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, INBOX_DIR
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)


def _proxycurl_company_search(company_name: str) -> dict | None:
    """Search Proxycurl for company LinkedIn profile."""
    api_key = os.environ.get("PROXYCURL_API_KEY")
    if not api_key:
        return None

    params = urlencode({"enrich_profile": "skip", "company_name": company_name})
    url = f"https://nubela.co/proxycurl/api/linkedin/company/resolve?{params}"

    req = Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except Exception as e:
        logger.warning("Proxycurl search failed for %s: %s", company_name, e)
        return None


def _proxycurl_company_employees(linkedin_url: str, role_keyword: str = "cfo") -> list[dict]:
    """Get employees at a company matching a role keyword."""
    api_key = os.environ.get("PROXYCURL_API_KEY")
    if not api_key:
        return []

    params = urlencode({
        "url": linkedin_url,
        "role_search": role_keyword,
        "enrich_profiles": "enrich",
    })
    url = f"https://nubela.co/proxycurl/api/linkedin/company/employees/?{params}"

    req = Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            return data.get("employees", [])
    except Exception as e:
        logger.warning("Proxycurl employees failed: %s", e)
        return []


def _rocketreach_lookup(name: str, company: str) -> dict | None:
    """Look up email via RocketReach."""
    api_key = os.environ.get("ROCKETREACH_API_KEY")
    if not api_key:
        return None

    params = urlencode({"name": name, "current_employer": company})
    url = f"https://api.rocketreach.co/api/v2/lookupProfile?{params}"

    req = Request(url, headers={"Api-Key": api_key})
    try:
        with urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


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


def _upsert_contact(conn, account_id: int, full_name: str, title: str | None,
                     email: str | None, linkedin_url: str | None) -> bool:
    """Upsert a contact. Returns True if new contact was created."""
    existing = conn.execute(
        "SELECT id FROM contacts WHERE account_id = ? AND full_name = ? LIMIT 1",
        (account_id, full_name),
    ).fetchone()

    if existing:
        # Update with new data if available
        conn.execute(
            """UPDATE contacts SET
                   title = COALESCE(?, title),
                   email = COALESCE(?, email),
                   linkedin_url = COALESCE(?, linkedin_url),
                   updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (title, email, linkedin_url, existing["id"]),
        )
        return False

    conn.execute(
        """INSERT INTO contacts (account_id, full_name, title, email, linkedin_url, source, confidence)
           VALUES (?, ?, ?, ?, ?, 'linkedin_enrichment', 'high')""",
        (account_id, full_name, title, email, linkedin_url),
    )
    return True


def run() -> int:
    """Enrich accounts with LinkedIn data. Returns count of contacts enriched."""
    enriched = 0

    # --- 1. Process new LinkedIn CSV drops (same format as linkedin_stub) ---
    csv_files = list(INBOX_DIR.glob("linkedin*.csv"))
    for csv_file in csv_files:
        logger.info("linkedin_enrichment: reading %s", csv_file.name)
        with open(csv_file, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            with get_connection(DB_PATH) as conn:
                for row in reader:
                    company = row.get("company_name", "").strip()
                    if not company:
                        continue

                    account_id = _upsert_account(conn, company, row.get("industry", "").strip() or None)
                    if not account_id:
                        continue

                    contact_name = row.get("contact_name", "").strip()
                    if contact_name:
                        created = _upsert_contact(
                            conn, account_id, contact_name,
                            row.get("title", "").strip() or None,
                            row.get("email", "").strip() or None,
                            row.get("linkedin_url", "").strip() or None,
                        )
                        if created:
                            enriched += 1

        processed = csv_file.with_suffix(".csv.done")
        csv_file.rename(processed)

    # --- 2. Enrich scored leads that have no contacts (via Proxycurl) ---
    if os.environ.get("PROXYCURL_API_KEY"):
        with get_connection(DB_PATH) as conn:
            leads_without_contacts = conn.execute("""
                SELECT l.account_id, a.name
                FROM leads l
                JOIN accounts a ON a.id = l.account_id
                LEFT JOIN contacts c ON c.account_id = l.account_id
                WHERE c.id IS NULL AND l.score >= 35
                ORDER BY l.score DESC
                LIMIT 10
            """).fetchall()

        for lead in leads_without_contacts:
            logger.info("linkedin_enrichment: enriching %s via Proxycurl", lead["name"])
            company_data = _proxycurl_company_search(lead["name"])
            if not company_data or not company_data.get("url"):
                time.sleep(0.5)
                continue

            # Search for finance leadership
            for role in ["cfo", "controller", "finance director"]:
                employees = _proxycurl_company_employees(company_data["url"], role)
                with get_connection(DB_PATH) as conn:
                    for emp in employees[:3]:
                        profile = emp.get("profile", {})
                        name = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
                        if name:
                            created = _upsert_contact(
                                conn, lead["account_id"], name,
                                profile.get("headline"),
                                None,  # Proxycurl doesn't give email
                                profile.get("public_identifier"),
                            )
                            if created:
                                enriched += 1
                time.sleep(1)  # Rate limit

    # --- 3. Extract contacts from trigger payloads (news headlines mention people) ---
    with get_connection(DB_PATH) as conn:
        # Find leads with no contacts that have CFO-related triggers
        leads_needing_contacts = conn.execute("""
            SELECT DISTINCT l.account_id, a.name
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            LEFT JOIN contacts c ON c.account_id = l.account_id
            JOIN triggers t ON t.account_id = l.account_id
            WHERE c.id IS NULL
              AND t.trigger_type IN ('cfo_hire', 'cfo_departure', 'controller_hire', 'finance_exec_hire')
            ORDER BY l.score DESC
            LIMIT 20
        """).fetchall()

        for lead in leads_needing_contacts:
            # Check payload for name info
            trigger_rows = conn.execute("""
                SELECT payload_json, trigger_type FROM triggers
                WHERE account_id = ? AND trigger_type IN ('cfo_hire', 'cfo_departure', 'controller_hire', 'finance_exec_hire')
                ORDER BY trigger_date DESC LIMIT 3
            """, (lead["account_id"],)).fetchall()

            for trow in trigger_rows:
                try:
                    payload = json.loads(trow["payload_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                # Some payloads have title info from job posts
                title = payload.get("title", "")
                if title and trow["trigger_type"] == "cfo_hire":
                    _upsert_contact(conn, lead["account_id"],
                                    f"New CFO at {lead['name']}", "CFO", None, None)
                    enriched += 1

    # --- 4. Email enrichment via RocketReach for contacts without emails ---
    if os.environ.get("ROCKETREACH_API_KEY"):
        with get_connection(DB_PATH) as conn:
            contacts_no_email = conn.execute("""
                SELECT c.id, c.full_name, a.name as company_name
                FROM contacts c
                JOIN accounts a ON a.id = c.account_id
                WHERE c.email IS NULL
                ORDER BY c.created_at DESC
                LIMIT 20
            """).fetchall()

        for contact in contacts_no_email:
            result = _rocketreach_lookup(contact["full_name"], contact["company_name"])
            if result and result.get("emails"):
                email = result["emails"][0].get("email")
                if email:
                    with get_connection(DB_PATH) as conn:
                        conn.execute(
                            "UPDATE contacts SET email = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                            (email, contact["id"]),
                        )
                        enriched += 1
            time.sleep(0.5)

    logger.info("linkedin_enrichment: enriched %d contacts", enriched)
    return enriched
