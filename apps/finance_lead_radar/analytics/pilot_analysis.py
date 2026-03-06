"""
analytics/pilot_analysis.py -- Pilot results analysis engine.

Analyzes pilot_log data joined with signals, leads, contacts, and outreach
to produce transparent, explainable conversion metrics.

Covers:
  - Lead funnel (sent -> delivered -> replied -> positive -> meeting)
  - Conversion by signal type, signal combos, contact title, industry, pain bucket
  - Outreach template performance
  - Contact persona performance
  - Signal ranking by effectiveness
"""

import json
import logging
import sys
from collections import defaultdict
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)


# ── Funnel metrics ───────────────────────────────────────────────────────

def compute_funnel(db_path=None) -> dict:
    """Compute the overall lead funnel from pilot_log data.

    Returns dict with counts for each stage and stage-to-stage rates.
    """
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        total_sent = conn.execute("SELECT COUNT(*) FROM pilot_log").fetchone()[0]
        delivered = conn.execute("SELECT COUNT(*) FROM pilot_log WHERE delivered = 1").fetchone()[0]
        replied = conn.execute("SELECT COUNT(*) FROM pilot_log WHERE replied = 1").fetchone()[0]
        positive = conn.execute(
            "SELECT COUNT(*) FROM pilot_log WHERE reply_type = 'positive'"
        ).fetchone()[0]
        meetings = conn.execute(
            "SELECT COUNT(*) FROM pilot_log WHERE meeting_booked = 1"
        ).fetchone()[0]

    def _rate(num, denom):
        return round(num / denom * 100, 1) if denom > 0 else 0.0

    return {
        "sent": total_sent,
        "delivered": delivered,
        "replied": replied,
        "positive": positive,
        "meetings": meetings,
        "delivery_rate": _rate(delivered, total_sent),
        "reply_rate": _rate(replied, delivered),
        "positive_rate": _rate(positive, replied),
        "meeting_rate": _rate(meetings, total_sent),
        "reply_to_meeting_rate": _rate(meetings, replied),
    }


# ── Conversion by signal type ───────────────────────────────────────────

def conversion_by_signal(db_path=None) -> list[dict]:
    """Analyze conversion rates broken down by signal type.

    For each signal type, computes: leads generated, emails sent, reply rate,
    positive rate, meeting rate, and a weighted effectiveness score.

    Returns list of dicts sorted by effectiveness descending.
    """
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        # Get all pilot_log entries joined with lead signals
        rows = conn.execute("""
            SELECT
                p.id as log_id,
                p.lead_id,
                p.delivered,
                p.replied,
                p.reply_type,
                p.meeting_booked,
                s.signal_type,
                s.weight as signal_weight
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN signals s ON s.account_id = l.account_id
        """).fetchall()

        # Count total leads per signal type
        signal_lead_counts = {}
        for row in conn.execute("""
            SELECT s.signal_type, COUNT(DISTINCT l.id) as lead_count
            FROM signals s
            JOIN leads l ON l.account_id = s.account_id
            WHERE l.score > 0
            GROUP BY s.signal_type
        """).fetchall():
            signal_lead_counts[row["signal_type"]] = row["lead_count"]

    # Aggregate by signal type
    stats = defaultdict(lambda: {
        "leads_generated": 0, "sent": 0, "delivered": 0,
        "replied": 0, "positive": 0, "meetings": 0,
    })

    # Track unique log_ids per signal to avoid double-counting
    seen = defaultdict(set)
    for row in rows:
        sig = row["signal_type"]
        lid = row["log_id"]
        if lid in seen[sig]:
            continue
        seen[sig].add(lid)

        stats[sig]["sent"] += 1
        if row["delivered"]:
            stats[sig]["delivered"] += 1
        if row["replied"]:
            stats[sig]["replied"] += 1
        if row["reply_type"] == "positive":
            stats[sig]["positive"] += 1
        if row["meeting_booked"]:
            stats[sig]["meetings"] += 1

    # Build result with rates
    result = []
    for sig, s in stats.items():
        s["leads_generated"] = signal_lead_counts.get(sig, 0)
        sent = s["sent"]
        delivered = s["delivered"]
        replied = s["replied"]

        reply_rate = round(replied / delivered * 100, 1) if delivered > 0 else 0.0
        meeting_rate = round(s["meetings"] / sent * 100, 1) if sent > 0 else 0.0
        positive_rate = round(s["positive"] / replied * 100, 1) if replied > 0 else 0.0

        # Weighted effectiveness: meetings * 10 + positive * 5 + replied * 2
        # Normalized per send to reward efficiency
        effectiveness = 0.0
        if sent > 0:
            effectiveness = round(
                (s["meetings"] * 10 + s["positive"] * 5 + s["replied"] * 2) / sent, 2
            )

        result.append({
            "signal_type": sig,
            "leads_generated": s["leads_generated"],
            "sent": sent,
            "delivered": delivered,
            "replied": replied,
            "positive": s["positive"],
            "meetings": s["meetings"],
            "reply_rate": reply_rate,
            "positive_rate": positive_rate,
            "meeting_rate": meeting_rate,
            "effectiveness": effectiveness,
        })

    result.sort(key=lambda x: x["effectiveness"], reverse=True)
    return result


