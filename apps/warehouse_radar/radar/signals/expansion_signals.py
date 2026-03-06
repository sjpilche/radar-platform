"""
radar/signals/expansion_signals.py

Detects expansion and funding signals from company_events and writes to signals.

Signal types produced:
  DISTRIBUTION_EXPANSION           — expansion_announced events      (weight 20)
  NEW_MARKET_ENTRY                 — market_entry events             (weight 30)
  CURRENT_LOCATION_CONSTRAINTS     — location_constraints events     (weight 25)
  PE_BACKED_EXPANSION              — pe_backed events                (weight 24)
  MANUFACTURING_CAPACITY_INCREASE  — manufacturing_expansion events  (weight 18)
  FUNDING_ROUND                    — funding_raised events           (weight 15)
  GROWTH_FUNDING                   — growth_funding_raised events    (weight 22)
  FUNDING_ANNOUNCED                — funding_announced events        (weight 12)

Reads from:  company_events
Writes to:   signals
"""

import logging
import sqlite3
from datetime import datetime

from radar.config import DB_PATH, SIGNAL_WEIGHTS
from radar.db.database import get_events_for_company, upsert_signal

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_all_company_ids_with_events() -> list[int]:
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT DISTINCT company_id FROM company_events"
        ).fetchall()
        return [r[0] for r in rows]
    finally:
        conn.close()


def _current_week() -> str:
    return datetime.now().strftime("%Y-%W")


def _days_since(date_str: str | None) -> int:
    if not date_str:
        return 9999
    try:
        from datetime import date
        return (date.today() - date.fromisoformat(date_str[:10])).days
    except ValueError:
        return 9999


def _emit_signal(
    company_id: int,
    signal_type: str,
    source_detail: str | None,
    max_age_days: int,
    events: list,
) -> bool:
    """
    Emit a signal if any of the given events are within max_age_days.
    Returns True if a new signal was created.
    """
    recent = sorted(
        [e for e in events if _days_since(e["occurred_at"]) <= max_age_days],
        key=lambda e: e["occurred_at"] or "", reverse=True,
    )
    if not recent:
        return False

    latest = recent[0]
    detail = latest["detail"] or source_detail or signal_type

    sig_id = upsert_signal(
        company_id=company_id,
        signal_type=signal_type,
        weight=SIGNAL_WEIGHTS[signal_type],
        source="news_processor",
        week_bucket=_current_week(),
        detail=detail[:300] if detail else None,
    )

    if sig_id:
        logger.info(
            "  SIGNAL  %s  company_id=%d  → id=%d  detail=%r",
            signal_type, company_id, sig_id,
            (detail or "")[:60],
        )
        return True

    logger.debug(
        "  SKIP  %s already recorded this week for company_id=%d",
        signal_type, company_id,
    )
    return False


# ---------------------------------------------------------------------------
# Individual detectors
# ---------------------------------------------------------------------------

def _detect_distribution_expansion(company_id: int) -> bool:
    events = get_events_for_company(company_id, event_type="expansion_announced")
    return _emit_signal(
        company_id=company_id,
        signal_type="DISTRIBUTION_EXPANSION",
        source_detail="Distribution/fulfillment expansion announced",
        max_age_days=90,
        events=events,
    )


def _detect_new_market_entry(company_id: int) -> bool:
    events = get_events_for_company(company_id, event_type="market_entry")
    return _emit_signal(
        company_id=company_id,
        signal_type="NEW_MARKET_ENTRY",
        source_detail="New market entry detected",
        max_age_days=120,
        events=events,
    )


def _detect_manufacturing_expansion(company_id: int) -> bool:
    events = get_events_for_company(company_id, event_type="manufacturing_expansion")
    return _emit_signal(
        company_id=company_id,
        signal_type="MANUFACTURING_CAPACITY_INCREASE",
        source_detail="Manufacturing capacity increase announced",
        max_age_days=90,
        events=events,
    )


