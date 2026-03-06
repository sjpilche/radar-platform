"""
radar/intelligence/lead_intel.py

Lead Intelligence Engine — transforms raw signal scores into actionable
broker intelligence: SF estimates, timelines, narratives, talking points,
and confidence tiers.

Runs after lead_scoring.py in the pipeline.

Reads from:  signals, company_events, leads, lease_expirations, submarket_metrics
Writes to:   leads (intelligence_summary, talking_points, confidence_tier,
             estimated_sf, timeline, target_submarket)
"""

import json
import logging
from datetime import date, datetime

from radar.config import SIGNAL_WEIGHTS, SUBMARKETS, CITY_TO_SUBMARKET, SUBMARKET_TO_REGION
from radar.db.database import (
    get_active_signals,
    get_all_company_ids_with_signals,
    get_connection,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# SF estimation heuristics
# ---------------------------------------------------------------------------

# Average SF per warehouse worker — industry rule of thumb for total facility
# footprint estimation. Modern e-commerce/fulfillment: 600-700 SF per worker
# (accounts for picking aisles, receiving docks, racking, staging areas).
# Heavy manufacturing/bulk distribution: 1,500-3,000 SF per worker.
# We use 650 as the midpoint for mixed warehouse/fulfillment operations.
SF_PER_WAREHOUSE_HIRE = 650

# Round estimates to nearest N SF for cleaner broker presentation
SF_ROUND_TO = 25_000

# Minimum floor — don't estimate below this
SF_MINIMUM = 25_000


def _sf_bucket(sf: int) -> str:
    """Return a broker-friendly size bucket instead of a false-precision SF estimate."""
    if sf < 50_000:
        return "<50,000 SF"
    if sf < 100_000:
        return "50,000–100,000 SF"
    if sf < 250_000:
        return "100,000–250,000 SF"
    if sf < 500_000:
        return "250,000–500,000 SF"
    return "500,000+ SF"


def _estimate_sf_from_hiring(company_id: int) -> int | None:
    """Estimate warehouse SF demand from recent hiring volume.

    Logic: count warehouse_hire events in last 90 days × SF_PER_WAREHOUSE_HIRE.
    This is a rough proxy — companies hire before they move, and headcount
    correlates with space need.
    """
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) FROM company_events
            WHERE company_id = ?
              AND event_type = 'warehouse_hire'
              AND occurred_at >= DATE('now', '-90 days')
            """,
            (company_id,),
        ).fetchone()
        hire_count = row[0] if row else 0

    if hire_count < 2:
        return None

    raw_sf = hire_count * SF_PER_WAREHOUSE_HIRE
    # Round up to nearest SF_ROUND_TO
    estimated = max(SF_MINIMUM, ((raw_sf + SF_ROUND_TO - 1) // SF_ROUND_TO) * SF_ROUND_TO)
    return estimated


def _get_lease_sf(company_id: int) -> int | None:
    """Get known SF from lease expirations (most reliable source)."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT square_feet FROM lease_expirations
            WHERE company_id = ?
              AND square_feet IS NOT NULL
              AND square_feet > 0
            ORDER BY square_feet DESC
            LIMIT 1
            """,
            (company_id,),
        ).fetchone()
    return row[0] if row else None


def estimate_sf(company_id: int) -> int | None:
    """Best SF estimate — lease data wins, then hiring inference."""
    lease_sf = _get_lease_sf(company_id)
    if lease_sf is not None:
        return lease_sf
    return _estimate_sf_from_hiring(company_id)


# ---------------------------------------------------------------------------
# Timeline estimation
# ---------------------------------------------------------------------------

# Signal type → estimated months until space needed
TIMELINE_MAP: dict[str, tuple[int, int]] = {
    "LEASE_EXPIRY_KNOWN":              (0, 0),   # use actual expiry date
    "CURRENT_LOCATION_CONSTRAINTS":    (0, 6),
    "HIRING_SPIKE":                    (3, 6),
    "SUSTAINED_HIRING_RAMP":           (3, 9),
    "MULTI_MARKET_EXPANSION":          (3, 9),
    "NEW_MARKET_ENTRY":                (3, 6),
    "DISTRIBUTION_EXPANSION":          (3, 6),
    "PE_BACKED_EXPANSION":             (6, 12),
    "LOGISTICS_EXECUTIVE_HIRE":        (6, 12),
    "WAREHOUSE_MANAGER_HIRE":          (3, 9),
    "MANUFACTURING_CAPACITY_INCREASE": (6, 12),
    "GROWTH_FUNDING":                  (6, 12),
    "FUNDING_ROUND":                   (3, 9),
    "FUNDING_ANNOUNCED":               (6, 12),
    "HIRING_SURGE":                    (3, 6),
    "WORKFORCE_RESTRUCTURING":         (3, 9),
    "EXPANSION_PERMIT":                (0, 6),
    "CORPORATE_EXPANSION":             (3, 18),
}


def _get_lease_timeline(company_id: int) -> str | None:
    """Timeline from nearest lease expiry."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT lease_end FROM lease_expirations
            WHERE company_id = ?
              AND julianday(lease_end) > julianday('now')
            ORDER BY lease_end ASC
            LIMIT 1
            """,
            (company_id,),
        ).fetchone()

    if not row:
        return None

    try:
        lease_end = date.fromisoformat(row[0][:10])
        months = (lease_end - date.today()).days / 30.0
        if months <= 6:
            return "0-6 months"
        elif months <= 12:
            return "6-12 months"
        else:
            return "12-24 months"
    except (ValueError, TypeError):
        return None


def estimate_timeline(company_id: int, signal_types: list[str]) -> str:
    """Best timeline estimate — lease data wins, then signal-based inference."""
    # Lease-based timeline is most reliable
    lease_tl = _get_lease_timeline(company_id)
    if lease_tl:
        return lease_tl

    if not signal_types:
        return "6-12 months"

    # Use the most urgent signal's timeline
    best_lo = 12
    best_hi = 24
    for st in signal_types:
        if st in TIMELINE_MAP:
            lo, hi = TIMELINE_MAP[st]
            if lo == 0 and hi == 0:
                continue  # LEASE_EXPIRY handled above
            if lo < best_lo or (lo == best_lo and hi < best_hi):
                best_lo, best_hi = lo, hi

    return f"{best_lo}-{best_hi} months"


# ---------------------------------------------------------------------------
# Submarket recommendation
# ---------------------------------------------------------------------------

def recommend_submarket(company_id: int) -> str | None:
    """Recommend a target submarket from lease data or event locations."""
    # Check lease data first
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT submarket FROM lease_expirations
            WHERE company_id = ? AND submarket IS NOT NULL
            ORDER BY lease_end ASC
            LIMIT 1
            """,
            (company_id,),
        ).fetchone()

    if row and row[0]:
        return row[0]

    # Check if company HQ hints at a submarket
    with get_connection() as conn:
        row = conn.execute(
            "SELECT hq_city FROM companies WHERE id = ?",
            (company_id,),
        ).fetchone()

    if row and row[0]:
        city = row[0].lower().strip()
        # Strip state suffix like ", IL" or ", Illinois"
        if "," in city:
            city = city.split(",")[0].strip()
        # Use the comprehensive config mapping
        if city in CITY_TO_SUBMARKET:
            return CITY_TO_SUBMARKET[city]
        # Partial match for multi-word cities
        for key, sub in CITY_TO_SUBMARKET.items():
            if key in city:
                return sub

    return None


