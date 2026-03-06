"""
radar/parsers/development_csv_parser.py

Flexible CSV parser for industrial development data.
Heuristically matches column names to our schema fields.
Handles permit feeds, zoning board exports, and broker spreadsheets.
"""

import csv
import io
import re
from datetime import date, datetime
from typing import Any


# ---------------------------------------------------------------------------
# Column name heuristics (lowercase substring match)
# ---------------------------------------------------------------------------

COLUMN_MAP: dict[str, list[str]] = {
    "project_name":      ["project", "name", "building", "development", "title"],
    "developer":         ["developer", "owner", "builder", "company"],
    "municipality":      ["municipality", "city", "village", "town", "jurisdiction"],
    "address":           ["address", "location", "site"],
    "submarket":         ["submarket", "market", "area", "corridor", "region"],
    "square_feet":       ["square_feet", "sf", "sq ft", "sqft", "size", "area_sf", "gla"],
    "building_type":     ["type", "building_type", "bldg_type", "project_type"],
    "status":            ["status", "phase", "stage"],
    "expected_delivery": ["delivery", "completion", "expected", "target_date", "est_delivery"],
    "permit_number":     ["permit", "permit_number", "permit_no", "bp_number"],
    "zoning_case":       ["zoning", "case", "case_number", "zoning_case"],
    "clear_height_ft":   ["clear_height", "height", "ceiling"],
    "dock_doors":        ["dock", "doors", "dock_doors", "loading"],
    "trailer_parking":   ["trailer", "parking", "trailer_parking"],
    "source":            ["source", "data_source"],
    "notes":             ["notes", "comments", "remarks", "description"],
}

# Date formats to try
DATE_FORMATS = [
    "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y",
    "%d/%m/%Y", "%Y/%m/%d", "%B %Y", "%b %Y",
    "%B %d, %Y", "%b %d, %Y",
]

# Status normalization
STATUS_ALIASES = {
    "under construction": "under_construction",
    "in progress": "under_construction",
    "construction": "under_construction",
    "building": "under_construction",
    "permitted": "approved",
    "approved": "approved",
    "entitled": "approved",
    "filed": "filed",
    "pending": "filed",
    "submitted": "filed",
    "planned": "filed",
    "proposed": "filed",
    "rumored": "rumored",
    "rumour": "rumored",
    "speculative": "rumored",
    "delivered": "delivered",
    "complete": "delivered",
    "completed": "delivered",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "withdrawn": "cancelled",
}

# Building type normalization
TYPE_ALIASES = {
    "spec": "spec",
    "speculative": "spec",
    "bts": "build_to_suit",
    "build to suit": "build_to_suit",
    "build-to-suit": "build_to_suit",
    "expansion": "expansion",
    "redevelopment": "redevelopment",
    "renovation": "redevelopment",
    "teardown": "redevelopment",
}


def _match_columns(headers: list[str]) -> dict[str, str | None]:
    """Map CSV column names to our schema fields using heuristic matching."""
    mapping: dict[str, str | None] = {field: None for field in COLUMN_MAP}
    lower_headers = [h.strip().lower().replace(" ", "_") for h in headers]

    for field, keywords in COLUMN_MAP.items():
        for kw in keywords:
            for i, header in enumerate(lower_headers):
                if kw in header:
                    mapping[field] = headers[i]
                    break
            if mapping[field]:
                break

    return mapping


def _parse_date(val: str) -> date | None:
    """Try multiple date formats."""
    val = val.strip()
    if not val:
        return None

    # Handle "Q2 2026" style
    q_match = re.match(r"Q(\d)\s*(\d{4})", val, re.IGNORECASE)
    if q_match:
        quarter = int(q_match.group(1))
        year = int(q_match.group(2))
        month = {1: 3, 2: 6, 3: 9, 4: 12}[quarter]
        return date(year, month, 28)

    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(val, fmt).date()
        except ValueError:
            continue
    return None


