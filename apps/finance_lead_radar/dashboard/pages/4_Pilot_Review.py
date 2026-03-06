"""
pages/4_Pilot_Review.py -- Manual outbound pilot review and tracking.

Top 50 leads with QA scores, review flags, outreach preview, and pilot log.
"""

import json
import sys
from datetime import date
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import streamlit as st
from config import DB_PATH
from radar_core.db.database import get_connection
from scoring.lead_qualification import generate_pilot_report, generate_pilot_csv
from dashboard.app import OPS_CENTER_CSS, tier_label, tier_color, init_db


_STATUS_COLORS = {
    "send_now": "#10b981",
    "review_needed": "#f59e0b",
    "discard": "#ef4444",
}

_FLAG_LABELS = {
    "stale_signal": "Stale signal (>60d)",
    "weak_evidence": "Weak evidence",
    "no_senior_finance_contact": "No senior finance contact",
    "no_email": "No email",
    "low_confidence_email": "Low-confidence email",
    "outreach_too_generic": "Generic outreach",
    "weak_pain_linkage": "Weak pain linkage",
    "likely_wrong_icp": "Wrong ICP",
    "unknown_industry": "Unknown industry",
}


def _render_flag_pills(flags_str: str) -> str:
    if not flags_str:
        return ""
    pills = ""
    for f in flags_str.split(", "):
        f = f.strip()
        if not f:
            continue
        label = _FLAG_LABELS.get(f, f.replace("_", " "))
        color = "#ef4444" if f in ("no_email", "likely_wrong_icp") else "#f59e0b"
        pills += (
            f'<span style="display:inline-block;margin:2px 3px;padding:2px 8px;'
            f'border-radius:10px;font-size:10px;font-weight:600;'
            f'color:{color};background:{color}18;border:1px solid {color}44;">'
            f'{label}</span>'
        )
    return pills


def _mini_bar(value: int, label: str) -> str:
    if value >= 60:
        color = "#10b981"
    elif value >= 30:
        color = "#f59e0b"
    else:
        color = "#ef4444"
    return (
        f'<div style="min-width:70px;">'
        f'  <div style="font-size:10px;color:#64748b;text-transform:uppercase;">{label}</div>'
        f'  <div style="display:flex;align-items:center;gap:4px;">'
        f'    <span style="font-size:13px;font-weight:700;color:{color};">{value}</span>'
        f'    <div style="flex:1;height:4px;background:#1e293b;border-radius:2px;overflow:hidden;">'
        f'      <div style="width:{value}%;height:100%;background:{color};"></div>'
        f'    </div>'
        f'  </div>'
        f'</div>'
    )