# ---------------------------------------------------------------------------
# Confidence tier
# ---------------------------------------------------------------------------

def assess_confidence(signal_types: list[str], signal_count: int) -> str:
    """Assign a confidence tier based on signal composition.

    - confirmed:   LEASE_EXPIRY_KNOWN present (known move event)
    - strong:      3+ signals, or exec hire + hiring spike combo
    - emerging:    2 signals
    - speculative: 1 signal
    """
    type_set = set(signal_types)

    if "LEASE_EXPIRY_KNOWN" in type_set:
        return "confirmed"

    if signal_count >= 3:
        return "strong"

    # Exec hire + hiring activity = strong signal even with only 2
    strong_combos = [
        {"LOGISTICS_EXECUTIVE_HIRE", "HIRING_SPIKE"},
        {"LOGISTICS_EXECUTIVE_HIRE", "DISTRIBUTION_EXPANSION"},
        {"NEW_MARKET_ENTRY", "HIRING_SPIKE"},
        {"GROWTH_FUNDING", "DISTRIBUTION_EXPANSION"},
    ]
    for combo in strong_combos:
        if combo.issubset(type_set):
            return "strong"

    if signal_count >= 2:
        return "emerging"

    return "speculative"


# ---------------------------------------------------------------------------
# Narrative generation
# ---------------------------------------------------------------------------

