"""
scoring/signal_optimizer.py -- Signal weight optimization from pilot results.

Analyzes actual pilot conversion data to recommend:
  - Weight increases for signals that convert
  - Weight reductions for signals that don't convert
  - Threshold adjustments for send_now qualification
  - ICP industry adjustments

Produces a proposed config diff with reasoning -- does NOT auto-modify weights.
Transparency and explainability are required.
"""

import json
import logging
import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, SIGNAL_WEIGHTS, LEAD_TIERS
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)


def _compute_signal_effectiveness(db_path) -> dict[str, dict]:
    """Compute per-signal effectiveness metrics from pilot data.

    Returns {signal_type: {sent, replied, meetings, effectiveness, ...}}.
    """
    with get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT
                s.signal_type,
                COUNT(DISTINCT p.id) as sent,
                SUM(CASE WHEN p.replied = 1 THEN 1 ELSE 0 END) as replied,
                SUM(CASE WHEN p.reply_type = 'positive' THEN 1 ELSE 0 END) as positive,
                SUM(CASE WHEN p.meeting_booked = 1 THEN 1 ELSE 0 END) as meetings
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN signals s ON s.account_id = l.account_id
            GROUP BY s.signal_type
        """).fetchall()

    result = {}
    for row in rows:
        sent = row["sent"]
        if sent == 0:
            continue
        # Effectiveness = weighted score per send
        eff = (row["meetings"] * 10 + row["positive"] * 5 + row["replied"] * 2) / sent
        result[row["signal_type"]] = {
            "sent": sent,
            "replied": row["replied"],
            "positive": row["positive"],
            "meetings": row["meetings"],
            "reply_rate": round(row["replied"] / sent * 100, 1),
            "meeting_rate": round(row["meetings"] / sent * 100, 1),
            "effectiveness": round(eff, 2),
        }
    return result


def _compute_pain_threshold_analysis(db_path) -> dict:
    """Analyze what pain score thresholds correlate with meetings."""
    with get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT l.notes, p.meeting_booked, p.replied, p.reply_type
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
        """).fetchall()

    meeting_pains = []
    positive_pains = []
    all_pains = []

    for row in rows:
        pain = 0.0
        if row["notes"]:
            try:
                notes = json.loads(row["notes"])
                pain = notes.get("data_cleanup_pain_score", 0.0)
            except (json.JSONDecodeError, TypeError):
                pass
        all_pains.append(pain)
        if row["meeting_booked"]:
            meeting_pains.append(pain)
        if row["reply_type"] == "positive":
            positive_pains.append(pain)

    avg_all = sum(all_pains) / len(all_pains) if all_pains else 0
    avg_meeting = sum(meeting_pains) / len(meeting_pains) if meeting_pains else 0
    avg_positive = sum(positive_pains) / len(positive_pains) if positive_pains else 0

    return {
        "avg_pain_all_sent": round(avg_all, 1),
        "avg_pain_meetings": round(avg_meeting, 1),
        "avg_pain_positive": round(avg_positive, 1),
        "total_sent": len(all_pains),
        "total_meetings": len(meeting_pains),
    }


