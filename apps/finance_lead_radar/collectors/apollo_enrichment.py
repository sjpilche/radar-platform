"""
collectors/apollo_enrichment.py -- Apollo.io contact & company enrichment.

Apollo.io provides:
  - Company search by name/domain -> firmographics (industry, size, revenue)
  - People search by company + title -> contacts with verified emails
  - Person enrichment -> direct email lookup

Free tier: 10,000 email credits/month (plenty for lead-radar scale).
Set APOLLO_API_KEY in environment to enable.

This collector enriches TOP scored leads that are missing contacts,
finding CFOs, Controllers, VPs of Finance, and other finance leaders.
"""

import json
import logging
import os
import time
from pathlib import Path

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)

APOLLO_BASE = "https://api.apollo.io/v1"

# Finance leadership titles to search for
FINANCE_TITLES = [
    "CFO",
    "Chief Financial Officer",
    "Controller",
    "VP Finance",
    "Vice President Finance",
    "Director of Finance",
    "Head of Finance",
    "VP Accounting",
    "Treasurer",
]

# Size band mapping from Apollo employee ranges
SIZE_BAND_MAP = {
    "1-10": "smb",
    "11-20": "smb",
    "21-50": "smb",
    "51-100": "mid_market",
    "101-200": "mid_market",
    "201-500": "mid_market",
    "501-1000": "enterprise",
    "1001-2000": "enterprise",
    "2001-5000": "enterprise",
    "5001-10000": "enterprise",
    "10001+": "enterprise",
}


def _apollo_post(endpoint: str, payload: dict) -> dict | None:
    """POST to Apollo API. Returns parsed JSON or None."""
    api_key = os.environ.get("APOLLO_API_KEY")
    if not api_key:
        return None

    from urllib.request import Request, urlopen
    url = f"{APOLLO_BASE}/{endpoint}"
    data = json.dumps(payload).encode()

    req = Request(url, data=data, headers={
        "Content-Type": "application/json",
        "Cache-Control": "no-cache",
        "X-Api-Key": api_key,
    })

    try:
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read())
    except Exception as e:
        logger.warning("Apollo API error (%s): %s", endpoint, e)
        return None


def _search_company(company_name: str) -> dict | None:
    """Search Apollo for a company by name. Returns company data or None."""
    result = _apollo_post("organizations/enrich", {
        "domain": None,
        "name": company_name,
    })
    if result and result.get("organization"):
        return result["organization"]

    # Fallback: search endpoint
    result = _apollo_post("mixed_companies/search", {
        "q_organization_name": company_name,
        "page": 1,
        "per_page": 1,
    })
    if result and result.get("organizations"):
        return result["organizations"][0]

    return None


def _search_people(company_name: str, domain: str | None = None) -> list[dict]:
    """Search Apollo for finance leaders at a company."""
    payload = {
        "q_organization_name": company_name,
        "person_titles": FINANCE_TITLES,
        "page": 1,
        "per_page": 5,
    }
    if domain:
        payload["q_organization_domains"] = domain

    result = _apollo_post("mixed_people/search", payload)
    if not result:
        return []

    return result.get("people", [])


def _enrich_person(email: str) -> dict | None:
    """Enrich a person by email via Apollo."""
    result = _apollo_post("people/match", {"email": email})
    if result and result.get("person"):
        return result["person"]
    return None


def _update_account_firmographics(conn, account_id: int, company_data: dict) -> None:
    """Update account with Apollo company data (industry, size, domain, location)."""
    industry = company_data.get("industry") or None
    domain = company_data.get("primary_domain") or company_data.get("website_url") or None
    if domain and domain.startswith("http"):
        from urllib.parse import urlparse
        domain = urlparse(domain).netloc

    employee_range = company_data.get("estimated_num_employees") or ""
    size_band = None
    if isinstance(employee_range, int):
        if employee_range < 50:
            size_band = "smb"
        elif employee_range < 500:
            size_band = "mid_market"
        else:
            size_band = "enterprise"

    city = None
    state = None
    if company_data.get("city"):
        city = company_data["city"]
    if company_data.get("state"):
        state = company_data["state"]

    conn.execute("""
        UPDATE accounts SET
            industry = COALESCE(?, industry),
            domain = COALESCE(?, domain),
            size_band = COALESCE(?, size_band),
            hq_city = COALESCE(?, hq_city),
            hq_state = COALESCE(?, hq_state),
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (industry, domain, size_band, city, state, account_id))


def _upsert_contact(conn, account_id: int, person: dict) -> bool:
    """Upsert a contact from Apollo person data. Returns True if new."""
    first = person.get("first_name", "")
    last = person.get("last_name", "")
    full_name = f"{first} {last}".strip()
    if not full_name or len(full_name) < 3:
        return False

    title = person.get("title") or person.get("headline") or None
    email = person.get("email") or None
    linkedin = person.get("linkedin_url") or None

    existing = conn.execute(
        "SELECT id, email FROM contacts WHERE account_id = ? AND full_name = ? LIMIT 1",
        (account_id, full_name),
    ).fetchone()

    if existing:
        # Update with better data if we have it
        conn.execute("""
            UPDATE contacts SET
                title = COALESCE(?, title),
                email = COALESCE(?, email),
                linkedin_url = COALESCE(?, linkedin_url),
                confidence = CASE WHEN ? IS NOT NULL THEN 'high' ELSE confidence END,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (title, email, linkedin, email, existing["id"]))
        return False

    conn.execute("""
        INSERT INTO contacts (account_id, full_name, title, email, linkedin_url, source, confidence)
        VALUES (?, ?, ?, ?, ?, 'apollo', ?)
    """, (account_id, full_name, title, email, linkedin, "high" if email else "medium"))
    return True


def run() -> int:
    """Enrich top leads with Apollo.io company + contact data. Returns count of contacts found."""
    api_key = os.environ.get("APOLLO_API_KEY")
    if not api_key:
        logger.info("apollo: APOLLO_API_KEY not set, skipping.")
        return 0

    enriched = 0

    # Get top leads missing contacts, ordered by score
    with get_connection(DB_PATH) as conn:
        leads = conn.execute("""
            SELECT l.account_id, a.name, a.domain, l.score
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            LEFT JOIN contacts c ON c.account_id = l.account_id
            WHERE c.id IS NULL AND l.score >= 20
            ORDER BY l.score DESC
            LIMIT 25
        """).fetchall()

    if not leads:
        logger.info("apollo: all leads already have contacts.")
        return 0

    logger.info("apollo: enriching %d leads without contacts.", len(leads))

    for lead in leads:
        company_name = lead["name"]
        logger.info("apollo: enriching %s (score: %.1f)", company_name, lead["score"])

        # Step 1: Get company firmographics
        company_data = _search_company(company_name)
        time.sleep(0.3)

        if company_data:
            with get_connection(DB_PATH) as conn:
                _update_account_firmographics(conn, lead["account_id"], company_data)

        # Step 2: Find finance contacts
        domain = None
        if company_data:
            domain = company_data.get("primary_domain") or company_data.get("website_url")

        people = _search_people(company_name, domain)
        time.sleep(0.3)

        if people:
            with get_connection(DB_PATH) as conn:
                for person in people:
                    if _upsert_contact(conn, lead["account_id"], person):
                        enriched += 1
        else:
            logger.debug("apollo: no finance contacts found for %s", company_name)

    logger.info("apollo: enriched %d contacts across %d leads.", enriched, len(leads))
    return enriched