SIGNAL_VERBS = {
    "HIRING_SPIKE":                    "is aggressively hiring warehouse staff",
    "SUSTAINED_HIRING_RAMP":           "has been steadily growing their warehouse team for weeks",
    "MULTI_MARKET_EXPANSION":          "is hiring across multiple markets simultaneously",
    "LOGISTICS_EXECUTIVE_HIRE":        "recently hired a senior logistics executive",
    "WAREHOUSE_MANAGER_HIRE":          "posted for a warehouse manager role",
    "DISTRIBUTION_EXPANSION":          "announced distribution expansion plans",
    "NEW_MARKET_ENTRY":                "is entering the Illinois market",
    "MANUFACTURING_CAPACITY_INCREASE": "is increasing manufacturing capacity",
    "FUNDING_ROUND":                   "recently closed a funding round",
    "FUNDING_ANNOUNCED":               "announced a new funding round",
    "GROWTH_FUNDING":                  "secured significant growth capital",
    "PE_BACKED_EXPANSION":             "is backed by private equity with expansion capital",
    "LEASE_EXPIRY_KNOWN":              "has a lease expiring soon",
    "CURRENT_LOCATION_CONSTRAINTS":    "is facing space constraints at their current facility",
    "HIRING_SURGE":                    "is experiencing a surge in warehouse hiring activity",
    "WORKFORCE_RESTRUCTURING":         "filed a WARN Act notice indicating workforce restructuring",
    "EXPANSION_PERMIT":                "pulled a building permit for warehouse or distribution work",
    "CORPORATE_EXPANSION":             "filed an SEC disclosure referencing distribution or warehouse expansion",
}

CONFIDENCE_OPENERS = {
    "confirmed":   "This is a confirmed mover.",
    "strong":      "Multiple signals point to near-term space needs.",
    "emerging":    "Early signals suggest potential expansion.",
    "speculative": "Initial signal worth monitoring.",
}


def generate_narrative(
    company_name: str,
    signal_types: list[str],
    signal_details: list[str],
    confidence: str,
    estimated_sf: int | None,
    timeline: str,
    submarket: str | None,
) -> str:
    """Generate a 2-3 sentence broker-ready narrative."""
    # Opening — what the company is doing
    actions = []
    for st in signal_types[:3]:  # cap at 3 for readability
        verb = SIGNAL_VERBS.get(st)
        if verb:
            actions.append(verb)

    if actions:
        if len(actions) == 1:
            action_text = actions[0]
        elif len(actions) == 2:
            action_text = f"{actions[0]} and {actions[1]}"
        else:
            action_text = f"{actions[0]}, {actions[1]}, and {actions[2]}"
        opener = f"{company_name} {action_text}."
    else:
        opener = f"{company_name} shows activity suggesting warehouse space needs."

    # Middle — the implication
    parts = []
    if estimated_sf is not None and estimated_sf > 0:
        parts.append(f"estimated demand of {_sf_bucket(estimated_sf)}")
    if timeline:
        parts.append(f"timeline of {timeline}")
    if submarket:
        parts.append(f"likely targeting {submarket}")

    if parts:
        # Capitalize first part naturally
        joined = ", ".join(parts)
        middle = joined[0].upper() + joined[1:] + "."
    else:
        middle = ""

    # Closer — confidence
    closer = CONFIDENCE_OPENERS.get(confidence, "")

    sentences = [s for s in [opener, middle, closer] if s]
    return " ".join(sentences)


