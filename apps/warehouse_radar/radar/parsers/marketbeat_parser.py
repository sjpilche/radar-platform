"""
radar/parsers/marketbeat_parser.py

Extract market metrics from MarketBeat PDFs (Cushman & Wakefield, CBRE, JLL, Colliers).

Uses pdfplumber to detect tables, identify column headers via keyword heuristics,
and normalize submarket names to the canonical list in config.py.

Usage:
    from radar.parsers.marketbeat_parser import parse_marketbeat_pdf
    result = parse_marketbeat_pdf(pdf_bytes)
    # result = {
    #     "quarter": "2025-Q4",
    #     "publisher": "Cushman & Wakefield",
    #     "overall": { "vacancy_rate_pct": 4.7, ... },
    #     "submarkets": [ {"submarket": "O'Hare", ...}, ... ],
    #     "raw_tables": [...],
    #     "warnings": [...],
    # }
"""

import re
import logging
from io import BytesIO
from typing import Optional

import pdfplumber

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Number parsing helpers
# ---------------------------------------------------------------------------

def _parse_float(val: str | None) -> Optional[float]:
    """Parse a cell value to float. Handles %, commas, parens for negatives, 'N/A'."""
    if val is None:
        return None
    val = val.strip()
    if not val or val.lower() in ("n/a", "-", "\u2014", ""):
        return None
    # Handle negative in parens: (1.2) -> -1.2
    negative = False
    if val.startswith("(") and val.endswith(")"):
        negative = True
        val = val[1:-1]
    # Strip %, $, commas
    val = val.replace("%", "").replace("$", "").replace(",", "").strip()
    try:
        result = float(val)
        return -result if negative else result
    except ValueError:
        return None