def _compute_industry_performance(db_path) -> dict[str, dict]:
    """Compute conversion rates by industry."""
    with get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT
                COALESCE(a.industry, 'Unknown') as industry,
                COUNT(*) as sent,
                SUM(CASE WHEN p.replied = 1 THEN 1 ELSE 0 END) as replied,
                SUM(CASE WHEN p.meeting_booked = 1 THEN 1 ELSE 0 END) as meetings
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN accounts a ON a.id = l.account_id
            GROUP BY industry
        """).fetchall()

    result = {}
    for row in rows:
        sent = row["sent"]
        result[row["industry"]] = {
            "sent": sent,
            "replied": row["replied"],
            "meetings": row["meetings"],
            "reply_rate": round(row["replied"] / sent * 100, 1) if sent > 0 else 0.0,
            "meeting_rate": round(row["meetings"] / sent * 100, 1) if sent > 0 else 0.0,
        }
    return result


# ── Main optimizer ───────────────────────────────────────────────────────

def generate_recommendations(db_path=None, min_sample: int = 3) -> dict:
    """Generate signal weight and threshold recommendations.

    Args:
        db_path: Path to database. Defaults to config.DB_PATH.
        min_sample: Minimum number of sends for a signal before recommending changes.

    Returns a structured dict with:
        - weight_changes: list of {signal, current, recommended, change, reason}
        - threshold_changes: list of {parameter, current, recommended, reason}
        - industry_insights: list of {industry, performance, recommendation}
        - summary: human-readable summary text
        - confidence: "low" | "medium" | "high" based on sample size
    """
    db = db_path or DB_PATH

    # Check if we have enough data
    with get_connection(db) as conn:
        total_logs = conn.execute("SELECT COUNT(*) FROM pilot_log").fetchone()[0]

    if total_logs == 0:
        return {
            "weight_changes": [],
            "threshold_changes": [],
            "industry_insights": [],
            "summary": "No pilot data available. Run the pilot first.",
            "confidence": "low",
            "sample_size": 0,
        }

    effectiveness = _compute_signal_effectiveness(db)
    pain_analysis = _compute_pain_threshold_analysis(db)
    industry_perf = _compute_industry_performance(db)

    # Determine confidence level
    if total_logs >= 50:
        confidence = "high"
    elif total_logs >= 20:
        confidence = "medium"
    else:
        confidence = "low"

    # ── Signal weight recommendations ────────────────────────────────────

    weight_changes = []

    # Compute average effectiveness across all tested signals
    tested_effs = [s["effectiveness"] for s in effectiveness.values() if s["sent"] >= min_sample]
    avg_eff = sum(tested_effs) / len(tested_effs) if tested_effs else 0

    for sig_type, data in effectiveness.items():
        if data["sent"] < min_sample:
            continue

        current_weight = SIGNAL_WEIGHTS.get(sig_type)
        if current_weight is None:
            continue

        eff = data["effectiveness"]

        # Determine adjustment direction and magnitude
        if eff > avg_eff * 1.5 and data["meetings"] > 0:
            # Strong performer -- recommend increase
            boost = min(15, max(3, round((eff / max(avg_eff, 0.1) - 1) * 10)))
            recommended = min(50, current_weight + boost)
            reason = (
                f"High effectiveness ({eff:.1f} vs avg {avg_eff:.1f}). "
                f"{data['meetings']} meeting(s) from {data['sent']} sends "
                f"({data['meeting_rate']}% meeting rate)."
            )
            weight_changes.append({
                "signal": sig_type,
                "current": current_weight,
                "recommended": recommended,
                "change": recommended - current_weight,
                "reason": reason,
            })
        elif eff < avg_eff * 0.3 and data["meetings"] == 0:
            # Weak performer -- recommend decrease
            reduction = min(10, max(2, round((1 - eff / max(avg_eff, 0.1)) * 8)))
            recommended = max(5, current_weight - reduction)
            reason = (
                f"Low effectiveness ({eff:.1f} vs avg {avg_eff:.1f}). "
                f"0 meetings from {data['sent']} sends. "
                f"Reply rate: {data['reply_rate']}%."
            )
            weight_changes.append({
                "signal": sig_type,
                "current": current_weight,
                "recommended": recommended,
                "change": recommended - current_weight,
                "reason": reason,
            })
        elif data["replied"] > 0 and data["meetings"] == 0 and data["sent"] >= min_sample * 2:
            # Replies but no meetings -- flag for review, small reduction
            recommended = max(5, current_weight - 3)
            reason = (
                f"Generates replies ({data['reply_rate']}%) but 0 meetings from "
                f"{data['sent']} sends. May need outreach refinement rather than weight change."
            )
            weight_changes.append({
                "signal": sig_type,
                "current": current_weight,
                "recommended": recommended,
                "change": recommended - current_weight,
                "reason": reason,
            })

    weight_changes.sort(key=lambda x: abs(x["change"]), reverse=True)

    # ── Threshold recommendations ────────────────────────────────────────

    threshold_changes = []

    # Pain score threshold
    if pain_analysis["total_meetings"] > 0:
        if pain_analysis["avg_pain_meetings"] > pain_analysis["avg_pain_all_sent"] + 10:
            threshold_changes.append({
                "parameter": "send_now pain_score minimum",
                "current": "40 (implicit via plausibility score)",
                "recommended": f"{round(pain_analysis['avg_pain_meetings'] * 0.7):.0f}",
                "reason": (
                    f"Meetings average pain score {pain_analysis['avg_pain_meetings']:.0f} vs "
                    f"all sends {pain_analysis['avg_pain_all_sent']:.0f}. "
                    f"Higher pain scores correlate with conversions."
                ),
            })

    # Lead score threshold from actual meeting data
    with get_connection(db) as conn:
        meeting_scores = conn.execute("""
            SELECT l.score FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            WHERE p.meeting_booked = 1
        """).fetchall()
        all_scores = conn.execute("""
            SELECT l.score FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
        """).fetchall()

    if meeting_scores:
        avg_meeting_score = sum(r["score"] for r in meeting_scores) / len(meeting_scores)
        avg_all_score = sum(r["score"] for r in all_scores) / len(all_scores) if all_scores else 0

        current_hot = LEAD_TIERS.get("hot", 75)
        if avg_meeting_score > current_hot + 5:
            threshold_changes.append({
                "parameter": "hot tier threshold",
                "current": str(current_hot),
                "recommended": str(round(avg_meeting_score * 0.85)),
                "reason": (
                    f"Average score of meeting leads is {avg_meeting_score:.0f} "
                    f"(current hot threshold: {current_hot}). "
                    f"Consider raising to focus on higher-scoring leads."
                ),
            })
        elif avg_meeting_score < current_hot - 15:
            threshold_changes.append({
                "parameter": "hot tier threshold",
                "current": str(current_hot),
                "recommended": str(round(avg_meeting_score * 0.9)),
                "reason": (
                    f"Meetings coming from lower-scored leads (avg {avg_meeting_score:.0f}). "
                    f"Current hot threshold ({current_hot}) may be too restrictive."
                ),
            })

    # ── Industry insights ────────────────────────────────────────────────

    industry_insights = []
    for ind, perf in industry_perf.items():
        if perf["sent"] < min_sample:
            continue
        if perf["meetings"] > 0:
            industry_insights.append({
                "industry": ind,
                "sent": perf["sent"],
                "meetings": perf["meetings"],
                "meeting_rate": perf["meeting_rate"],
                "recommendation": "increase_icp" if perf["meeting_rate"] > 15 else "maintain",
                "reason": (
                    f"{perf['meetings']} meeting(s) from {perf['sent']} sends "
                    f"({perf['meeting_rate']}% meeting rate)."
                ),
            })
        elif perf["replied"] == 0 and perf["sent"] >= min_sample:
            industry_insights.append({
                "industry": ind,
                "sent": perf["sent"],
                "meetings": 0,
                "meeting_rate": 0.0,
                "recommendation": "decrease_icp",
                "reason": f"0 replies from {perf['sent']} sends. May not be a good ICP fit.",
            })

    industry_insights.sort(key=lambda x: x["meeting_rate"], reverse=True)

    # ── Summary ──────────────────────────────────────────────────────────

    summary_parts = [f"Analysis based on {total_logs} pilot log entries (confidence: {confidence})."]

    increases = [w for w in weight_changes if w["change"] > 0]
    decreases = [w for w in weight_changes if w["change"] < 0]

    if increases:
        top = increases[0]
        summary_parts.append(
            f"Strongest signal: {top['signal']} (recommend {top['current']} -> {top['recommended']})."
        )
    if decreases:
        bottom = decreases[0]
        summary_parts.append(
            f"Weakest signal: {bottom['signal']} (recommend {bottom['current']} -> {bottom['recommended']})."
        )
    if threshold_changes:
        summary_parts.append(f"{len(threshold_changes)} threshold adjustment(s) recommended.")

    return {
        "weight_changes": weight_changes,
        "threshold_changes": threshold_changes,
        "industry_insights": industry_insights,
        "summary": " ".join(summary_parts),
        "confidence": confidence,
        "sample_size": total_logs,
        "avg_effectiveness": round(avg_eff, 2),
        "pain_analysis": pain_analysis,
    }


def format_recommendations_text(recs: dict) -> str:
    """Format recommendations as human-readable text."""
    lines = []
    lines.append("=" * 60)
    lines.append("SIGNAL OPTIMIZATION RECOMMENDATIONS")
    lines.append("=" * 60)
    lines.append("")
    lines.append(recs["summary"])
    lines.append("")

    if recs["weight_changes"]:
        lines.append("--- Signal Weight Changes ---")
        for w in recs["weight_changes"]:
            direction = "+" if w["change"] > 0 else ""
            lines.append(f"  {w['signal']}: {w['current']} -> {w['recommended']} ({direction}{w['change']})")
            lines.append(f"    Reason: {w['reason']}")
        lines.append("")

    if recs["threshold_changes"]:
        lines.append("--- Threshold Changes ---")
        for t in recs["threshold_changes"]:
            lines.append(f"  {t['parameter']}: {t['current']} -> {t['recommended']}")
            lines.append(f"    Reason: {t['reason']}")
        lines.append("")

    if recs["industry_insights"]:
        lines.append("--- Industry Insights ---")
        for i in recs["industry_insights"]:
            lines.append(f"  {i['industry']}: {i['recommendation']} ({i['reason']})")
        lines.append("")

    return "\n".join(lines)