# ---------------------------------------------------------------------------
# Talking points
# ---------------------------------------------------------------------------

def generate_talking_points(
    company_name: str,
    signal_types: list[str],
    signal_details: list[str],
    estimated_sf: int | None,
    timeline: str,
    submarket: str | None,
    confidence: str,
) -> list[str]:
    """Generate 3 actionable broker talking points for the call."""
    points = []
    type_set = set(signal_types)

    # Point 1: The hook — why you're calling
    if "LEASE_EXPIRY_KNOWN" in type_set:
        # Find lease detail
        lease_detail = next(
            (d for d, st in zip(signal_details, signal_types) if st == "LEASE_EXPIRY_KNOWN"),
            None,
        )
        if lease_detail:
            points.append(f"Your lease ({lease_detail}) is approaching expiration — have you started evaluating options?")
        else:
            points.append("Your current lease is approaching expiration — have you started evaluating options?")
    elif "HIRING_SPIKE" in type_set:
        points.append(f"I noticed {company_name} is growing the warehouse team significantly — are you running out of space?")
    elif "NEW_MARKET_ENTRY" in type_set:
        points.append(f"Congratulations on the Illinois market entry — I specialize in industrial space across Illinois and can help you find the right fit.")
    elif "DISTRIBUTION_EXPANSION" in type_set:
        points.append(f"I saw the expansion announcement — I work with several properties that could match your distribution needs.")
    elif "LOGISTICS_EXECUTIVE_HIRE" in type_set:
        points.append(f"With the new logistics leadership on board, are you evaluating your facility footprint?")
    elif "GROWTH_FUNDING" in type_set or "FUNDING_ROUND" in type_set:
        points.append(f"With the recent capital raise, is {company_name} looking at expanding its physical footprint?")
    else:
        points.append(f"I work with companies in your space and wanted to discuss your facility needs in the Chicago market.")

    # Point 2: The value — what you bring
    if submarket:
        points.append(f"I have deep inventory knowledge in {submarket} and can show you options before they hit the market.")
    elif estimated_sf is not None and estimated_sf > 0:
        points.append(f"For a requirement in the {_sf_bucket(estimated_sf)} range, I can map out the best-fit options across Illinois submarkets.")
    else:
        points.append("I can provide a market overview of Illinois industrial options tailored to your operations.")

    # Point 3: The close — next step (adjusted for timeline urgency)
    is_urgent = timeline and ("0-3" in timeline or "0-6" in timeline)
    if confidence == "confirmed" and is_urgent:
        points.append("I'd like to set up a quick tour of 2-3 properties that match your timeline — are you free this week?")
    elif confidence in ("confirmed", "strong"):
        points.append("Can I send over a curated shortlist of available properties that fit your profile and timeline?")
    elif confidence == "emerging":
        points.append("Even if timing isn't immediate, I can keep you updated on options as they come available.")
    else:
        points.append("Would a quick 10-minute market briefing be useful as you plan ahead?")

    return points[:3]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _match_developments(estimated_sf: int | None, target_submarket: str | None) -> list[str]:
    """Find development projects that could serve this lead's requirements.

    Returns list of short descriptions like "420K SF spec in I-55 (delivering Q3 2026)".
    """
    if not estimated_sf and not target_submarket:
        return []

    with get_connection() as conn:
        # Find active developments (not cancelled/delivered) that are spec or available
        query = """
            SELECT project_name, submarket, square_feet, building_type,
                   status, expected_delivery
            FROM developments
            WHERE status IN ('under_construction', 'approved', 'filed')
              AND building_type IN ('spec', 'redevelopment')
        """
        params: list = []

        # Filter by submarket if known
        if target_submarket:
            query += " AND submarket = ?"
            params.append(target_submarket)

        query += " ORDER BY expected_delivery ASC"
        rows = conn.execute(query, params).fetchall()

    if not rows:
        return []

    matches = []
    for r in rows:
        sf = r["square_feet"] or 0
        # If we have an SF estimate, only show buildings within 50-200% of need
        if estimated_sf and sf > 0:
            if sf < estimated_sf * 0.5 or sf > estimated_sf * 2.5:
                continue

        delivery = r["expected_delivery"] or "TBD"
        if isinstance(delivery, str) and len(delivery) >= 10:
            try:
                d = date.fromisoformat(delivery[:10])
                delivery = d.strftime("%b %Y")
            except ValueError:
                pass

        desc = f"{sf // 1000:,}K SF {r['building_type']} in {r['submarket'] or 'TBD'}"
        desc += f" ({r['status'].replace('_', ' ')}, delivering {delivery})"
        matches.append(desc)

    return matches[:3]  # Cap at top 3


