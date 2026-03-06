"""
radar/signals/surge_detector.py -- HIRING_SURGE detection engine.

Reads job_posting_daily rollups and computes velocity-based surge metrics:
  - V7 / V14 / V30 (rolling window volumes)
  - Velocity (week-over-week delta)
  - Acceleration (delta of velocity)
  - MoM ratio (30-day current vs prior 30-day)
  - Z-score (current weekly avg vs 90-day baseline)

Fires HIRING_SURGE signal when MoM >= 30% OR z-score >= 2.0 (with min volume).
"""

import logging
import math
from datetime import date, timedelta

from radar.config import (
    SIGNAL_WEIGHTS,
    SURGE_BASELINE_DAYS,
    SURGE_MIN_POSTINGS_V30,
    SURGE_MOM_THRESHOLD,
    SURGE_ZSCORE_THRESHOLD,
)
from radar.db.database import (
    get_all_company_ids_with_rollups,
    get_connection,
    get_daily_rollups,
    upsert_signal,
)

logger = logging.getLogger(__name__)


def _v_window(rows: list, days: int, ref_date: date) -> int:
    """Sum posting counts within the last N days from ref_date (inclusive)."""
    cutoff = ref_date - timedelta(days=days - 1)
    return sum(
        r["count"] for r in rows
        if cutoff <= date.fromisoformat(str(r["post_date"])[:10]) <= ref_date
    )


def _mom_ratio(rows: list, ref_date: date) -> float | None:
    """Month-over-month ratio: V30_current / V30_prior - 1.

    Returns None if prior period has 0 postings.
    """
    v30_current = _v_window(rows, 30, ref_date)
    prior_end = ref_date - timedelta(days=30)
    v30_prior = _v_window(rows, 30, prior_end)

    if v30_prior == 0:
        return None
    return (v30_current / v30_prior) - 1.0


def _zscore(rows: list, ref_date: date, baseline_days: int) -> float | None:
    """Z-score of current weekly average vs baseline weekly average.

    Returns None if insufficient baseline data (< 4 weeks).
    """
    # Current week average (last 7 days)
    current_weekly = _v_window(rows, 7, ref_date)

    # Baseline: weekly averages over baseline_days (excluding the current week)
    baseline_end = ref_date - timedelta(days=7)
    baseline_start = ref_date - timedelta(days=baseline_days)

    weekly_totals = []
    week_start = baseline_start
    while week_start <= baseline_end:
        week_end = week_start + timedelta(days=6)
        if week_end > baseline_end:
            break
        total = sum(
            r["count"] for r in rows
            if week_start <= date.fromisoformat(str(r["post_date"])[:10]) <= week_end
        )
        weekly_totals.append(total)
        week_start += timedelta(days=7)

    if len(weekly_totals) < 4:
        return None

    mean = sum(weekly_totals) / len(weekly_totals)
    variance = sum((w - mean) ** 2 for w in weekly_totals) / len(weekly_totals)
    std = math.sqrt(variance) if variance > 0 else 0

    if std == 0:
        # All weeks identical; if current differs at all it's notable
        return float("inf") if current_weekly > mean else 0.0

    return (current_weekly - mean) / std


def _compute_surge_metrics(company_id: int, ref_date: date | None = None) -> dict | None:
    """Compute surge metrics for a company from daily rollups.

    Returns dict with keys: v7, v14, v30, velocity, acceleration,
    mom_ratio, zscore, baseline_weekly. Or None if insufficient data.
    """
    if ref_date is None:
        ref_date = date.today()

    rows = get_daily_rollups(company_id, lookback_days=SURGE_BASELINE_DAYS + 30)
    if not rows:
        return None

    v7 = _v_window(rows, 7, ref_date)
    v14 = _v_window(rows, 14, ref_date)
    v30 = _v_window(rows, 30, ref_date)

    # Velocity: this week minus prior week
    prior_week_end = ref_date - timedelta(days=7)
    v7_prior = _v_window(rows, 7, prior_week_end)
    velocity = v7 - v7_prior

    # Acceleration: velocity delta
    v7_2wk_ago = _v_window(rows, 7, ref_date - timedelta(days=14))
    vel_prior = v7_prior - v7_2wk_ago
    acceleration = velocity - vel_prior

    mom = _mom_ratio(rows, ref_date)
    z = _zscore(rows, ref_date, SURGE_BASELINE_DAYS)

    # Baseline weekly average
    baseline_end = ref_date - timedelta(days=7)
    baseline_start = ref_date - timedelta(days=SURGE_BASELINE_DAYS)
    baseline_days_count = (baseline_end - baseline_start).days
    baseline_total = sum(
        r["count"] for r in rows
        if baseline_start <= date.fromisoformat(str(r["post_date"])[:10]) <= baseline_end
    )
    baseline_weeks = max(1, baseline_days_count / 7)
    baseline_weekly = baseline_total / baseline_weeks

    return {
        "v7": v7,
        "v14": v14,
        "v30": v30,
        "velocity": velocity,
        "acceleration": acceleration,
        "mom_ratio": mom,
        "zscore": z,
        "baseline_weekly": round(baseline_weekly, 1),
    }


def _is_surge(metrics: dict) -> bool:
    """Check if metrics meet surge trigger conditions."""
    v30 = metrics["v30"]
    if v30 < SURGE_MIN_POSTINGS_V30:
        return False

    mom = metrics.get("mom_ratio")
    z = metrics.get("zscore")

    if mom is not None and mom >= SURGE_MOM_THRESHOLD:
        return True
    if z is not None and z >= SURGE_ZSCORE_THRESHOLD:
        return True

    return False


def _format_detail(metrics: dict) -> str:
    """Build human-readable detail string for the signal."""
    parts = [f"V30={metrics['v30']}"]
    if metrics.get("mom_ratio") is not None:
        parts.append(f"MoM={metrics['mom_ratio']:+.0%}")
    if metrics.get("zscore") is not None:
        parts.append(f"z={metrics['zscore']:.1f}")
    parts.append(f"vel={metrics['velocity']:+d}/wk")
    return "HIRING_SURGE: " + ", ".join(parts)


def run() -> int:
    """Detect HIRING_SURGE for all companies with rollup data.

    Returns count of new signals created.
    """
    company_ids = get_all_company_ids_with_rollups()
    if not company_ids:
        logger.info("Surge detector: no rollup data found.")
        return 0

    today = date.today()
    fired = 0

    for cid in company_ids:
        metrics = _compute_surge_metrics(cid, ref_date=today)
        if metrics is None:
            continue

        if _is_surge(metrics):
            detail = _format_detail(metrics)
            sig_id = upsert_signal(
                company_id=cid,
                signal_type="HIRING_SURGE",
                weight=SIGNAL_WEIGHTS["HIRING_SURGE"],
                source="surge_detector",
                detail=detail,
            )
            if sig_id is not None:
                fired += 1
                logger.info("  HIRING_SURGE for company_id=%d: %s", cid, detail)

    logger.info("Surge detector: %d of %d companies triggered", fired, len(company_ids))
    return fired
