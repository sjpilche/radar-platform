"""
collectors/filing_monitor.py -- Financial filing & compliance monitor.

Detects companies with compliance issues that signal finance dysfunction:
  1. Late SEC filings (NT 10-K, NT 10-Q notifications)
  2. Material weakness disclosures
  3. State tax liens & UCC filings (via news)
  4. License/permit issues for construction companies

Data sources:
  - SEC EDGAR EFTS API (free, no key required)
  - Google News RSS for tax liens, material weakness, compliance issues

Trigger types produced:
  - late_filing: company filed late notification with SEC
  - material_weakness: company disclosed material weakness in controls
  - compliance_issue: tax liens, regulatory actions, license problems
"""

import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import quote_plus, urlencode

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
SEC_BASE = "https://efts.sec.gov/LATEST"
REQUEST_DELAY = 0.5


def _http_get(url: str, headers: dict | None = None) -> bytes | None:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = Request(url, headers=hdrs)
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as e:
        logger.warning("HTTP request failed: %s -- %s", url[:100], e)
        return None


def _sec_search(form_type: str, days_back: int = 30) -> list[dict]:
    """Search SEC EDGAR EFTS for filings of a given type.

    Uses the same URL format as sec_edgar.py to ensure consistency.
    """
    from_date = (date.today() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    to_date = date.today().strftime("%Y-%m-%d")

    params = {
        "q": "",
        "dateRange": "custom",
        "startdt": from_date,
        "enddt": to_date,
        "forms": form_type,
    }
    url = f"{SEC_BASE}/search-index?{urlencode(params, quote_via=quote_plus)}"

    data = _http_get(url, {"Accept": "application/json"})
    if not data:
        return []

    results = []
    try:
        from collectors.sec_edgar import _is_spac_or_shell, _sic_to_industry

        payload = json.loads(data)
        for hit in payload.get("hits", {}).get("hits", [])[:50]:
            source = hit.get("_source", {})
            display_names = source.get("display_names", [])
            company = display_names[0] if display_names else ""
            if not company:
                continue

            ciks = source.get("ciks", [])
            cik = ciks[0] if ciks else ""
            sics = source.get("sics", [])
            sic = sics[0] if sics else ""

            # Filter SPACs/shells
            if _is_spac_or_shell(company, sic):
                continue

            industry = _sic_to_industry(sic)

            results.append({
                "company_name": company.strip(),
                "form_type": source.get("form_type", form_type),
                "filed_date": source.get("file_date", date.today().isoformat()),
                "industry": industry,
                "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={quote_plus(form_type)}",
            })
    except (json.JSONDecodeError, KeyError) as e:
        logger.warning("SEC search parse error for %s: %s", form_type, e)

    return results


def _collect_late_filings() -> list[dict]:
    """Find companies that filed late notifications (NT 10-K, NT 10-Q)."""
    results = []
    for form in ["NT 10-K", "NT 10-Q"]:
        filings = _sec_search(form, days_back=30)
        for f in filings:
            f["trigger_type"] = "late_filing"
            f["detail"] = f"Filed {f['form_type']} (notification of late filing)"
            results.append(f)
        time.sleep(REQUEST_DELAY)
    return results


def _collect_material_weakness() -> list[dict]:
    """Search news for material weakness disclosures."""
    queries = [
        '"material weakness" AND "internal controls"',
        '"significant deficiency" AND "financial reporting"',
    ]

    results = []
    for query in queries:
        encoded_q = quote_plus(query)
        url = f"https://news.google.com/rss/search?q={encoded_q}+when:30d&hl=en-US&gl=US&ceid=US:en"

        data = _http_get(url)
        if not data:
            continue

        try:
            root = ET.fromstring(data)
            for item in root.findall(".//item")[:15]:
                title_el = item.find("title")
                link_el = item.find("link")
                pubdate_el = item.find("pubDate")

                title = title_el.text if title_el is not None and title_el.text else ""
                link = link_el.text if link_el is not None and link_el.text else ""
                pub_date = pubdate_el.text if pubdate_el is not None and pubdate_el.text else ""

                company = _extract_company(title)
                if not company:
                    continue

                filed_date = date.today().isoformat()
                if pub_date:
                    try:
                        dt = datetime.strptime(pub_date[:25], "%a, %d %b %Y %H:%M:%S")
                        filed_date = dt.date().isoformat()
                    except ValueError:
                        pass

                results.append({
                    "company_name": company,
                    "trigger_type": "material_weakness",
                    "detail": title[:500],
                    "url": link,
                    "filed_date": filed_date,
                })
        except ET.ParseError:
            pass
        time.sleep(REQUEST_DELAY)

    return results


def _collect_compliance_issues() -> list[dict]:
    """Search news for tax liens, regulatory issues."""
    queries = [
        '"tax lien" AND "company"',
        '"license revoked" OR "license suspended" AND "contractor"',
        '"regulatory action" AND "financial"',
    ]

    results = []
    for query in queries:
        encoded_q = quote_plus(query)
        url = f"https://news.google.com/rss/search?q={encoded_q}+when:30d&hl=en-US&gl=US&ceid=US:en"

        data = _http_get(url)
        if not data:
            continue

        try:
            root = ET.fromstring(data)
            for item in root.findall(".//item")[:10]:
                title_el = item.find("title")
                link_el = item.find("link")
                pubdate_el = item.find("pubDate")

                title = title_el.text if title_el is not None and title_el.text else ""
                link = link_el.text if link_el is not None and link_el.text else ""
                pub_date = pubdate_el.text if pubdate_el is not None and pubdate_el.text else ""

                company = _extract_company(title)
                if not company:
                    continue

                filed_date = date.today().isoformat()
                if pub_date:
                    try:
                        dt = datetime.strptime(pub_date[:25], "%a, %d %b %Y %H:%M:%S")
                        filed_date = dt.date().isoformat()
                    except ValueError:
                        pass

                results.append({
                    "company_name": company,
                    "trigger_type": "compliance_issue",
                    "detail": title[:500],
                    "url": link,
                    "filed_date": filed_date,
                })
        except ET.ParseError:
            pass
        time.sleep(REQUEST_DELAY)

    return results


def _extract_company(title: str) -> str | None:
    """Pull company name from headline."""
    patterns = [
        r"^(.+?)\s+(?:reports?|discloses?|announces?|faces?|receives?|files?|hit with|cited for)\b",
        r"^(.+?)\s+(?:has|had)\s+(?:material|significant|internal)\b",
        r"(?:against|at|from)\s+(.+?)(?:\s+for|\s+over|\s*$)",
    ]
    for pattern in patterns:
        m = re.search(pattern, title, re.IGNORECASE)
        if m:
            name = m.group(1).strip().strip('"\'')
            if len(name) > 3 and not name.lower().startswith(("how ", "why ", "the ", "what ")):
                return name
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
        (account_id, trigger_type, trigger_date, json.dumps(payload), "filing_monitor"),
    )
    return True


def run() -> int:
    """Monitor financial filings and compliance issues. Returns trigger count."""
    total = 0
    all_items: list[dict] = []

    # 1. Late SEC filings
    all_items.extend(_collect_late_filings())

    # 2. Material weakness disclosures
    all_items.extend(_collect_material_weakness())

    # 3. Compliance issues (tax liens, license problems)
    all_items.extend(_collect_compliance_issues())

    logger.info("filing_monitor: found %d items across all sources.", len(all_items))

    seen: set[str] = set()
    with get_connection(DB_PATH) as conn:
        for item in all_items:
            norm = normalize_name(item["company_name"])
            key = f"{norm}:{item['trigger_type']}"
            if not norm or key in seen:
                continue
            seen.add(key)

            account_id = _upsert_account(conn, item["company_name"], item.get("industry"))
            if not account_id:
                continue

            if _insert_trigger(conn, account_id, item["trigger_type"], item.get("filed_date", date.today().isoformat()), {
                "detail": item.get("detail", ""),
                "url": item.get("url", ""),
                "form_type": item.get("form_type", ""),
            }):
                total += 1

    logger.info("filing_monitor: created %d triggers", total)
    return total