def _parse_int(val: str) -> int | None:
    """Parse integer, handling commas and common suffixes."""
    val = val.strip().upper().replace(",", "").replace(" ", "")
    val = re.sub(r"(SF|SQFT|SQ\.?FT\.?)$", "", val).strip()
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def _normalize_status(val: str) -> str:
    """Map free-form status text to our enum values."""
    normalized = val.strip().lower()
    return STATUS_ALIASES.get(normalized, "filed")


def _normalize_type(val: str) -> str:
    """Map free-form building type to our enum."""
    normalized = val.strip().lower().replace("-", " ").replace("_", " ")
    return TYPE_ALIASES.get(normalized, "spec")


def parse_development_csv(raw: bytes | str) -> dict[str, Any]:
    """Parse a development CSV with flexible column matching.

    Returns:
        {
            "developments": [dict, ...],
            "warnings": [str, ...],
            "skipped": [{"row": int, "reason": str}, ...],
        }
    """
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    reader = csv.DictReader(io.StringIO(text))

    if not reader.fieldnames:
        return {"developments": [], "warnings": ["Empty CSV or no headers found."], "skipped": []}

    mapping = _match_columns(list(reader.fieldnames))

    warnings = []
    if not mapping["project_name"] and not mapping["address"]:
        warnings.append("Could not detect project name or address columns.")
    if not mapping["municipality"] and not mapping["address"]:
        warnings.append("Could not detect municipality column.")

    developments = []
    skipped = []

    for row_num, row in enumerate(reader, start=2):
        # Required: at minimum, something to identify the project
        name_val = (row.get(mapping["project_name"]) or "").strip() if mapping["project_name"] else ""
        addr_val = (row.get(mapping["address"]) or "").strip() if mapping["address"] else ""
        muni_val = (row.get(mapping["municipality"]) or "").strip() if mapping["municipality"] else ""

        if not name_val and not addr_val:
            skipped.append({"row": row_num, "reason": "No project name or address"})
            continue

        if not muni_val and addr_val:
            # Try to extract city from address
            parts = addr_val.split(",")
            if len(parts) >= 2:
                muni_val = parts[-2].strip()

        if not muni_val:
            muni_val = "Unknown"

        dev: dict[str, Any] = {
            "project_name": name_val or addr_val,
            "municipality": muni_val,
            "address": addr_val or None,
        }

        # Optional fields
        if mapping["developer"]:
            dev["developer"] = (row.get(mapping["developer"]) or "").strip() or None
        if mapping["submarket"]:
            dev["submarket"] = (row.get(mapping["submarket"]) or "").strip() or None
        if mapping["square_feet"]:
            dev["square_feet"] = _parse_int(row.get(mapping["square_feet"]) or "")
        if mapping["building_type"]:
            val = (row.get(mapping["building_type"]) or "").strip()
            dev["building_type"] = _normalize_type(val) if val else "spec"
        if mapping["status"]:
            val = (row.get(mapping["status"]) or "").strip()
            dev["status"] = _normalize_status(val) if val else "filed"
        else:
            dev["status"] = "filed"
        if mapping["expected_delivery"]:
            dev["expected_delivery"] = _parse_date(row.get(mapping["expected_delivery"]) or "")
        if mapping["permit_number"]:
            dev["permit_number"] = (row.get(mapping["permit_number"]) or "").strip() or None
        if mapping["zoning_case"]:
            dev["zoning_case"] = (row.get(mapping["zoning_case"]) or "").strip() or None
        if mapping["clear_height_ft"]:
            dev["clear_height_ft"] = _parse_int(row.get(mapping["clear_height_ft"]) or "")
        if mapping["dock_doors"]:
            dev["dock_doors"] = _parse_int(row.get(mapping["dock_doors"]) or "")
        if mapping["trailer_parking"]:
            dev["trailer_parking"] = _parse_int(row.get(mapping["trailer_parking"]) or "")
        if mapping["notes"]:
            dev["notes"] = (row.get(mapping["notes"]) or "").strip() or None

        dev["source"] = "csv_import"
        developments.append(dev)

    return {"developments": developments, "warnings": warnings, "skipped": skipped}
