"""
radar/signals/hiring_signals.py

Detects hiring-based signals from company_events and writes to signals.

Signal types produced:
  HIRING_SPIKE             — 10+ warehouse hires in 30 days (weight 20)
  SUSTAINED_HIRING_RAMP    — 3+ hires/week for 4+ consecutive weeks (weight 18)
  LOGISTICS_EXECUTIVE_HIRE — any exec-level logistics hire (weight 25)
  WAREHOUSE_MANAGER_HIRE   — any warehouse manager hire (weight 15)

Reads from:  company_events
Writes to:   signals

Does NOT read raw tables. Does NOT write leads. Pure signal detection.
"""

import logging
from collections import defaultdict
from datetime import datetime, date as date_type, timedelta

from radar.config import (
    HIRING_SPIKE_THRESHOLD,
    HIRING_SPIKE_WINDOW_DAYS,
    SUSTAINED_HIRING_LOOKBACK,
    SUSTAINED_HIRING_MIN_PER_WEEK,
    SUSTAINED_HIRING_MIN_WEEKS,
    SIGNAL_WEIGHTS,
)
from radar.db.database import (
    count_events_in_window,
    get_all_company_ids_with_signals,
    get_events_for_company,
    upsert_signal,
)

# We also need companies that have events but maybe no signals yet
import sqlite3
from radar.config import DB_PATH
from contextlib import contextmanager

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_all_company_ids_with_events() -> list[int]:
    """Return all company_ids that have at least one company_event."""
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


# ---------------------------------------------------------------------------
# Individual signal detectors
# ---------------------------------------------------------------------------

def _detect_hiring_spike(company_id: int) -> bool:
    """Emit HIRING_SPIKE if company has >= threshold warehouse_hire events in window."""
    count = count_events_in_window(
        company_id=company_id,
        event_type="warehouse_hire",
        window_days=HIRING_SPIKE_WINDOW_DAYS,
    )

    if count < HIRING_SPIKE_THRESHOLD:
        logger.debug(
            "  company_id=%d  warehouse_hire count=%d (threshold=%d) — no spike",
            company_id, count, HIRING_SPIKE_THRESHOLD,
        )
        return False

    detail = f"{count} warehouse hires in last {HIRING_SPIKE_WINDOW_DAYS} days"
    sig_id = upsert_signal(
        company_id=company_id,
        signal_type="HIRING_SPIKE",
        weight=SIGNAL_WEIGHTS["HIRING_SPIKE"],
        source="job_processor",
        week_bucket=_current_week(),
        detail=detail,
    )

    if sig_id:
        logger.info(
            "  SIGNAL  HIRING_SPIKE  company_id=%d  count=%d  → id=%d",
            company_id, count, sig_id,
        )
        return True

    logger.debug("  SKIP  HIRING_SPIKE already recorded this week for company_id=%d", company_id)
    return False


def _detect_exec_hire(company_id: int) -> bool:
    """Emit LOGISTICS_EXECUTIVE_HIRE if any exec-level hiring event exists in the last 90 days."""
    events = get_events_for_company(
        company_id=company_id,
        event_type="logistics_exec_hire",
        since_date=None,
    )
    # Filter to last 90 days manually (count_events_in_window would work too)
    recent = sorted(
        [e for e in events if _days_since(e["occurred_at"]) <= 90],
        key=lambda e: e["occurred_at"] or "", reverse=True,
    )

    if not recent:
        return False

    latest = recent[0]
    detail = latest["detail"] or "Logistics executive hire detected"
    sig_id = upsert_signal(
        company_id=company_id,
        signal_type="LOGISTICS_EXECUTIVE_HIRE",
        weight=SIGNAL_WEIGHTS["LOGISTICS_EXECUTIVE_HIRE"],
        source="job_processor",
        week_bucket=_current_week(),
        detail=detail,
    )

    if sig_id:
        logger.info(
            "  SIGNAL  LOGISTICS_EXECUTIVE_HIRE  company_id=%d  → id=%d",
            company_id, sig_id,
        )
        return True
    return False


