"""
scoring/icp_scoring.py -- Ideal Customer Profile (ICP) scoring layer.

Applies a multiplier to lead scores based on how well the account matches
the ideal customer profile for CFO/finance/accounting/data services.

Factors:
  - Industry match (construction = 2x, professional services = 1.5x, etc.)
  - Revenue band ($10M-$300M sweet spot)
  - Size band (mid_market = best fit)
  - Geography (US-based = baseline)

The ICP score is stored as a separate column on the leads table and
the final lead score is: signal_score * icp_multiplier.
"""

import logging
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

# ---------------------------------------------------------------------------
# ICP rules
# ---------------------------------------------------------------------------

# Industry multipliers (matched case-insensitively against accounts.industry)
INDUSTRY_MULTIPLIERS: dict[str, float] = {
    # Tier 1: Perfect fit -- direct Jake CFO / Data Rehab targets
    "construction":              2.0,
    "general contractor":        2.0,
    "subcontractor":             2.0,
    "specialty contractor":      2.0,
    "engineering & construction": 1.9,
    "infrastructure":            1.8,
    "real estate development":   1.7,
    # Tier 2: Strong fit -- finance-heavy industries
    "manufacturing":             1.5,
    "professional services":     1.5,
    "financial services":        1.4,
    "healthcare":                1.4,
    "real estate":               1.4,
    "transportation & logistics": 1.3,
    "energy":                    1.3,
    # Tier 3: Moderate fit
    "technology":                1.2,
    "retail":                    1.1,
    "food & beverage":           1.1,
    "hospitality":               1.1,
    # Default for unknown
}
DEFAULT_INDUSTRY_MULTIPLIER = 1.0

# Size band multipliers
SIZE_BAND_MULTIPLIERS: dict[str, float] = {
    "mid_market":    1.4,   # $10M-$200M -- sweet spot
    "smb":           1.1,   # $1M-$10M -- can sell Data Rehab
    "enterprise":    1.2,   # $200M+ -- bigger deals but harder to close
    "unknown":       1.0,
}

# Revenue-based adjustments (would need enrichment to know actual revenue)
# For now this is driven by size_band above


def _get_industry_multiplier(industry: str | None) -> float:
    """Look up industry multiplier, case-insensitive partial match."""
    if not industry:
        return DEFAULT_INDUSTRY_MULTIPLIER

    industry_lower = industry.lower().strip()

    # Exact match first
    if industry_lower in INDUSTRY_MULTIPLIERS:
        return INDUSTRY_MULTIPLIERS[industry_lower]

    # Partial match -- check if any key is contained in the industry string
    for key, mult in INDUSTRY_MULTIPLIERS.items():
        if key in industry_lower or industry_lower in key:
            return mult

    return DEFAULT_INDUSTRY_MULTIPLIER


def run() -> int:
    """Apply ICP multiplier to all scored leads. Returns count updated."""
    updated = 0

    with get_connection(DB_PATH) as conn:
        # Get all leads with their account data
        rows = conn.execute("""
            SELECT l.id, l.account_id, l.score, a.industry, a.size_band
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.score > 0
        """).fetchall()

    if not rows:
        logger.info("icp_scoring: no leads to score.")
        return 0

    logger.info("icp_scoring: applying ICP multiplier to %d leads.", len(rows))

    with get_connection(DB_PATH) as conn:
        for row in rows:
            industry_mult = _get_industry_multiplier(row["industry"])
            size_mult = SIZE_BAND_MULTIPLIERS.get(row["size_band"] or "unknown", 1.0)

            icp_multiplier = round(industry_mult * size_mult, 3)
            adjusted_score = round(row["score"] * icp_multiplier, 4)

            conn.execute(
                """UPDATE leads
                   SET score = ?,
                       icp_multiplier = ?,
                       updated_at = CURRENT_TIMESTAMP
                   WHERE id = ?""",
                (adjusted_score, icp_multiplier, row["id"]),
            )
            updated += 1

    logger.info("icp_scoring: updated %d leads with ICP multipliers.", updated)
    return updated
