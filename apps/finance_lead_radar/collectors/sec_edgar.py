"""
collectors/sec_edgar.py -- SEC EDGAR filing collector.

Detects:
  - S-1 filings     -> IPO_FILING trigger
  - 10-K/A filings  -> RESTATEMENT trigger
  - 8-K Item 4.01   -> AUDIT_CHANGE trigger

Uses the EDGAR Full-Text Search API (EFTS) -- free, no API key required.
SEC requires a User-Agent header with company name + email.
"""

import json
import logging
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, quote_plus

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# SEC EDGAR config
# ---------------------------------------------------------------------------

USER_AGENT = "FinanceLeadRadar/1.0 (hello@jakecfo.com)"
EFTS_BASE = "https://efts.sec.gov/LATEST/search-index"
SUBMISSIONS_BASE = "https://data.sec.gov/submissions"

# How far back to look on each run
LOOKBACK_DAYS = 30

# Rate limit: SEC asks for max 10 requests/second
REQUEST_DELAY = 0.12


def _sec_get(url: str) -> dict | None:
    """Make a GET request to SEC with required User-Agent header."""
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning("SEC request failed: %s -- %s", url[:120], e)
        return None


def _search_filings(form_type: str, query: str | None = None, days_back: int = LOOKBACK_DAYS) -> list[dict]:
    """
    Search EDGAR EFTS for recent filings.

    Returns list of dicts with keys: company_name, cik, filed_date, form_type, file_url
    """
    start_date = (date.today() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    end_date = date.today().strftime("%Y-%m-%d")

    params = {
        "q": query or "",
        "dateRange": "custom",
        "startdt": start_date,
        "enddt": end_date,
        "forms": form_type,
    }

    url = f"https://efts.sec.gov/LATEST/search-index?{urlencode(params, quote_via=quote_plus)}"
    data = _sec_get(url)
    if not data or "hits" not in data:
        return []

    results = []
    for hit in data["hits"].get("hits", [])[:50]:
        source = hit.get("_source", {})
        display_names = source.get("display_names", [])
        company = display_names[0] if display_names else ""
        if not company:
            continue

        ciks = source.get("ciks", [])
        cik = ciks[0] if ciks else ""
        sics = source.get("sics", [])
        sic = sics[0] if sics else ""
        locations = source.get("biz_locations", [])
        location = locations[0] if locations else ""

        results.append({
            "company_name": company.strip(),
            "cik": cik,
            "sic": sic,
            "location": location,
            "filed_date": source.get("file_date", date.today().isoformat()),
            "form_type": source.get("form_type", form_type),
            "file_url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={form_type}",
        })

    time.sleep(REQUEST_DELAY)
    return results


def _collect_ipo_filings() -> list[dict]:
    """Find S-1 and S-1/A filings (IPO registrations)."""
    results = []
    for form in ["S-1", "S-1/A"]:
        results.extend(_search_filings(form))
        time.sleep(REQUEST_DELAY)
    return results


def _collect_restatements() -> list[dict]:
    """Find 10-K/A filings (amended annual reports = likely restatement)."""
    return _search_filings("10-K/A")


def _collect_auditor_changes() -> list[dict]:
    """Find 8-K filings mentioning auditor changes (Item 4.01)."""
    return _search_filings("8-K", query="auditor change OR Item 4.01 OR change in registrant certifying accountant")


# SIC code -> industry mapping (top-level groups)
SIC_INDUSTRY_MAP: dict[str, str] = {
    "01": "Agriculture", "02": "Agriculture", "07": "Agriculture", "08": "Agriculture", "09": "Agriculture",
    "10": "Mining", "12": "Mining", "13": "Oil & Gas", "14": "Mining",
    "15": "Construction", "16": "Construction", "17": "Construction",
    "20": "Manufacturing", "21": "Manufacturing", "22": "Manufacturing", "23": "Manufacturing",
    "24": "Manufacturing", "25": "Manufacturing", "26": "Manufacturing", "27": "Manufacturing",
    "28": "Manufacturing", "29": "Manufacturing", "30": "Manufacturing", "31": "Manufacturing",
    "32": "Manufacturing", "33": "Manufacturing", "34": "Manufacturing", "35": "Manufacturing",
    "36": "Manufacturing", "37": "Manufacturing", "38": "Manufacturing", "39": "Manufacturing",
    "40": "Transportation", "41": "Transportation", "42": "Transportation", "43": "Transportation",
    "44": "Transportation", "45": "Transportation", "46": "Transportation", "47": "Transportation",
    "48": "Telecommunications", "49": "Utilities",
    "50": "Wholesale Trade", "51": "Wholesale Trade",
    "52": "Retail", "53": "Retail", "54": "Retail", "55": "Retail",
    "56": "Retail", "57": "Retail", "58": "Retail", "59": "Retail",
    "60": "Financial Services", "61": "Financial Services", "62": "Financial Services",
    "63": "Insurance", "64": "Insurance", "65": "Real Estate", "67": "Financial Services",
    "70": "Services", "72": "Services", "73": "Technology", "75": "Services",
    "76": "Services", "78": "Entertainment", "79": "Entertainment",
    "80": "Healthcare", "81": "Legal Services", "82": "Education",
    "83": "Social Services", "84": "Services", "86": "Services", "87": "Professional Services",
    "89": "Services",
    "91": "Government", "92": "Government", "93": "Government", "94": "Government",
    "95": "Government", "96": "Government", "97": "Government",
}

# SPAC / shell / non-target SIC codes to filter
SPAC_SIC_CODES = {
    "6770",  # Blank checks
    "6726",  # Investment offices
    "6199",  # Finance services (often SPACs)
}

# Words that indicate SPACs/shells/non-targets
SPAC_NAME_PATTERNS = [
    "acquisition corp", "acquisition co", "acquisition group",
    "acquisition vehicle", "acquisition i", "acquisition ii",
    "blank check", "spac ", "capital four", "capital five",
    "special purpose", "merger sub", "merger corp", "shell company",
    " etf", " trust", "bitcoin trust", "ethereum trust",
    "crypto ", "token ", "polkadot", "21shares",
]


def _sic_to_industry(sic_code: str) -> str | None:
    """Map a 4-digit SIC code to a broad industry name."""
    if not sic_code or len(sic_code) < 2:
        return None
    return SIC_INDUSTRY_MAP.get(sic_code[:2])


def _is_spac_or_shell(company_name: str, sic_code: str | None = None) -> bool:
    """Detect if a company is likely a SPAC, shell, or non-target entity."""
    name_lower = company_name.lower()
    for pattern in SPAC_NAME_PATTERNS:
        if pattern in name_lower:
            return True
    if sic_code and sic_code in SPAC_SIC_CODES:
        return True
    return False


def _lookup_sic(cik: str) -> tuple[str | None, str | None]:
    """Look up SIC code and industry from SEC EDGAR submissions API. Returns (sic_code, industry)."""
    if not cik:
        return None, None
    # Normalize CIK (remove leading zeros for the URL)
    cik_num = cik.lstrip("0") or "0"
    url = f"{SUBMISSIONS_BASE}/CIK{cik.zfill(10)}.json"
    data = _sec_get(url)
    if not data:
        return None, None
    sic = str(data.get("sic", ""))
    industry = _sic_to_industry(sic)
    return sic, industry


def _upsert_account(conn, company_name: str, industry: str | None = None) -> int:
    """Upsert an account by normalized name, return account_id."""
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
    """Insert a trigger, skip duplicates by checking existing."""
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
        (account_id, trigger_type, trigger_date, json.dumps(payload), "sec_edgar"),
    )
    return True


