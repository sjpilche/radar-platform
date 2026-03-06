"""
radar_core/signals/scoring.py -- Generic signal decay and scoring utilities.

These functions are domain-agnostic. They operate on signal weights, decay
windows, and timestamps -- no warehouse/finance/industry-specific logic.
"""

import math
import logging
from datetime import date, datetime

logger = logging.getLogger(__name__)


def exponential_decay(
    days_old: int | float,
    decay_window: int | float | None,
    floor: float = 0.1,
) -> float:
    """Compute exponential half-life decay factor.

    Args:
        days_old: How many days since the signal was created.
        decay_window: Total decay window in days. None = no decay (returns 1.0).
        floor: Minimum decay factor (signal never fully dies).

    Returns:
        Decay multiplier between `floor` and 1.0.
    """
    if decay_window is None or decay_window <= 0:
        return 1.0

    half_life = decay_window / 2.0
    factor = math.exp(-math.log(2) * days_old / half_life)
    return max(floor, factor)


def decay_factor(
    signal_type: str,
    created_at_str: str,
    decay_days_map: dict[str, int | None],
    floor: float = 0.1,
) -> float:
    """Compute decay factor for a specific signal using its type config.

    Args:
        signal_type: The signal type key.
        created_at_str: ISO datetime string of signal creation.
        decay_days_map: Map of signal_type -> decay_window_days (None = no decay).
        floor: Minimum decay factor.

    Returns:
        Decay multiplier.
    """
    decay_days = decay_days_map.get(signal_type)
    if decay_days is None:
        return 1.0

    try:
        created = datetime.fromisoformat(created_at_str[:19])
        days_old = (datetime.now() - created).days
    except (ValueError, TypeError):
        days_old = 0

    return exponential_decay(days_old, decay_days, floor)


def convergence_multiplier(
    distinct_types: int,
    step: float = 0.15,
    max_mult: float = 1.6,
) -> float:
    """Compute convergence multiplier rewarding diverse signal types.

    Args:
        distinct_types: Number of distinct signal types for an entity.
        step: Multiplier increase per additional type.
        max_mult: Maximum multiplier cap.

    Returns:
        Multiplier between 1.0 and max_mult.
    """
    if distinct_types <= 1:
        return 1.0
    return min(max_mult, 1.0 + step * (distinct_types - 1))


def freshness_days(last_signal_date: str | None) -> int | None:
    """Return the number of days since the most recent signal, or None."""
    if not last_signal_date:
        return None
    try:
        last = date.fromisoformat(last_signal_date[:10])
        return (date.today() - last).days
    except ValueError:
        return None


def apply_freshness_penalty(
    score: float,
    last_signal_date: str | None,
    penalty_days: int = 45,
    penalty_factor: float = 0.75,
) -> float:
    """Apply freshness penalty if last signal is older than threshold.

    Args:
        score: Current computed score.
        last_signal_date: ISO date string of most recent signal.
        penalty_days: Days threshold before penalty kicks in.
        penalty_factor: Multiplier applied when stale.

    Returns:
        Adjusted score.
    """
    days = freshness_days(last_signal_date)
    if days is not None and days > penalty_days:
        return score * penalty_factor
    return score
