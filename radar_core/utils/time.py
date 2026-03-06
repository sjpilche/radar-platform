"""radar_core/utils/time.py -- Time/date utility helpers."""

from datetime import datetime


def iso_week_bucket(dt: datetime | None = None) -> str:
    """Return ISO week bucket string like '2026-W10'."""
    dt = dt or datetime.now()
    return f"{dt.year}-W{dt.isocalendar()[1]:02d}"