def _process_filings(filings: list[dict], trigger_type: str) -> int:
    """Process a batch of filings: filter SPACs, enrich with SIC, create triggers."""
    created = 0
    skipped = 0

    with get_connection(DB_PATH) as conn:
        for filing in filings:
            cik = filing.get("cik", "")
            sic_code = filing.get("sic", "")
            company_name = filing["company_name"]
            industry = _sic_to_industry(sic_code)
            location = filing.get("location", "")

            # Filter SPACs and shells
            if _is_spac_or_shell(company_name, sic_code):
                skipped += 1
                continue

            account_id = _upsert_account(conn, company_name, industry)
            if not account_id:
                continue

            # Set location if available
            if location:
                parts = [p.strip() for p in location.split(",")]
                city = parts[0] if parts else None
                state = parts[1] if len(parts) > 1 else None
                conn.execute("""
                    UPDATE accounts SET
                        hq_city = COALESCE(?, hq_city),
                        hq_state = COALESCE(?, hq_state)
                    WHERE id = ? AND hq_city IS NULL
                """, (city, state, account_id))

            if _insert_trigger(conn, account_id, trigger_type, filing["filed_date"], {
                "form_type": filing["form_type"],
                "cik": cik,
                "sic": sic_code,
                "industry": industry or "",
                "url": filing["file_url"],
            }):
                created += 1

    if skipped:
        logger.info("sec_edgar: filtered %d SPACs/shells", skipped)
    return created


def run() -> int:
    """Collect SEC EDGAR filings and create triggers. Returns count of triggers created."""
    total = 0

    filing_groups = [
        ("S-1 (IPO)", _collect_ipo_filings, "ipo_filing"),
        ("10-K/A (restatement)", _collect_restatements, "restatement"),
        ("8-K auditor change", _collect_auditor_changes, "audit_change"),
    ]

    for label, collector_fn, trigger_type in filing_groups:
        logger.info("sec_edgar: searching for %s filings...", label)
        filings = collector_fn()
        logger.info("sec_edgar: found %d %s filing(s)", len(filings), label)
        total += _process_filings(filings, trigger_type)

    logger.info("sec_edgar: created %d total triggers", total)
    return total
