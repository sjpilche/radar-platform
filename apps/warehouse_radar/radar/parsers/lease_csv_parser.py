"""
radar/parsers/lease_csv_parser.py

Flexible CSV parser for lease expiration data.
Handles various column naming conventions from CoStar, assessor records,
and broker spreadsheets using heuristic column matching.

Usage:
    from radar.parsers.lease_csv_parser import parse_lease_csv
    result = parse_lease_csv(csv_bytes_or_string)
    # result = {
    #     "leases": [{"company_name": ..., "lease_end": ..., ...}, ...],
    #     "skipped": [{"row": 3, "reason": "missing lease_end"}, ...],
    #     "warnings": [...],
    #     "column_mapping": {"Tenant Name": "company_name", ...},
    # }
"""

import csv
import io
import json
import logging
import re
from datetime import date, datetime
from typing import Optional

from radar.parsers.marketbeat_parser import SUBMARKET_ALIASES

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Column name heuristics
# ---------------------------------------------------------------------------

COLUMN_HINTS: dict[str, list[str]] = {
    "company_name":     ["tenant", "company", "lessee", "client", "occupant", "tenant name", "company name"],
    "building_name":    ["building", "property", "building name", "property name", "facility"],
    "building_address": ["address", "location", "street", "building address", "property address"],
    "square_feet":      ["sf", "sqft", "square feet", "rsf", "square_feet", "rentable sf", "size", "area"],
    "submarket":        ["submarket", "market", "sub-market", "area", "region", "corridor"],
    "lease_start":      ["start", "lease start", "commencement", "start date", "lease_start", "commence"],
    "lease_end":        ["expiration", "end", "expiry", "end date", "lease end", "lease_end",
                         "expiration date", "expiry date", "end_date", "termination"],
    "landlord":         ["landlord", "owner", "lessor", "property owner", "ll"],
    "notes":            ["notes", "comments", "remarks"],
}


def _match_column(header: str) -> Optional[str]:
    """Match a CSV header to a canonical field name.

    Prefers exact matches over substring matches to avoid
    'building' grabbing 'Building Address'.
    """
    h = header.strip().lower()
    # Pass 1: exact match
    for field, hints in COLUMN_HINTS.items():
        for hint in hints:
            if hint == h:
                return field
    # Pass 2: substring match
    for field, hints in COLUMN_HINTS.items():
        for hint in hints:
            if hint in h:
                return field
    return None


# ---------------------------------------------------------------------------
# Date parsing — handles 8+ common formats
# ---------------------------------------------------------------------------

DATE_FORMATS = [
    "%Y-%m-%d",         # 2026-06-15
    "%m/%d/%Y",         # 06/15/2026
    "%m/%d/%y",         # 06/15/26
    "%m-%d-%Y",         # 06-15-2026
    "%d-%b-%Y",         # 15-Jun-2026
    "%d %b %Y",         # 15 Jun 2026
    "%b %d, %Y",        # Jun 15, 2026
    "%B %d, %Y",        # June 15, 2026
    "%Y/%m/%d",         # 2026/06/15
]


def _parse_date(val: str) -> Optional[date]:
    """Try multiple date formats to parse a string into a date."""
    val = val.strip()
    if not val:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(val, fmt).date()
        except ValueError:
            continue
    return None


def _parse_int(val: str) -> Optional[int]:
    """Parse a string to int, handling commas and whitespace."""
    val = val.strip().replace(",", "").replace(" ", "")
    if not val:
        return None
    try:
        return int(float(val))
    except ValueError:
        return None


def _normalize_submarket(name: str) -> str:
    """Reuse the same alias table from marketbeat_parser."""
    key = name.strip().lower()
    return SUBMARKET_ALIASES.get(key, name.strip())


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------