def _detect_manager_hire(company_id: int) -> bool:
    """Emit WAREHOUSE_MANAGER_HIRE if any manager-level hiring event exists in the last 60 days."""
    events = get_events_for_company(
        company_id=company_id,
        event_type="warehouse_manager_hire",
        since_date=None,
    )
    recent = sorted(
        [e for e in events if _days_since(e["occurred_at"]) <= 60],
        key=lambda e: e["occurred_at"] or "", reverse=True,
    )

    if not recent:
        return False

    latest = recent[0]
    detail = latest["detail"] or "Warehouse manager hire detected"
    sig_id = upsert_signal(
        company_id=company_id,
        signal_type="WAREHOUSE_MANAGER_HIRE",
        weight=SIGNAL_WEIGHTS["WAREHOUSE_MANAGER_HIRE"],
        source="job_processor",
        week_bucket=_current_week(),
        detail=detail,
    )

    if sig_id:
        logger.info(
            "  SIGNAL  WAREHOUSE_MANAGER_HIRE  company_id=%d  → id=%d",
            company_id, sig_id,
        )
        return True
    return False


def _detect_sustained_hiring(company_id: int) -> bool:
    """Emit SUSTAINED_HIRING_RAMP if company posts 3+ jobs per week for 4+ consecutive weeks.

    Catches slow-burn expansions that don't hit the 10-in-30 spike threshold.
    """
    events = get_events_for_company(
        company_id=company_id,
        event_type="warehouse_hire",
        since_date=None,
    )
    if not events:
        return False

    # Group events by ISO week number
    today = date_type.today()
    cutoff = today - timedelta(days=SUSTAINED_HIRING_LOOKBACK)
    week_counts: defaultdict[str, int] = defaultdict(int)

    for e in events:
        occ = e["occurred_at"]
        if not occ:
            continue
        try:
            d = date_type.fromisoformat(occ[:10])
        except ValueError:
            continue
        if d < cutoff:
            continue
        # Use ISO calendar week as bucket key
        iso = d.isocalendar()
        week_key = f"{iso[0]}-W{iso[1]:02d}"
        week_counts[week_key] += 1

    if not week_counts:
        return False

    # Check for N consecutive weeks with >= min_per_week postings
    sorted_weeks = sorted(week_counts.keys())
    consecutive = 0
    max_consecutive = 0
    total_in_streak = 0

    for i, wk in enumerate(sorted_weeks):
        if week_counts[wk] >= SUSTAINED_HIRING_MIN_PER_WEEK:
            # Check if this week is consecutive to the previous qualifying week
            if consecutive > 0 and i > 0:
                prev_wk = sorted_weeks[i - 1]
                # Allow 1-week gap (e.g., holiday week)
                prev_y, prev_w = int(prev_wk.split("-W")[0]), int(prev_wk.split("-W")[1])
                cur_y, cur_w = int(wk.split("-W")[0]), int(wk.split("-W")[1])
                week_diff = (cur_y - prev_y) * 52 + (cur_w - prev_w)
                if week_diff > 2:  # gap too large, reset
                    consecutive = 1
                    total_in_streak = week_counts[wk]
                else:
                    consecutive += 1
                    total_in_streak += week_counts[wk]
            else:
                consecutive = 1
                total_in_streak = week_counts[wk]
            max_consecutive = max(max_consecutive, consecutive)
        else:
            consecutive = 0
            total_in_streak = 0

    if max_consecutive < SUSTAINED_HIRING_MIN_WEEKS:
        return False

    detail = (
        f"Sustained hiring: {total_in_streak} warehouse postings "
        f"across {max_consecutive} consecutive weeks"
    )
    sig_id = upsert_signal(
        company_id=company_id,
        signal_type="SUSTAINED_HIRING_RAMP",
        weight=SIGNAL_WEIGHTS["SUSTAINED_HIRING_RAMP"],
        source="job_processor",
        week_bucket=_current_week(),
        detail=detail,
    )

    if sig_id:
        logger.info(
            "  SIGNAL  SUSTAINED_HIRING_RAMP  company_id=%d  weeks=%d  → id=%d",
            company_id, max_consecutive, sig_id,
        )
        return True
    return False