def _detect_funding(company_id: int) -> bool:
    """Emit GROWTH_FUNDING for large rounds, FUNDING_ROUND for standard, FUNDING_ANNOUNCED for no-amount."""
    created_any = False

    growth_events = get_events_for_company(company_id, event_type="growth_funding_raised")
    if _emit_signal(
        company_id=company_id,
        signal_type="GROWTH_FUNDING",
        source_detail="Large funding round (>=20M)",
        max_age_days=120,
        events=growth_events,
    ):
        created_any = True

    standard_events = get_events_for_company(company_id, event_type="funding_raised")
    if _emit_signal(
        company_id=company_id,
        signal_type="FUNDING_ROUND",
        source_detail="Funding round raised",
        max_age_days=120,
        events=standard_events,
    ):
        created_any = True

    # Funding announced without dollar amount (Series X mentions)
    announced_events = get_events_for_company(company_id, event_type="funding_announced")
    if _emit_signal(
        company_id=company_id,
        signal_type="FUNDING_ANNOUNCED",
        source_detail="Funding round announced",
        max_age_days=120,
        events=announced_events,
    ):
        created_any = True

    return created_any


def _detect_location_constraints(company_id: int) -> bool:
    """Emit CURRENT_LOCATION_CONSTRAINTS when company shows signs of outgrowing space."""
    events = get_events_for_company(company_id, event_type="location_constraints")
    return _emit_signal(
        company_id=company_id,
        signal_type="CURRENT_LOCATION_CONSTRAINTS",
        source_detail="Company showing space constraints or relocation intent",
        max_age_days=60,
        events=events,
    )


def _detect_pe_backed(company_id: int) -> bool:
    """Emit PE_BACKED_EXPANSION when PE firm involvement is detected."""
    events = get_events_for_company(company_id, event_type="pe_backed")
    return _emit_signal(
        company_id=company_id,
        signal_type="PE_BACKED_EXPANSION",
        source_detail="Private equity backing detected — expansion capital available",
        max_age_days=120,
        events=events,
    )


def _detect_workforce_restructuring(company_id: int) -> bool:
    """Emit WORKFORCE_RESTRUCTURING when a WARN Act filing is detected.

    WARN filings indicate mass layoffs/plant closures — often a precursor to
    consolidating into a new, more efficient facility.
    """
    events = get_events_for_company(company_id, event_type="workforce_restructuring")
    return _emit_signal(
        company_id=company_id,
        signal_type="WORKFORCE_RESTRUCTURING",
        source_detail="WARN Act filing — workforce restructuring, possible facility consolidation",
        max_age_days=90,
        events=events,
    )


def _detect_expansion_permit(company_id: int) -> bool:
    """Emit EXPANSION_PERMIT when a building permit for warehouse/distribution work is detected."""
    events = get_events_for_company(company_id, event_type="expansion_permit")
    return _emit_signal(
        company_id=company_id,
        signal_type="EXPANSION_PERMIT",
        source_detail="Building permit filed for warehouse or distribution facility work",
        max_age_days=60,
        events=events,
    )


def _detect_corporate_expansion(company_id: int) -> bool:
    """Emit CORPORATE_EXPANSION when a SEC 8-K filing references DC/warehouse activity."""
    events = get_events_for_company(company_id, event_type="corporate_expansion")
    return _emit_signal(
        company_id=company_id,
        signal_type="CORPORATE_EXPANSION",
        source_detail="SEC 8-K filing references distribution center or warehouse expansion",
        max_age_days=90,
        events=events,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run() -> int:
    """Run all expansion signal detectors across every company with events.

    Returns total number of new signals created.
    """
    company_ids = _get_all_company_ids_with_events()
    if not company_ids:
        logger.info("Expansion signals: no company events found. Run processors first.")
        return 0

    logger.info("Expansion signals: checking %d companies.", len(company_ids))
    total = 0

    for company_id in company_ids:
        logger.debug("  Checking company_id=%d", company_id)
        if _detect_distribution_expansion(company_id):
            total += 1
        if _detect_new_market_entry(company_id):
            total += 1
        if _detect_location_constraints(company_id):
            total += 1
        if _detect_pe_backed(company_id):
            total += 1
        if _detect_manufacturing_expansion(company_id):
            total += 1
        if _detect_funding(company_id):
            total += 1
        if _detect_workforce_restructuring(company_id):
            total += 1
        if _detect_expansion_permit(company_id):
            total += 1
        if _detect_corporate_expansion(company_id):
            total += 1

    logger.info("Expansion signal detection done. New signals created: %d", total)
    return total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    from radar.db.database import init_db
    init_db()
    run()