def parse_lease_csv(
    data: bytes | str,
    source: str = "csv_import",
) -> dict:
    """
    Parse a CSV of lease expirations with flexible column matching.

    Args:
        data: CSV content as bytes or string.
        source: Source tag for records ('csv_import', 'costar', etc.)

    Returns:
        {
            "leases": [dict, ...],
            "skipped": [{"row": int, "reason": str}, ...],
            "warnings": [str, ...],
            "column_mapping": {original_header: field_name, ...},
        }
    """
    result = {
        "leases": [],
        "skipped": [],
        "warnings": [],
        "column_mapping": {},
    }

    # Decode bytes to string
    if isinstance(data, bytes):
        for encoding in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                data = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

    reader = csv.DictReader(io.StringIO(data))
    if not reader.fieldnames:
        result["warnings"].append("CSV has no headers or is empty.")
        return result

    # Match columns
    col_map: dict[str, str] = {}  # original_header -> field_name
    for header in reader.fieldnames:
        field = _match_column(header)
        if field:
            col_map[header] = field

    result["column_mapping"] = col_map

    # Validate required columns
    mapped_fields = set(col_map.values())
    if "company_name" not in mapped_fields:
        result["warnings"].append(
            "No 'tenant' / 'company' column detected. "
            f"Headers found: {', '.join(reader.fieldnames)}"
        )
        return result
    if "lease_end" not in mapped_fields:
        result["warnings"].append(
            "No 'expiration' / 'end date' column detected. "
            f"Headers found: {', '.join(reader.fieldnames)}"
        )
        return result

    # Reverse map: field_name -> original_header
    field_to_header = {v: k for k, v in col_map.items()}

    _seen_addresses: set[tuple[str, str]] = set()

    for row_num, row in enumerate(reader, start=2):  # row 1 = headers
        def get(field: str) -> str:
            header = field_to_header.get(field)
            if header is None:
                return ""
            return (row.get(header) or "").strip()

        raw_row = json.dumps(dict(row), default=str)

        company_name = get("company_name")
        if not company_name:
            result["skipped"].append({"row": row_num, "reason": "missing company name", "raw_row": raw_row})
            continue

        lease_end_str = get("lease_end")
        lease_end = _parse_date(lease_end_str)
        if not lease_end:
            result["skipped"].append({
                "row": row_num,
                "reason": f"unparseable lease end date: {lease_end_str!r}",
                "raw_row": raw_row,
            })
            continue

        # Validate: lease_end should not be more than 6 months in the past
        days_past = (date.today() - lease_end).days
        if days_past > 180:
            result["skipped"].append({
                "row": row_num,
                "reason": f"lease end date too far in past ({lease_end.isoformat()}, {days_past}d ago)",
                "raw_row": raw_row,
            })
            continue

        building_address = get("building_address") or f"Unknown - {company_name}"

        # Validate square feet
        sq_ft = _parse_int(get("square_feet"))
        if sq_ft is not None and sq_ft <= 0:
            result["warnings"].append(f"Row {row_num}: invalid square feet ({sq_ft}), set to None")
            sq_ft = None

        # Validate lease_start < lease_end
        lease_start = _parse_date(get("lease_start"))
        if lease_start and lease_start >= lease_end:
            result["warnings"].append(
                f"Row {row_num}: lease start ({lease_start}) >= lease end ({lease_end}), start ignored"
            )
            lease_start = None

        # Check for duplicate address within this import batch
        addr_key = (company_name.lower(), building_address.lower())
        if addr_key in _seen_addresses:
            result["warnings"].append(
                f"Row {row_num}: duplicate address for {company_name} at {building_address}, keeping latest"
            )
        _seen_addresses.add(addr_key)

        lease = {
            "company_name": company_name,
            "building_name": get("building_name") or None,
            "building_address": building_address,
            "square_feet": sq_ft,
            "submarket": _normalize_submarket(get("submarket")) if get("submarket") else None,
            "lease_start": lease_start,
            "lease_end": lease_end,
            "landlord": get("landlord") or None,
            "notes": get("notes") or None,
            "source": source,
        }
        result["leases"].append(lease)

    if not result["leases"] and not result["skipped"]:
        result["warnings"].append("CSV parsed but contained no data rows.")

    unmapped = [h for h in reader.fieldnames if h not in col_map]
    if unmapped:
        result["warnings"].append(f"Unrecognized columns (ignored): {', '.join(unmapped)}")

    logger.info(
        "Lease CSV parsed: %d leases, %d skipped, %d warnings",
        len(result["leases"]), len(result["skipped"]), len(result["warnings"]),
    )
    return result