# ── Signal combination analysis ──────────────────────────────────────────

def conversion_by_signal_combo(db_path=None) -> list[dict]:
    """Analyze conversion for leads that have multiple signal types.

    Finds signal pairs that appear together on leads in the pilot_log
    and computes combined conversion rates.
    """
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        # Get pilot_log leads with their signal sets
        pilot_leads = conn.execute("""
            SELECT DISTINCT p.lead_id, p.delivered, p.replied, p.reply_type, p.meeting_booked
            FROM pilot_log p
        """).fetchall()

        lead_signals = {}
        for row in conn.execute("""
            SELECT l.id as lead_id, s.signal_type
            FROM leads l
            JOIN signals s ON s.account_id = l.account_id
            JOIN pilot_log p ON p.lead_id = l.id
            GROUP BY l.id, s.signal_type
        """).fetchall():
            lead_signals.setdefault(row["lead_id"], set()).add(row["signal_type"])

    # Build combos (pairs only)
    combo_stats = defaultdict(lambda: {"sent": 0, "replied": 0, "positive": 0, "meetings": 0})

    for lead in pilot_leads:
        sigs = lead_signals.get(lead["lead_id"], set())
        if len(sigs) < 2:
            continue
        sorted_sigs = sorted(sigs)
        for i in range(len(sorted_sigs)):
            for j in range(i + 1, len(sorted_sigs)):
                combo = f"{sorted_sigs[i]} + {sorted_sigs[j]}"
                combo_stats[combo]["sent"] += 1
                if lead["replied"]:
                    combo_stats[combo]["replied"] += 1
                if lead["reply_type"] == "positive":
                    combo_stats[combo]["positive"] += 1
                if lead["meeting_booked"]:
                    combo_stats[combo]["meetings"] += 1

    result = []
    for combo, s in combo_stats.items():
        if s["sent"] < 1:
            continue
        result.append({
            "combo": combo,
            "sent": s["sent"],
            "replied": s["replied"],
            "reply_rate": round(s["replied"] / s["sent"] * 100, 1) if s["sent"] > 0 else 0.0,
            "meetings": s["meetings"],
            "meeting_rate": round(s["meetings"] / s["sent"] * 100, 1) if s["sent"] > 0 else 0.0,
        })

    result.sort(key=lambda x: x["meeting_rate"], reverse=True)
    return result


# ── Outreach template performance ────────────────────────────────────────

def outreach_template_performance(db_path=None) -> list[dict]:
    """Analyze performance by outreach template/signal type used.

    Joins pilot_log with outreach.notes JSON to extract which template
    (signal_type) was used, then computes conversion rates.
    """
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        rows = conn.execute("""
            SELECT
                p.delivered, p.replied, p.reply_type, p.meeting_booked,
                o.notes as outreach_notes
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN contacts c ON c.account_id = l.account_id
            JOIN outreach o ON o.contact_id = c.id
        """).fetchall()

    stats = defaultdict(lambda: {"sent": 0, "delivered": 0, "replied": 0, "positive": 0, "meetings": 0})

    for row in rows:
        template_key = "_DEFAULT"
        if row["outreach_notes"]:
            try:
                notes = json.loads(row["outreach_notes"])
                template_key = notes.get("signal_type", "_DEFAULT")
            except (json.JSONDecodeError, TypeError):
                pass

        stats[template_key]["sent"] += 1
        if row["delivered"]:
            stats[template_key]["delivered"] += 1
        if row["replied"]:
            stats[template_key]["replied"] += 1
        if row["reply_type"] == "positive":
            stats[template_key]["positive"] += 1
        if row["meeting_booked"]:
            stats[template_key]["meetings"] += 1

    result = []
    for tmpl, s in stats.items():
        sent = s["sent"]
        delivered = s["delivered"]
        result.append({
            "template": tmpl,
            "sent": sent,
            "delivered": delivered,
            "replied": s["replied"],
            "reply_rate": round(s["replied"] / delivered * 100, 1) if delivered > 0 else 0.0,
            "positive": s["positive"],
            "meetings": s["meetings"],
            "meeting_rate": round(s["meetings"] / sent * 100, 1) if sent > 0 else 0.0,
        })

    result.sort(key=lambda x: x["reply_rate"], reverse=True)
    return result


