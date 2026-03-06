"""
radar/utils/noise_filter.py

Centralized noise filtering and name normalization for company names.

Usage (anywhere in the pipeline):

    from radar.utils.noise_filter import is_noise_company, normalize_company_name

    name = normalize_company_name(raw_name)
    noise, reason = is_noise_company(name)
    if noise:
        logger.debug("  NOISE  %r — %s", name, reason)
        continue

Checks applied in priority order:
  1. Empty / missing name
  2. Name too short (< COMPANY_NAME_MIN_LENGTH chars)
  3. Exact match against GENERIC_EXACT_NAMES (single generic words)
  4. Exact match against known city names in CITY_TO_SUBMARKET
  5. Substring match against BROKER_FRAGMENTS (real-estate advisors)
  6. Substring match against NON_TENANT_FRAGMENTS (universities, entertainment)
  7. Exact fragment match against NOISE_COMPANY_FRAGMENTS (staffing agencies, gig)
  8. Substring keyword match against STAFFING_KEYWORDS

Returns (True, reason_string) for noise, (False, "") for clean.
"""

import re

from radar.config import (
    CITY_TO_SUBMARKET,
    COMPANY_NAME_MIN_LENGTH,
    GENERIC_EXACT_NAMES,
    BROKER_FRAGMENTS,
    NON_TENANT_FRAGMENTS,
    NOISE_COMPANY_FRAGMENTS,
    STAFFING_KEYWORDS,
)


def normalize_company_name(name: str) -> str:
    """
    Clean a raw company name for consistent storage and matching.

    - Strips leading/trailing whitespace
    - Collapses internal runs of whitespace to a single space
    - Strips trailing punctuation characters (., ; : !)
    - Does NOT change capitalization (preserves intentional cases like "UrbanBox")

    Examples:
        "Mondelez International ."  -> "Mondelez International"
        "  Kraft  Heinz  "          -> "Kraft Heinz"
        "FedEx,"                    -> "FedEx"
    """
    if not name:
        return ""
    name = name.strip()
    name = re.sub(r"\s+", " ", name)
    name = name.rstrip(".,;:!?")
    return name.strip()


def is_noise_company(name: str | None) -> tuple[bool, str]:
    """
    Return (True, reason) if the company name is noise, (False, "") otherwise.

    Designed to be called at both collection time (before writing to DB) and
    processing time (before creating company_events) for belt-and-suspenders
    filtering.
    """
    if not name or not name.strip():
        return True, "empty name"

    clean = name.strip()
    lower = clean.lower()

    # ── 1. Too short ──────────────────────────────────────────────────────────
    if len(clean) < COMPANY_NAME_MIN_LENGTH:
        return True, f"name too short ({len(clean)} chars): {clean!r}"

    # ── 2. Generic single-word "company names" ────────────────────────────────
    if lower in GENERIC_EXACT_NAMES:
        return True, f"generic name: {clean!r}"

    # ── 3. City name used as company name (exact match) ───────────────────────
    # If the entire name is a city in our market, it's a geographic label not
    # a company (e.g. "Moline" or "Joliet" extracted from a news headline).
    if lower in CITY_TO_SUBMARKET:
        return True, f"city name mistaken for company: {clean!r}"

    # ── 4. Real-estate broker / advisor ──────────────────────────────────────
    for frag in BROKER_FRAGMENTS:
        if frag in lower:
            return True, f"real-estate broker/advisor: {frag!r} in {clean!r}"

    # ── 5. Non-tenant industry (universities, entertainment studios) ──────────
    for frag in NON_TENANT_FRAGMENTS:
        if frag in lower:
            return True, f"non-tenant industry: {frag!r} in {clean!r}"

    # ── 6. Known noisy company fragments ─────────────────────────────────────
    for fragment in NOISE_COMPANY_FRAGMENTS:
        if fragment in lower:
            return True, f"noise company: {fragment!r} in {clean!r}"

    # ── 7. Generic staffing / recruiting keywords ─────────────────────────────
    for kw in STAFFING_KEYWORDS:
        if kw in lower:
            return True, f"staffing keyword: {kw!r} in {clean!r}"

    return False, ""