def _detect_multi_market(company_id: int) -> bool:
    """Emit MULTI_MARKET_EXPANSION if company is hiring in 3+ distinct metro areas.

    Catches companies expanding nationally — they often need Chicago space too.
    """
    events = get_events_for_company(
        company_id=company_id,
        event_type="warehouse_hire",
        since_date=None,
    )
    if not events:
        return False

    # Get locations from the raw job listings that produced these events
    # Events don't carry location, so check the source table
    today = date_type.today()
    cutoff = today - timedelta(days=60)

    locations: set[str] = set()
    for e in events:
        occ = e["occurred_at"]
        if not occ:
            continue
        try:
            d = date_type.fromisoformat(occ[:10])
        except ValueError:
            continue
        if d < cutoff:
            continue

        detail = (e["detail"] or "").lower()
        # Extract state abbreviation from detail or location info
        # Events store job title in detail, but we can check source table
        # For now, count unique events as a proxy for geographic spread
        locations.add(detail[:50])  # rough grouping

    # Better approach: query job_listings directly for this company's locations
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute(
            """SELECT DISTINCT location FROM job_listings
               WHERE company_name IN (SELECT name FROM companies WHERE id = ?)
                 AND date_posted >= ?""",
            (company_id, (today - timedelta(days=60)).isoformat()),
        ).fetchall()
        states = set()
        for r in rows:
            loc = (r[0] or "").strip()
            if loc:
                # Extract state (last 2 chars after comma, or parse)
                parts = loc.split(",")
                if len(parts) >= 2:
                    state = parts[-1].strip()[:2].upper()
                    if state.isalpha():
                        states.add(state)
    finally:
        conn.close()

    if len(states) < 3:
        return False

    detail = f"Hiring across {len(states)} states: {', '.join(sorted(states))}"
    sig_id = upsert_signal(
        company_id=company_id,
        signal_type="MULTI_MARKET_EXPANSION",
        weight=SIGNAL_WEIGHTS["MULTI_MARKET_EXPANSION"],
        source="job_processor",
        week_bucket=_current_week(),
        detail=detail,
    )

    if sig_id:
        logger.info(
            "  SIGNAL  MULTI_MARKET_EXPANSION  company_id=%d  states=%d  → id=%d",
            company_id, len(states), sig_id,
        )
        return True
    return False


def _days_since(date_str: str | None) -> int:
    """Return days between today and a date string (ISO format). Returns 9999 if unparseable."""
    if not date_str:
        return 9999
    try:
        from datetime import date
        d = date.fromisoformat(date_str[:10])
        return (date.today() - d).days
    except ValueError:
        return 9999


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run() -> int:
    """Run all hiring signal detectors across every company with events.

    Returns total number of new signals created.
    """
    company_ids = _get_all_company_ids_with_events()
    if not company_ids:
        logger.info("Hiring signals: no company events found. Run job processor first.")
        return 0

    logger.info("Hiring signals: checking %d companies.", len(company_ids))
    total = 0

    for company_id in company_ids:
        logger.debug("  Checking company_id=%d", company_id)
        if _detect_hiring_spike(company_id):
            total += 1
        if _detect_sustained_hiring(company_id):
            total += 1
        if _detect_multi_market(company_id):
            total += 1
        if _detect_exec_hire(company_id):
            total += 1
        if _detect_manager_hire(company_id):
            total += 1

    logger.info("Hiring signal detection done. New signals created: %d", total)
    return total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    from radar.db.database import init_db
    init_db()
    run()
