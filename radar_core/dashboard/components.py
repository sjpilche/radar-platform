"""
radar_core/dashboard/components.py -- Shared Streamlit UI components.

Reusable score bars, tier pills, and status badges for any radar app dashboard.
No domain-specific nouns (no warehouse, lease, submarket references).
"""


def tier_label(score: float, tiers: dict[str, int]) -> str:
    """Return the tier label for a given score.

    Args:
        score: Numeric score.
        tiers: Dict of {tier_name: min_score} sorted descending.

    Returns:
        Tier name string, or "Below Threshold".
    """
    for tier_name, min_score in sorted(tiers.items(), key=lambda x: -x[1]):
        if score >= min_score:
            return tier_name
    return "Below Threshold"


def score_bar_html(score: float, max_score: float = 100.0, color: str = "#f59e0b") -> str:
    """Return HTML for a horizontal score bar.

    Args:
        score: Current score.
        max_score: Maximum possible score for bar width calculation.
        color: Bar fill color.

    Returns:
        HTML string.
    """
    pct = min(100, max(0, (score / max_score) * 100))
    return (
        f'<div style="background:#1e293b;border-radius:4px;height:8px;width:100%">'
        f'<div style="background:{color};border-radius:4px;height:8px;width:{pct:.0f}%"></div>'
        f'</div>'
    )


def status_pill_html(status: str, color_map: dict[str, str] | None = None) -> str:
    """Return HTML for a colored status pill.

    Args:
        status: Status text.
        color_map: Optional {status: hex_color} mapping.

    Returns:
        HTML string.
    """
    defaults = {
        "new": "#3b82f6",
        "contacted": "#f59e0b",
        "qualified": "#22c55e",
        "disqualified": "#ef4444",
        "signed": "#10b981",
    }
    colors = color_map or defaults
    bg = colors.get(status, "#6b7280")
    return (
        f'<span style="background:{bg};color:#fff;padding:2px 8px;'
        f'border-radius:10px;font-size:11px;font-weight:600">{status}</span>'
    )
