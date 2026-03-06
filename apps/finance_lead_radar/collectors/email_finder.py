"""
collectors/email_finder.py -- Email discovery for contacts missing emails.

Strategies (in order of preference):
  1. Hunter.io domain search (free: 25 searches/month, set HUNTER_API_KEY)
  2. Hunter.io email finder by name + domain
  3. Email pattern generation from domain + name (common corporate patterns)
  4. Domain discovery from company name via Google/DuckDuckGo

The goal: for every scored lead with a contact but no email, find or generate
a likely email address so outreach can proceed.
"""

import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urlencode, quote_plus

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)


# Common corporate email patterns (ordered by frequency)
EMAIL_PATTERNS = [
    "{first}.{last}",          # john.smith@company.com  (most common)
    "{first}{last}",           # johnsmith@company.com
    "{f}{last}",               # jsmith@company.com
    "{first}_{last}",          # john_smith@company.com
    "{first}",                 # john@company.com (small companies)
    "{last}.{first}",          # smith.john@company.com
    "{f}.{last}",              # j.smith@company.com
    "{last}",                  # smith@company.com
]


def _http_get(url: str, headers: dict | None = None) -> bytes | None:
    """Simple GET request."""
    from urllib.request import Request, urlopen
    from urllib.error import URLError
    hdrs = {"User-Agent": "FinanceLeadRadar/1.0"}
    if headers:
        hdrs.update(headers)
    req = Request(url, headers=hdrs)
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read()
    except (URLError, OSError) as e:
        logger.debug("HTTP failed: %s", e)
        return None


def _hunter_domain_search(domain: str) -> list[dict]:
    """Search Hunter.io for emails at a domain. Returns list of {email, first_name, last_name, position}."""
    api_key = os.environ.get("HUNTER_API_KEY")
    if not api_key:
        return []

    params = urlencode({
        "domain": domain,
        "api_key": api_key,
        "limit": 10,
        "department": "finance",
    })
    url = f"https://api.hunter.io/v2/domain-search?{params}"

    data = _http_get(url)
    if not data:
        return []

    try:
        result = json.loads(data)
        return result.get("data", {}).get("emails", [])
    except (json.JSONDecodeError, KeyError):
        return []


def _hunter_email_finder(domain: str, first_name: str, last_name: str) -> str | None:
    """Find a specific person's email via Hunter.io."""
    api_key = os.environ.get("HUNTER_API_KEY")
    if not api_key:
        return None

    params = urlencode({
        "domain": domain,
        "first_name": first_name,
        "last_name": last_name,
        "api_key": api_key,
    })
    url = f"https://api.hunter.io/v2/email-finder?{params}"

    data = _http_get(url)
    if not data:
        return None

    try:
        result = json.loads(data)
        email_data = result.get("data", {})
        if email_data.get("email") and email_data.get("score", 0) >= 50:
            return email_data["email"]
    except (json.JSONDecodeError, KeyError):
        pass
    return None


def _hunter_get_pattern(domain: str) -> str | None:
    """Get the email pattern for a domain from Hunter.io."""
    api_key = os.environ.get("HUNTER_API_KEY")
    if not api_key:
        return None

    params = urlencode({"domain": domain, "api_key": api_key})
    url = f"https://api.hunter.io/v2/domain-search?{params}"

    data = _http_get(url)
    if not data:
        return None

    try:
        result = json.loads(data)
        pattern = result.get("data", {}).get("pattern")
        return pattern  # e.g. "{first}.{last}" or "{f}{last}"
    except (json.JSONDecodeError, KeyError):
        return None