def _detect_quarter(text: str) -> Optional[str]:
    """Try to extract quarter string like '2025-Q4' from PDF text."""
    patterns = [
        r"Q([1-4])\s*['\"]?(\d{4})",       # Q4 2025
        r"(\d{4})\s*Q([1-4])",               # 2025 Q4
        r"([1-4])Q\s*['\"]?(\d{4})",         # 4Q 2025
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            groups = m.groups()
            if len(groups[0]) == 4:  # year first
                return f"{groups[0]}-Q{groups[1]}"
            else:
                return f"{groups[1]}-Q{groups[0]}"

    quarter_words = {"first": "1", "second": "2", "third": "3", "fourth": "4"}
    m = re.search(
        r"(first|second|third|fourth)\s+quarter\s+(\d{4})",
        text, re.IGNORECASE,
    )
    if m:
        return f"{m.group(2)}-Q{quarter_words[m.group(1).lower()]}"

    return None


# ---------------------------------------------------------------------------
# Submarket name normalization
# ---------------------------------------------------------------------------

SUBMARKET_ALIASES = {
    "o'hare":          "O'Hare",
    "ohare":           "O'Hare",
    "o hare":          "O'Hare",
    "elk grove":       "O'Hare",
    "i-55":            "I-55 Corridor",
    "i-55 corridor":   "I-55 Corridor",
    "i 55 corridor":   "I-55 Corridor",
    "i-80":            "I-80 Corridor",
    "i-80 corridor":   "I-80 Corridor",
    "i 80 corridor":   "I-80 Corridor",
    "chicago south":   "Chicago South",
    "south chicago":   "Chicago South",
    "south suburban":  "Chicago South",
    "south suburbs":   "Chicago South",
    "western kane":    "Western Kane",
    "kane county":     "Western Kane",
    "dupage":          "DuPage",
    "central dupage":  "DuPage",
    "dupage county":   "DuPage",
    "lake county":     "Lake County",
    "north cook":      "Lake County",
    "i-290":           "I-290 Corridor",
    "i-290 corridor":  "I-290 Corridor",
    "i-88":            "I-88 Corridor",
    "i-88 corridor":   "I-88 Corridor",
    "north chicago":   "North Chicago",
    "fox valley":      "Fox River Valley",
    "fox river":       "Fox River Valley",
}


def _normalize_submarket(name: str) -> str:
    """Normalize a submarket name from PDF to canonical form."""
    key = name.strip().lower()
    return SUBMARKET_ALIASES.get(key, name.strip())


# ---------------------------------------------------------------------------
# Column detection heuristics
# ---------------------------------------------------------------------------

COLUMN_HINTS = {
    "direct vac":    "direct_vacancy_pct",
    "vacancy":       "vacancy_rate_pct",
    "absorption":    "net_absorption_msf",
    "asking rent":   "asking_rent_psf",
    "avg rent":      "asking_rent_psf",
    "rent":          "asking_rent_psf",
    "construction":  "under_construction_msf",
    "deliveries":    "deliveries_msf",
    "inventory":     "total_inventory_msf",
    "rent growth":   "rent_growth_yoy_pct",
    "yoy":           "rent_growth_yoy_pct",
}


def _identify_columns(headers: list[str]) -> dict[int, str]:
    """Map column indices to metric field names based on header text."""
    mapping = {}
    for i, header in enumerate(headers):
        if header is None:
            continue
        h = header.lower().strip()
        for hint, field in COLUMN_HINTS.items():
            if hint in h and field not in mapping.values():
                mapping[i] = field
                break
    return mapping


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------

def parse_marketbeat_pdf(
    pdf_bytes: bytes,
    publisher: str = "Cushman & Wakefield",
) -> dict:
    """
    Parse a MarketBeat PDF and return structured market data.

    Returns:
        {
            "quarter": "2025-Q4" or None,
            "publisher": str,
            "overall": {metric: value, ...} or {},
            "submarkets": [{"submarket": str, ...}, ...],
            "raw_tables": [debug info],
            "warnings": [str],
        }
    """
    result = {
        "quarter": None,
        "publisher": publisher,
        "overall": {},
        "submarkets": [],
        "raw_tables": [],
        "warnings": [],
    }

    pdf = pdfplumber.open(BytesIO(pdf_bytes))

    # Extract full text for quarter detection
    full_text = ""
    for page in pdf.pages:
        page_text = page.extract_text() or ""
        full_text += page_text + "\n"

    result["quarter"] = _detect_quarter(full_text)
    if not result["quarter"]:
        result["warnings"].append(
            "Could not auto-detect quarter from PDF text. Please set manually."
        )

    # Extract all tables from all pages
    all_tables = []
    for page_num, page in enumerate(pdf.pages):
        tables = page.extract_tables()
        for table in tables:
            if table and len(table) >= 2:
                all_tables.append({"page": page_num + 1, "rows": table})

    if not all_tables:
        result["warnings"].append("No tables found in PDF. Use manual entry.")
        pdf.close()
        return result

    # Process each table
    for tbl in all_tables:
        rows = tbl["rows"]
        if not rows:
            continue

        # Find header row (first row with recognizable column names)
        header_row = None
        header_idx = 0
        for i, row in enumerate(rows):
            row_text = " ".join(str(c or "") for c in row).lower()
            matches = sum(1 for hint in COLUMN_HINTS if hint in row_text)
            if matches >= 2:
                header_row = row
                header_idx = i
                break

        if header_row is None:
            continue

        col_map = _identify_columns([str(c or "") for c in header_row])
        if not col_map:
            continue

        result["raw_tables"].append({
            "page": tbl["page"],
            "headers": [str(c or "") for c in header_row],
            "col_map": {str(k): v for k, v in col_map.items()},
            "data_rows": len(rows) - header_idx - 1,
        })

        # Parse data rows
        for row in rows[header_idx + 1:]:
            if not row or not row[0]:
                continue

            first_cell = str(row[0]).strip()
            if not first_cell or first_cell.lower() in ("total", ""):
                continue

            # Check if this is the overall/total row
            is_overall = any(
                kw in first_cell.lower()
                for kw in ("overall", "total market", "chicago total",
                           "market total", "chicago metro", "metro total")
            )

            metrics = {}
            for col_idx, field_name in col_map.items():
                if col_idx < len(row):
                    val = _parse_float(str(row[col_idx] or ""))
                    if val is not None:
                        metrics[field_name] = val

            if is_overall:
                result["overall"] = metrics
            elif metrics:
                submarket_name = _normalize_submarket(first_cell)
                metrics["submarket"] = submarket_name
                result["submarkets"].append(metrics)

    pdf.close()

    if not result["overall"] and not result["submarkets"]:
        result["warnings"].append(
            "Tables found but could not identify market metrics. "
            "Column headers may differ from expected format."
        )

    logger.info(
        "PDF parsed: quarter=%s  overall=%d metrics  submarkets=%d",
        result["quarter"],
        len(result["overall"]),
        len(result["submarkets"]),
    )
    return result