def generate_intelligence(company_id: int) -> dict | None:
    """Generate full lead intelligence for one company.

    Returns dict with: estimated_sf, timeline, target_submarket,
    intelligence_summary, talking_points, confidence_tier
    — or None if no signals.
    """
    signals = get_active_signals(company_id, lookback_days=180)
    if not signals:
        return None

    signal_types = [s["signal_type"] for s in signals]
    signal_details = [s["detail"] or "" for s in signals]
    signal_count = len(signals)

    # Get company name
    with get_connection() as conn:
        row = conn.execute("SELECT name FROM companies WHERE id = ?", (company_id,)).fetchone()
    company_name = row[0] if row else "Unknown"

    # Compute each intelligence component
    sf = estimate_sf(company_id)
    tl = estimate_timeline(company_id, signal_types)
    sub = recommend_submarket(company_id)
    conf = assess_confidence(signal_types, signal_count)

    # Find matching development pipeline projects
    dev_matches = _match_developments(sf, sub)

    narrative = generate_narrative(
        company_name, signal_types, signal_details,
        conf, sf, tl, sub,
    )
    # Append development matches to narrative
    if dev_matches:
        narrative += f" Available supply: {'; '.join(dev_matches)}."

    points = generate_talking_points(
        company_name, signal_types, signal_details,
        sf, tl, sub, conf,
    )

    # Derive market region from submarket
    region = SUBMARKET_TO_REGION.get(sub) if sub else None

    return {
        "estimated_sf": sf,
        "timeline": tl,
        "target_submarket": sub,
        "market_region": region,
        "intelligence_summary": narrative,
        "talking_points": json.dumps(points),
        "confidence_tier": conf,
    }


def run() -> int:
    """Generate intelligence for all companies with signals.

    Returns the number of leads enriched.
    """
    company_ids = get_all_company_ids_with_signals()

    if not company_ids:
        logger.info("Intel: no signals found.")
        return 0

    logger.info("Intel: generating intelligence for %d companies.", len(company_ids))
    enriched = 0

    for company_id in company_ids:
        intel = generate_intelligence(company_id)
        if not intel:
            continue

        with get_connection() as conn:
            cur = conn.execute(
                """
                UPDATE leads SET
                    estimated_sf          = COALESCE(?, estimated_sf),
                    timeline              = COALESCE(?, timeline),
                    target_submarket      = COALESCE(?, target_submarket),
                    market_region         = COALESCE(?, market_region),
                    intelligence_summary  = ?,
                    talking_points        = ?,
                    confidence_tier       = ?,
                    updated_at            = CURRENT_TIMESTAMP
                WHERE company_id = ?
                """,
                (
                    intel["estimated_sf"],
                    intel["timeline"],
                    intel["target_submarket"],
                    intel["market_region"],
                    intel["intelligence_summary"],
                    intel["talking_points"],
                    intel["confidence_tier"],
                    company_id,
                ),
            )
            if cur.rowcount > 0:
                enriched += 1

        logger.info(
            "  company_id=%d  confidence=%s  sf=%s  timeline=%s",
            company_id, intel["confidence_tier"],
            f"{intel['estimated_sf']:,}" if intel["estimated_sf"] else "-",
            intel["timeline"],
        )

    logger.info("Intel done. %d leads enriched.", enriched)
    return enriched


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    from radar.db.database import init_db
    init_db()
    run()