def _guess_domain(company_name: str) -> str | None:
    """Guess a company's domain from its name."""
    # Common transformations
    name = company_name.lower().strip()
    # Remove common suffixes already handled by normalize_name
    for suffix in ["inc", "llc", "ltd", "corp", "co", "group", "holdings", "partners"]:
        name = re.sub(rf"\b{suffix}\b", "", name).strip()

    # Clean and join
    name = re.sub(r"[^a-z0-9\s]", "", name)
    parts = name.split()

    if not parts:
        return None

    # Try common patterns
    candidates = []
    if len(parts) == 1:
        candidates.append(f"{parts[0]}.com")
    elif len(parts) == 2:
        candidates.append(f"{parts[0]}{parts[1]}.com")
        candidates.append(f"{''.join(parts)}.com")
    else:
        candidates.append(f"{''.join(parts[:2])}.com")
        candidates.append(f"{''.join(parts)}.com")

    return candidates[0] if candidates else None


def _generate_email_patterns(first_name: str, last_name: str, domain: str) -> list[str]:
    """Generate candidate emails from name + domain using common patterns."""
    first = first_name.lower().strip()
    last = last_name.lower().strip()

    if not first or not last or not domain:
        return []

    # Clean names (remove non-alpha)
    first = re.sub(r"[^a-z]", "", first)
    last = re.sub(r"[^a-z]", "", last)
    f = first[0] if first else ""

    results = []
    for pattern in EMAIL_PATTERNS:
        try:
            email = pattern.format(first=first, last=last, f=f)
            results.append(f"{email}@{domain}")
        except (KeyError, IndexError):
            continue

    return results


def _split_name(full_name: str) -> tuple[str, str]:
    """Split a full name into first and last name."""
    parts = full_name.strip().split()
    if len(parts) >= 2:
        return parts[0], parts[-1]
    elif len(parts) == 1:
        return parts[0], ""
    return "", ""


def run() -> int:
    """Find emails for contacts that don't have them. Returns count of emails found."""
    found = 0

    # Get contacts without emails, prioritizing high-scoring leads
    with get_connection(DB_PATH) as conn:
        contacts = conn.execute("""
            SELECT c.id, c.full_name, c.title, a.name as company_name, a.domain,
                   l.score
            FROM contacts c
            JOIN accounts a ON a.id = c.account_id
            LEFT JOIN leads l ON l.account_id = c.account_id
            WHERE c.email IS NULL
            ORDER BY COALESCE(l.score, 0) DESC
            LIMIT 50
        """).fetchall()

    if not contacts:
        logger.info("email_finder: all contacts have emails.")
        return 0

    logger.info("email_finder: searching emails for %d contacts.", len(contacts))

    for contact in contacts:
        first_name, last_name = _split_name(contact["full_name"])
        if not first_name:
            continue

        domain = contact["domain"]
        email = None

        # Strategy 1: Hunter.io email finder (if we have domain + API key)
        if domain and os.environ.get("HUNTER_API_KEY"):
            email = _hunter_email_finder(domain, first_name, last_name)
            time.sleep(0.5)

        # Strategy 2: Guess domain, then try Hunter
        if not email and not domain:
            domain = _guess_domain(contact["company_name"])
            if domain:
                # Save the domain guess to the account
                with get_connection(DB_PATH) as conn:
                    conn.execute(
                        "UPDATE accounts SET domain = COALESCE(domain, ?) WHERE name = ?",
                        (domain, contact["company_name"]),
                    )

                if os.environ.get("HUNTER_API_KEY"):
                    email = _hunter_email_finder(domain, first_name, last_name)
                    time.sleep(0.5)

        # Strategy 3: Generate pattern-based email (best guess)
        if not email and domain and last_name:
            patterns = _generate_email_patterns(first_name, last_name, domain)
            if patterns:
                email = patterns[0]  # Most common pattern: first.last@domain.com
                confidence = "low"
            else:
                continue
        elif email:
            confidence = "high"
        else:
            continue

        # Save the email
        with get_connection(DB_PATH) as conn:
            conn.execute("""
                UPDATE contacts SET
                    email = ?,
                    confidence = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (email, confidence, contact["id"]))
            found += 1
            logger.debug("email_finder: found %s for %s @ %s (%s)",
                        email, contact["full_name"], contact["company_name"], confidence)

    logger.info("email_finder: found %d emails.", found)
    return found
