"""
pages/3_Daily_Lead_Report.py -- Daily outreach-ready lead report.

Shows today's top leads ranked by data_cleanup_pain_score, with contact info,
outreach message preview, and CSV/HTML export.
"""

import csv
import io
import json
import sys
from datetime import date, datetime
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import streamlit as st
from config import DB_PATH, CLEANUP_SIGNAL_TYPES
from radar_core.db.database import get_connection

from dashboard.app import (
    OPS_CENTER_CSS,
    TIER_CONFIG,
    tier_label,
    tier_color,
    score_bar_html,
    status_badge_html,
    init_db,
)


def _get_outreach_leads():
    """Get leads that are outreach-ready: scored, with contacts and pain scores."""
    with get_connection(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT
                a.name, a.industry, a.domain, a.hq_city, a.hq_state,
                l.score, l.signal_count, l.last_signal_date, l.status,
                l.icp_multiplier, l.intent_summary, l.confidence_tier, l.notes,
                c.full_name as contact_name, c.title as contact_title,
                c.email as contact_email, c.linkedin_url as contact_linkedin,
                c.confidence as contact_confidence,
                o.notes as outreach_notes, o.status as outreach_status
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            LEFT JOIN contacts c ON c.account_id = l.account_id
            LEFT JOIN outreach o ON o.contact_id = c.id
            WHERE l.score > 0
            ORDER BY l.score DESC
        """).fetchall()
    return rows


def _parse_pain_score(notes_json: str | None) -> tuple[float, list[str]]:
    """Extract pain score and cleanup signals from leads.notes JSON."""
    if not notes_json:
        return 0.0, []
    try:
        data = json.loads(notes_json)
        return data.get("data_cleanup_pain_score", 0.0), data.get("cleanup_signals", [])
    except (json.JSONDecodeError, TypeError):
        return 0.0, []


def _parse_outreach(notes_json: str | None) -> dict:
    """Parse outreach notes JSON."""
    if not notes_json:
        return {}
    try:
        return json.loads(notes_json)
    except (json.JSONDecodeError, TypeError):
        return {}


def _pain_bar_html(score: float) -> str:
    """Render a pain score bar (0-100)."""
    if score >= 70:
        color = "#ef4444"
    elif score >= 40:
        color = "#f59e0b"
    elif score > 0:
        color = "#06b6d4"
    else:
        color = "#334155"
    pct = min(100, round(score))
    return (
        f'<div style="display:flex;align-items:center;gap:8px;">'
        f'  <span style="font-weight:800;font-size:16px;color:{color};min-width:36px;">{score:.0f}</span>'
        f'  <div style="flex:1;height:6px;background:#1e293b;border-radius:3px;overflow:hidden;">'
        f'    <div style="width:{pct}%;height:100%;background:{color};border-radius:3px;"></div>'
        f'  </div>'
        f'</div>'
    )


def _build_daily_csv(leads: list) -> str:
    """Build CSV export of daily outreach leads."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Company", "Industry", "Domain", "City", "State",
        "Lead Score", "Pain Score", "Confidence", "Signals",
        "Contact Name", "Contact Title", "Contact Email", "LinkedIn",
        "Outreach Subject", "Outreach Status", "Intent Summary",
    ])
    for lead in leads:
        pain, sigs = _parse_pain_score(lead["notes"])
        outreach = _parse_outreach(lead["outreach_notes"])
        writer.writerow([
            lead["name"], lead["industry"] or "", lead["domain"] or "",
            lead["hq_city"] or "", lead["hq_state"] or "",
            f"{lead['score']:.1f}", f"{pain:.0f}",
            lead["confidence_tier"] or "",
            ", ".join(sigs),
            lead["contact_name"] or "", lead["contact_title"] or "",
            lead["contact_email"] or "", lead["contact_linkedin"] or "",
            outreach.get("subject", ""), lead["outreach_status"] or "",
            lead["intent_summary"] or "",
        ])
    return buf.getvalue()


