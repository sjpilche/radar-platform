"""
radar/parsers/submarket_mapper.py — Heuristic address-to-submarket mapping.

Uses the CITY_TO_SUBMARKET dictionary from config.py to extract a city name
from a building address and resolve it to an Illinois industrial submarket.
"""

import re
from typing import Optional

from radar.config import CITY_TO_SUBMARKET, SUBMARKETS


# Pre-compiled pattern: extracts city from addresses like
#   "123 Main St, Joliet, IL 60435"
#   "123 Main St, Joliet IL"
#   "123 Main St, Joliet"
_CITY_RE = re.compile(
    r",\s*([A-Za-z .\-']+?)\s*(?:,\s*(?:IL|Illinois))?\s*(?:\d{5})?$",
    re.IGNORECASE,
)

# Submarket names that might appear directly in an address string
_SUBMARKET_KEYWORDS = {sub.lower(): sub for sub in SUBMARKETS}


def map_address_to_submarket(
    address: str,
    city: Optional[str] = None,
) -> Optional[str]:
    """Resolve an address (and optional city hint) to a submarket.

    Strategy:
      1. If an explicit city is given, look it up directly.
      2. Extract city from the address via regex, then look up.
      3. Check if any known submarket name appears in the address.

    Returns the canonical submarket name or None.
    """
    # 1. Direct city lookup
    if city:
        result = CITY_TO_SUBMARKET.get(city.strip().lower())
        if result:
            return result

    if not address:
        return None

    # 2. Regex extraction from address
    m = _CITY_RE.search(address)
    if m:
        extracted = m.group(1).strip().lower()
        result = CITY_TO_SUBMARKET.get(extracted)
        if result:
            return result

    # 3. Substring match against known submarket names
    addr_lower = address.lower()
    for keyword, canonical in _SUBMARKET_KEYWORDS.items():
        if keyword in addr_lower:
            return canonical

    return None