# ── Contact persona performance ──────────────────────────────────────────

def persona_performance(db_path=None) -> list[dict]:
    """Analyze response rates by contact title/persona.

    Groups contacts by normalized title bucket and computes conversion.
    """
    db = db_path or DB_PATH

    # Title normalization buckets
    title_buckets = [
        ("CFO", ["cfo", "chief financial officer"]),
        ("Controller", ["controller", "comptroller"]),
        ("VP Finance", ["vp finance", "vice president finance", "vp of finance"]),
        ("Director Finance", ["director of finance", "finance director", "head of finance"]),
        ("VP/Dir Accounting", ["vp accounting", "director of accounting"]),
        ("CEO/Owner", ["ceo", "chief executive officer", "owner", "partner", "principal"]),
        ("COO", ["coo", "chief operating officer"]),
        ("CTO/IT", ["cto", "chief technology officer", "director of it", "vp it",
                     "vp data", "director of data", "head of data"]),
        ("Treasurer", ["treasurer"]),
    ]

    def _bucket_title(title: str | None) -> str:
        if not title:
            return "Unknown"
        t = title.lower()
        for bucket_name, keywords in title_buckets:
            if any(kw in t for kw in keywords):
                return bucket_name
        return "Other"

    with get_connection(db) as conn:
        rows = conn.execute("""
            SELECT
                p.persona_contacted,
                p.delivered, p.replied, p.reply_type, p.meeting_booked
            FROM pilot_log p
        """).fetchall()

    stats = defaultdict(lambda: {"sent": 0, "delivered": 0, "replied": 0, "positive": 0, "meetings": 0})

    for row in rows:
        bucket = _bucket_title(row["persona_contacted"])
        stats[bucket]["sent"] += 1
        if row["delivered"]:
            stats[bucket]["delivered"] += 1
        if row["replied"]:
            stats[bucket]["replied"] += 1
        if row["reply_type"] == "positive":
            stats[bucket]["positive"] += 1
        if row["meeting_booked"]:
            stats[bucket]["meetings"] += 1

    result = []
    for persona, s in stats.items():
        sent = s["sent"]
        delivered = s["delivered"]
        result.append({
            "persona": persona,
            "sent": sent,
            "delivered": delivered,
            "replied": s["replied"],
            "reply_rate": round(s["replied"] / delivered * 100, 1) if delivered > 0 else 0.0,
            "meetings": s["meetings"],
            "meeting_rate": round(s["meetings"] / sent * 100, 1) if sent > 0 else 0.0,
        })

    result.sort(key=lambda x: x["meeting_rate"], reverse=True)
    return result


# ── Conversion by industry ───────────────────────────────────────────────

def conversion_by_industry(db_path=None) -> list[dict]:
    """Conversion rates broken down by company industry."""
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        rows = conn.execute("""
            SELECT
                COALESCE(a.industry, 'Unknown') as industry,
                p.delivered, p.replied, p.reply_type, p.meeting_booked
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN accounts a ON a.id = l.account_id
        """).fetchall()

    stats = defaultdict(lambda: {"sent": 0, "delivered": 0, "replied": 0, "positive": 0, "meetings": 0})
    for row in rows:
        ind = row["industry"]
        stats[ind]["sent"] += 1
        if row["delivered"]:
            stats[ind]["delivered"] += 1
        if row["replied"]:
            stats[ind]["replied"] += 1
        if row["reply_type"] == "positive":
            stats[ind]["positive"] += 1
        if row["meeting_booked"]:
            stats[ind]["meetings"] += 1

    result = []
    for ind, s in stats.items():
        sent = s["sent"]
        result.append({
            "industry": ind,
            "sent": sent,
            "replied": s["replied"],
            "reply_rate": round(s["replied"] / sent * 100, 1) if sent > 0 else 0.0,
            "meetings": s["meetings"],
            "meeting_rate": round(s["meetings"] / sent * 100, 1) if sent > 0 else 0.0,
        })

    result.sort(key=lambda x: x["meeting_rate"], reverse=True)
    return result


# ── Conversion by pain score bucket ──────────────────────────────────────