# ---------------------------------------------------------------------------
# Tracked import: parse + ingest + run tracking
# ---------------------------------------------------------------------------

def import_lease_csv(
    data: bytes | str,
    source: str = "csv_import",
    filename: str | None = None,
) -> dict:
    """Parse a CSV and ingest into the database with full import run tracking.

    Returns:
        {
            "run_id": int,
            "parsed": <parse_lease_csv result dict>,
            "inserted": int,
            "updated": int,
            "failed": int,
        }
    """
    from radar.db.database import (
        create_import_run,
        finish_import_run,
        log_import_error,
        upsert_company,
        upsert_lease_expiration,
        fire_lease_signal,
    )

    # 1. Start the run
    run_id = create_import_run(filename=filename, source=source)

    # 2. Parse
    parsed = parse_lease_csv(data, source=source)

    # 3. Log skipped rows as import errors
    for skip in parsed["skipped"]:
        log_import_error(
            run_id=run_id,
            row_number=skip["row"],
            error_message=skip["reason"],
            raw_row_json=skip.get("raw_row"),
        )

    # 4. Ingest valid leases
    inserted = 0
    updated = 0
    failed = 0

    for lease in parsed["leases"]:
        try:
            cid = upsert_company(name=lease["company_name"])

            # Check if this will be an insert or update
            from radar.db.database import get_connection
            with get_connection() as conn:
                existing = conn.execute(
                    "SELECT id FROM lease_expirations WHERE company_id = ? AND building_address = ?",
                    (cid, lease["building_address"]),
                ).fetchone()
            is_update = existing is not None

            lid = upsert_lease_expiration(
                company_id=cid,
                building_name=lease["building_name"],
                building_address=lease["building_address"],
                square_feet=lease["square_feet"],
                submarket=lease["submarket"],
                lease_start=lease["lease_start"],
                lease_end=lease["lease_end"],
                landlord=lease["landlord"],
                source=lease["source"],
                notes=lease["notes"],
            )
            if lid:
                fire_lease_signal(
                    company_id=cid,
                    building_name=lease["building_name"],
                    square_feet=lease["square_feet"],
                    lease_end=lease["lease_end"],
                    submarket=lease["submarket"],
                )
                if is_update:
                    updated += 1
                else:
                    inserted += 1
        except Exception as e:
            failed += 1
            log_import_error(
                run_id=run_id,
                row_number=0,
                error_message=f"DB error for {lease.get('company_name', '?')}: {e}",
                raw_row_json=json.dumps(lease, default=str),
            )
            logger.warning("Import error for %s: %s", lease.get("company_name"), e)

    # 5. Finish the run
    rows_total = len(parsed["leases"]) + len(parsed["skipped"])
    finish_import_run(
        run_id=run_id,
        rows_total=rows_total,
        rows_inserted=inserted,
        rows_updated=updated,
        rows_failed=failed + len(parsed["skipped"]),
    )

    logger.info(
        "Lease import run #%d: %d inserted, %d updated, %d failed (of %d total)",
        run_id, inserted, updated, failed + len(parsed["skipped"]), rows_total,
    )

    return {
        "run_id": run_id,
        "parsed": parsed,
        "inserted": inserted,
        "updated": updated,
        "failed": failed,
    }