def main():
    st.set_page_config(page_title="Daily Lead Report", page_icon="📋", layout="wide")
    st.markdown(OPS_CENTER_CSS, unsafe_allow_html=True)
    init_db()

    st.markdown(
        '<div class="hero-section">'
        '<h1 class="hero-title">Daily Lead Report</h1>'
        f'<p class="hero-sub">Outreach-ready leads for {date.today().isoformat()}</p>'
        '</div>',
        unsafe_allow_html=True,
    )

    leads = _get_outreach_leads()
    if not leads:
        st.info("No leads available. Run the pipeline first.")
        return

    # Deduplicate by company (take first contact per company)
    seen = set()
    unique_leads = []
    for lead in leads:
        if lead["name"] not in seen:
            seen.add(lead["name"])
            unique_leads.append(lead)

    # Sidebar filters
    with st.sidebar:
        st.markdown("### Filters")
        min_pain = st.slider("Min Pain Score", 0, 100, 0, 5)
        min_score = st.slider("Min Lead Score", 0, 100, 15, 5)
        has_contact = st.checkbox("Has contact info", value=False)
        has_email = st.checkbox("Has email", value=False)
        confidence_filter = st.multiselect(
            "Confidence tier",
            ["confirmed", "strong", "emerging", "speculative"],
            default=[],
        )

    # Apply filters
    filtered = []
    for lead in unique_leads:
        pain, _ = _parse_pain_score(lead["notes"])
        if pain < min_pain:
            continue
        if lead["score"] < min_score:
            continue
        if has_contact and not lead["contact_name"]:
            continue
        if has_email and not lead["contact_email"]:
            continue
        if confidence_filter and lead["confidence_tier"] not in confidence_filter:
            continue
        filtered.append(lead)

    # Stats strip
    total = len(filtered)
    with_contacts = sum(1 for l in filtered if l["contact_name"])
    with_emails = sum(1 for l in filtered if l["contact_email"])
    with_outreach = sum(1 for l in filtered if l["outreach_notes"])
    avg_pain = sum(_parse_pain_score(l["notes"])[0] for l in filtered) / max(total, 1)

    cols = st.columns(5)
    stat_data = [
        ("Total Leads", total, "#FF6200"),
        ("With Contacts", with_contacts, "#3b82f6"),
        ("With Emails", with_emails, "#10b981"),
        ("Outreach Ready", with_outreach, "#f59e0b"),
        ("Avg Pain Score", f"{avg_pain:.0f}", "#ef4444"),
    ]
    for col, (label, val, color) in zip(cols, stat_data):
        col.markdown(
            f'<div class="stat-card">'
            f'  <div class="stat-value" style="color:{color};">{val}</div>'
            f'  <div class="stat-label">{label}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    # CSV export
    csv_data = _build_daily_csv(filtered)
    st.download_button(
        "Export CSV",
        csv_data,
        file_name=f"daily_leads_{date.today().isoformat()}.csv",
        mime="text/csv",
    )

    st.markdown("---")

    # Lead cards
    for lead in filtered:
        pain, cleanup_sigs = _parse_pain_score(lead["notes"])
        outreach = _parse_outreach(lead["outreach_notes"])
        tier = tier_label(lead["score"])
        tc = tier_color(lead["score"])

        # Pain color
        if pain >= 70:
            pain_color = "#ef4444"
        elif pain >= 40:
            pain_color = "#f59e0b"
        elif pain > 0:
            pain_color = "#06b6d4"
        else:
            pain_color = "#475569"

        # Cleanup signal pills
        sig_pills = ""
        for sig in cleanup_sigs:
            sig_pills += f'<span style="display:inline-block;margin:2px 4px;padding:2px 8px;border-radius:10px;background:#1e293b;color:#94a3b8;font-size:11px;border:1px solid #334155;">{sig.replace("_"," ")}</span>'

        # Contact info
        contact_html = ""
        if lead["contact_name"]:
            email_str = lead["contact_email"] or "no email"
            conf_color = {"high": "#10b981", "medium": "#f59e0b", "low": "#ef4444"}.get(lead["contact_confidence"] or "", "#64748b")
            contact_html = (
                f'<div style="margin-top:8px;padding:8px 12px;background:#0f172a;border-radius:6px;border:1px solid #1e293b;">'
                f'  <span style="font-weight:700;color:#e2e8f0;">{lead["contact_name"]}</span>'
                f'  <span style="color:#64748b;margin-left:8px;">{lead["contact_title"] or ""}</span>'
                f'  <span style="color:#94a3b8;margin-left:8px;">{email_str}</span>'
                f'  <span style="display:inline-block;margin-left:8px;padding:1px 6px;border-radius:8px;font-size:10px;background:{conf_color}22;color:{conf_color};border:1px solid {conf_color}44;">{lead["contact_confidence"] or "?"}</span>'
                f'</div>'
            )

        # Outreach preview
        outreach_html = ""
        if outreach.get("subject"):
            outreach_html = (
                f'<div style="margin-top:8px;padding:8px 12px;background:#0f172a;border-radius:6px;border:1px solid #1e293b;">'
                f'  <div style="font-size:11px;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Outreach Preview</div>'
                f'  <div style="font-weight:700;color:#e2e8f0;font-size:13px;">{outreach["subject"]}</div>'
                f'  <div style="color:#94a3b8;font-size:12px;margin-top:4px;max-height:80px;overflow:hidden;">{outreach.get("body","")[:200]}...</div>'
                f'</div>'
            )

        location = ""
        if lead["hq_city"] or lead["hq_state"]:
            location = f'{lead["hq_city"] or ""}, {lead["hq_state"] or ""}'.strip(", ")

        st.markdown(
            f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;padding:16px;margin-bottom:12px;">'
            f'  <div style="display:flex;justify-content:space-between;align-items:flex-start;">'
            f'    <div>'
            f'      <span style="font-size:18px;font-weight:800;color:#e2e8f0;">{lead["name"]}</span>'
            f'      <span style="margin-left:12px;padding:2px 10px;border-radius:20px;font-size:11px;font-weight:700;color:white;background:{tc};text-transform:uppercase;">{tier}</span>'
            f'      <span style="margin-left:8px;color:#64748b;font-size:13px;">{lead["industry"] or ""}</span>'
            f'      <span style="margin-left:8px;color:#475569;font-size:12px;">{location}</span>'
            f'    </div>'
            f'    <div style="display:flex;gap:20px;align-items:center;">'
            f'      <div style="text-align:center;">'
            f'        <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Score</div>'
            f'        <div style="font-size:20px;font-weight:800;color:{tc};">{lead["score"]:.0f}</div>'
            f'      </div>'
            f'      <div style="text-align:center;">'
            f'        <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Pain</div>'
            f'        <div style="font-size:20px;font-weight:800;color:{pain_color};">{pain:.0f}</div>'
            f'      </div>'
            f'      <div style="text-align:center;">'
            f'        <div style="font-size:11px;color:#64748b;text-transform:uppercase;">Confidence</div>'
            f'        <div style="font-size:14px;font-weight:700;color:#94a3b8;">{lead["confidence_tier"] or "—"}</div>'
            f'      </div>'
            f'    </div>'
            f'  </div>'
            f'  <div style="margin-top:8px;">'
            f'    <span style="color:#94a3b8;font-size:12px;">{lead["intent_summary"] or ""}</span>'
            f'  </div>'
            f'  <div style="margin-top:6px;">{sig_pills}</div>'
            f'  {contact_html}'
            f'  {outreach_html}'
            f'</div>',
            unsafe_allow_html=True,
        )


main()
