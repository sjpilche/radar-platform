"""
radar/analysis/submarket_scorer.py

Scores and ranks submarkets by overall activity level for heat map display.
Produces data suitable for color-coded submarket comparison tables.
"""

from radar.analysis.market_analyzer import SubmarketRanking


def score_to_heat_color(score: float, max_score: float) -> str:
    """Map an activity score to a hex color for heat map display.

    Returns color from cool (low activity) to hot (high activity):
      Blue -> Green -> Yellow -> Orange -> Red
    """
    if max_score <= 0:
        return "#444444"

    ratio = min(1.0, score / max_score)

    if ratio < 0.2:
        return "#1a5276"  # cool blue
    elif ratio < 0.4:
        return "#27ae60"  # green
    elif ratio < 0.6:
        return "#f1c40f"  # yellow
    elif ratio < 0.8:
        return "#e67e22"  # orange
    else:
        return "#e74c3c"  # red


def score_to_label(score: float, max_score: float) -> str:
    """Map activity score to a human-readable label."""
    if max_score <= 0:
        return "No Data"
    ratio = score / max_score
    if ratio >= 0.8:
        return "Very Active"
    elif ratio >= 0.6:
        return "Active"
    elif ratio >= 0.4:
        return "Moderate"
    elif ratio >= 0.2:
        return "Low"
    else:
        return "Minimal"


def rank_submarkets(rankings: list[SubmarketRanking]) -> list[dict]:
    """Convert SubmarketRanking objects into display-ready dicts with colors.

    Returns list of dicts with keys:
        submarket, region, activity_score, heat_color, heat_label,
        vacancy_rate_pct, asking_rent_psf, signal_count, pipeline_sf,
        lease_expiry_count
    """
    if not rankings:
        return []

    max_score = max(r.activity_score for r in rankings) if rankings else 1.0
    max_score = max(max_score, 1.0)  # avoid division by zero

    result = []
    for r in rankings:
        result.append({
            "submarket": r.submarket,
            "region": r.region,
            "activity_score": round(r.activity_score, 1),
            "heat_color": score_to_heat_color(r.activity_score, max_score),
            "heat_label": score_to_label(r.activity_score, max_score),
            "vacancy_rate_pct": r.vacancy_rate_pct,
            "asking_rent_psf": r.asking_rent_psf,
            "signal_count": r.signal_count,
            "pipeline_sf": r.pipeline_sf,
            "lease_expiry_count": r.lease_expiry_count,
        })

    return result