def conversion_by_pain_bucket(db_path=None) -> list[dict]:
    """Conversion rates by pain score ranges (0-20, 20-40, 40-60, 60-80, 80-100)."""
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        rows = conn.execute("""
            SELECT
                l.notes,
                p.delivered, p.replied, p.reply_type, p.meeting_booked
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
        """).fetchall()

    buckets = {"0-20": {}, "20-40": {}, "40-60": {}, "60-80": {}, "80-100": {}}
    for b in buckets:
        buckets[b] = {"sent": 0, "delivered": 0, "replied": 0, "positive": 0, "meetings": 0}

    for row in rows:
        pain = 0.0
        if row["notes"]:
            try:
                notes = json.loads(row["notes"])
                pain = notes.get("data_cleanup_pain_score", 0.0)
            except (json.JSONDecodeError, TypeError):
                pass

        if pain >= 80:
            bucket = "80-100"
        elif pain >= 60:
            bucket = "60-80"
        elif pain >= 40:
            bucket = "40-60"
        elif pain >= 20:
            bucket = "20-40"
        else:
            bucket = "0-20"

        buckets[bucket]["sent"] += 1
        if row["delivered"]:
            buckets[bucket]["delivered"] += 1
        if row["replied"]:
            buckets[bucket]["replied"] += 1
        if row["reply_type"] == "positive":
            buckets[bucket]["positive"] += 1
        if row["meeting_booked"]:
            buckets[bucket]["meetings"] += 1

    result = []
    for bucket_name in ["0-20", "20-40", "40-60", "60-80", "80-100"]:
        s = buckets[bucket_name]
        sent = s["sent"]
        result.append({
            "pain_bucket": bucket_name,
            "sent": sent,
            "replied": s["replied"],
            "reply_rate": round(s["replied"] / sent * 100, 1) if sent > 0 else 0.0,
            "meetings": s["meetings"],
            "meeting_rate": round(s["meetings"] / sent * 100, 1) if sent > 0 else 0.0,
        })

    return result


# ── Signal classification (top/worst/reply-only) ────────────────────────

def classify_signals(db_path=None) -> dict:
    """Classify signals into performance tiers.

    Returns dict with:
      - top_performers: signals with meetings
      - reply_only: signals with replies but no meetings
      - non_converters: signals sent but no replies
      - never_tested: signals in DB but never sent via pilot
    """
    db = db_path or DB_PATH
    signal_data = conversion_by_signal(db)

    with get_connection(db) as conn:
        all_signal_types = {r["signal_type"] for r in conn.execute(
            "SELECT DISTINCT signal_type FROM signals"
        ).fetchall()}

    tested = {s["signal_type"] for s in signal_data}

    top_performers = [s for s in signal_data if s["meetings"] > 0]
    reply_only = [s for s in signal_data if s["replied"] > 0 and s["meetings"] == 0]
    non_converters = [s for s in signal_data if s["replied"] == 0 and s["sent"] > 0]
    never_tested = sorted(all_signal_types - tested)

    return {
        "top_performers": top_performers,
        "reply_only": reply_only,
        "non_converters": non_converters,
        "never_tested": never_tested,
    }


# ── Top converting leads ────────────────────────────────────────────────

def top_converting_leads(db_path=None, limit: int = 10) -> list[dict]:
    """Return leads that produced the best pilot results."""
    db = db_path or DB_PATH
    with get_connection(db) as conn:
        rows = conn.execute("""
            SELECT
                a.name as company, a.industry,
                l.score, l.notes,
                p.channel, p.reply_type, p.meeting_booked,
                p.persona_contacted, p.date_sent
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN accounts a ON a.id = l.account_id
            WHERE p.meeting_booked = 1 OR p.reply_type = 'positive'
            ORDER BY p.meeting_booked DESC, l.score DESC
            LIMIT ?
        """, (limit,)).fetchall()

    result = []
    for row in rows:
        pain = 0.0
        if row["notes"]:
            try:
                notes = json.loads(row["notes"])
                pain = notes.get("data_cleanup_pain_score", 0.0)
            except (json.JSONDecodeError, TypeError):
                pass

        result.append({
            "company": row["company"],
            "industry": row["industry"] or "",
            "lead_score": row["score"],
            "pain_score": pain,
            "channel": row["channel"],
            "persona": row["persona_contacted"] or "",
            "reply_type": row["reply_type"] or "",
            "meeting_booked": bool(row["meeting_booked"]),
            "date_sent": row["date_sent"] or "",
        })

    return result


# ── Full analysis report ─────────────────────────────────────────────────

def generate_full_analysis(db_path=None) -> dict:
    """Generate the complete pilot analysis report.

    Returns a structured dict containing all analysis sections.
    """
    db = db_path or DB_PATH
    return {
        "funnel": compute_funnel(db),
        "by_signal": conversion_by_signal(db),
        "by_signal_combo": conversion_by_signal_combo(db),
        "by_template": outreach_template_performance(db),
        "by_persona": persona_performance(db),
        "by_industry": conversion_by_industry(db),
        "by_pain_bucket": conversion_by_pain_bucket(db),
        "signal_classification": classify_signals(db),
        "top_converting_leads": top_converting_leads(db),
    }