def main():
    st.set_page_config(page_title="Pilot Review", page_icon="🎯", layout="wide")
    st.markdown(OPS_CENTER_CSS, unsafe_allow_html=True)
    init_db()

    st.markdown(
        '<div class="hero-section">'
        '<h1 class="hero-title">Pilot Review</h1>'
        '<p class="hero-sub">Top 50 leads qualified for manual outbound</p>'
        '</div>',
        unsafe_allow_html=True,
    )

    report = generate_pilot_report(50)
    if not report:
        st.info("No qualified leads. Run the pipeline first.")
        return

    # Summary stats
    send_now = [r for r in report if r["manual_review_status"] == "send_now"]
    review = [r for r in report if r["manual_review_status"] == "review_needed"]

    cols = st.columns(4)
    stats = [
        ("Send Now", len(send_now), "#10b981"),
        ("Review Needed", len(review), "#f59e0b"),
        ("Total Listed", len(report), "#3b82f6"),
        ("Avg Pain", f"{sum(r['pain_score'] for r in report) / max(len(report), 1):.0f}", "#ef4444"),
    ]
    for col, (label, val, color) in zip(cols, stats):
        col.markdown(
            f'<div class="stat-card">'
            f'  <div class="stat-value" style="color:{color};">{val}</div>'
            f'  <div class="stat-label">{label}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    # CSV export
    csv_data = generate_pilot_csv(50)
    if csv_data:
        st.download_button(
            "Export Pilot List (CSV)",
            csv_data,
            file_name=f"pilot_list_{date.today().isoformat()}.csv",
            mime="text/csv",
        )

    # Sidebar filters
    with st.sidebar:
        st.markdown("### Filters")
        status_filter = st.multiselect(
            "Review status",
            ["send_now", "review_needed"],
            default=["send_now", "review_needed"],
        )
        min_pain = st.slider("Min pain score", 0, 100, 0, 5)

    filtered = [
        r for r in report
        if r["manual_review_status"] in status_filter and r["pain_score"] >= min_pain
    ]

    st.markdown("---")

    # Pilot log section
    with st.sidebar:
        st.markdown("---")
        st.markdown("### Log Pilot Result")
        if filtered:
            company_options = [r["company"] for r in filtered]
            log_company = st.selectbox("Company", company_options)
            log_channel = st.selectbox("Channel", ["email", "linkedin", "phone", "in_person"])
            log_delivered = st.checkbox("Delivered?", value=True)
            log_replied = st.checkbox("Replied?", value=False)
            log_reply_type = st.selectbox(
                "Reply type",
                ["no_response", "positive", "neutral", "negative", "wrong_person", "bounced"],
            )
            log_meeting = st.checkbox("Meeting booked?", value=False)
            log_notes = st.text_input("Notes")

            if st.button("Save Pilot Log"):
                lead_row = next((r for r in filtered if r["company"] == log_company), None)
                if lead_row:
                    with get_connection(DB_PATH) as conn:
                        conn.execute("""
                            INSERT INTO pilot_log
                                (lead_id, date_sent, channel, persona_contacted,
                                 delivered, replied, reply_type, meeting_booked, notes)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            lead_row["lead_id"], date.today().isoformat(),
                            log_channel, lead_row.get("contact_title", ""),
                            1 if log_delivered else 0,
                            1 if log_replied else 0,
                            log_reply_type,
                            1 if log_meeting else 0,
                            log_notes,
                        ))
                    st.success(f"Logged for {log_company}")

    # Lead cards
    for row in filtered:
        sc = _STATUS_COLORS.get(row["manual_review_status"], "#64748b")
        tc = tier_color(row["lead_score"])

        flags_html = _render_flag_pills(row["review_flags"])

        # Outreach preview
        outreach_html = ""
        if row["draft_outreach"]:
            lines = row["draft_outreach"].split("\n", 1)
            subj = lines[0] if lines else ""
            body_preview = lines[1][:200] if len(lines) > 1 else ""
            outreach_html = (
                f'<div style="margin-top:8px;padding:8px 12px;background:#0f172a;border-radius:6px;border:1px solid #1e293b;">'
                f'  <div style="font-size:10px;color:#64748b;text-transform:uppercase;">Draft Outreach</div>'
                f'  <div style="font-weight:600;color:#e2e8f0;font-size:12px;margin-top:2px;">{subj}</div>'
                f'  <div style="color:#94a3b8;font-size:11px;margin-top:4px;">{body_preview}</div>'
                f'</div>'
            )

        # Evidence
        evidence_html = ""
        if row["evidence_summary"]:
            evidence_html = (
                f'<div style="margin-top:6px;color:#94a3b8;font-size:11px;">'
                f'  Evidence: {row["evidence_summary"][:200]}'
                f'</div>'
            )

        # Contact
        contact_html = ""
        if row["best_contact"]:
            conf_color = {"high": "#10b981", "medium": "#f59e0b", "low": "#ef4444"}.get(row["email_confidence"], "#64748b")
            contact_html = (
                f'<div style="margin-top:6px;font-size:12px;">'
                f'  <span style="color:#e2e8f0;font-weight:600;">{row["best_contact"]}</span>'
                f'  <span style="color:#64748b;margin-left:6px;">{row["contact_title"]}</span>'
                f'  <span style="color:#94a3b8;margin-left:6px;">{row["email"] or "no email"}</span>'
                f'  <span style="margin-left:6px;padding:1px 6px;border-radius:8px;font-size:9px;'
                f'    background:{conf_color}22;color:{conf_color};border:1px solid {conf_color}44;">'
                f'    {row["email_confidence"] or "?"}</span>'
                f'</div>'
            )

        st.markdown(
            f'<div style="background:#0d1117;border:1px solid #1e293b;border-left:3px solid {sc};border-radius:8px;padding:14px 16px;margin-bottom:10px;">'
            f'  <div style="display:flex;justify-content:space-between;align-items:flex-start;">'
            f'    <div style="flex:1;">'
            f'      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">'
            f'        <span style="font-size:12px;color:#64748b;font-weight:700;">#{row["rank"]}</span>'
            f'        <span style="font-size:16px;font-weight:800;color:#e2e8f0;">{row["company"]}</span>'
            f'        <span style="padding:2px 8px;border-radius:10px;font-size:10px;font-weight:700;'
            f'          color:{sc};background:{sc}18;border:1px solid {sc}44;text-transform:uppercase;">'
            f'          {row["manual_review_status"].replace("_"," ")}</span>'
            f'        <span style="color:#64748b;font-size:12px;">{row["industry"]}</span>'
            f'        <span style="color:#475569;font-size:11px;">{row["strongest_signal"].replace("_"," ")}</span>'
            f'      </div>'
            f'      {contact_html}'
            f'      {evidence_html}'
            f'      <div style="margin-top:6px;">{flags_html}</div>'
            f'      {outreach_html}'
            f'    </div>'
            f'    <div style="display:flex;gap:8px;flex-shrink:0;margin-left:16px;">'
            f'      {_mini_bar(row["signal_credibility"], "Credibility")}'
            f'      {_mini_bar(row["pain_plausibility"], "Plausibility")}'
            f'      {_mini_bar(row["contact_relevance"], "Contact")}'
            f'      {_mini_bar(row["outreach_sendability"], "Sendability")}'
            f'    </div>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    # Pilot log history
    st.markdown("---")
    st.markdown("### Pilot Log History")
    with get_connection(DB_PATH) as conn:
        logs = conn.execute("""
            SELECT p.*, a.name as company_name
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            JOIN accounts a ON a.id = l.account_id
            ORDER BY p.created_at DESC
            LIMIT 50
        """).fetchall()

    if logs:
        for log in logs:
            reply_color = {
                "positive": "#10b981", "neutral": "#f59e0b",
                "negative": "#ef4444", "bounced": "#ef4444",
                "wrong_person": "#f59e0b", "no_response": "#64748b",
            }.get(log["reply_type"] or "", "#64748b")
            meeting_icon = "✅" if log["meeting_booked"] else ""
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:6px;padding:10px 14px;margin-bottom:6px;font-size:13px;">'
                f'  <span style="color:#64748b;">{log["date_sent"] or "—"}</span>'
                f'  <span style="color:#e2e8f0;font-weight:700;margin-left:8px;">{log["company_name"]}</span>'
                f'  <span style="color:#94a3b8;margin-left:8px;">{log["channel"] or ""}</span>'
                f'  <span style="margin-left:8px;padding:1px 6px;border-radius:8px;font-size:10px;'
                f'    color:{reply_color};background:{reply_color}18;border:1px solid {reply_color}44;">'
                f'    {(log["reply_type"] or "pending").replace("_"," ")}</span>'
                f'  <span style="margin-left:4px;">{meeting_icon}</span>'
                f'  <span style="color:#475569;margin-left:8px;">{log["notes"] or ""}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )
    else:
        st.caption("No pilot logs yet. Use the sidebar to log outreach results.")


main()
