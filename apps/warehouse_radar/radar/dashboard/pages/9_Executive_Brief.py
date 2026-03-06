"""
radar/dashboard/pages/9_Executive_Brief.py

Executive Brief — single-page summary of all active leads and broker activity:
  - Portfolio KPIs (leads by tier, pipeline, leases)
  - Top 10 priority leads with intelligence summaries
  - Broker activity log and follow-up tracker
  - Regional breakdown
  - Actionable next steps
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import streamlit as st
from datetime import datetime, date

from radar.config import LEAD_TIERS
from radar.db.database import init_db, complete_follow_up
from radar.dashboard.queries import (
    get_executive_brief_data,
    get_all_pending_follow_ups,
    get_recent_activities,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Executive Brief | Radar",
    page_icon="📋",
    layout="wide",
    initial_sidebar_state="expanded",
)

init_db()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.markdown("## 📋 Executive Brief")
    st.caption("Portfolio summary & broker action plan")
    st.divider()
    st.caption("One-page view of your entire lead pipeline, broker activity, and recommended next steps.")

# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

data = get_executive_brief_data()
df_follow_ups = get_all_pending_follow_ups()
df_activities = get_recent_activities(limit=15)

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.markdown(
    '<h1 style="margin-bottom:0;">Executive Brief</h1>',
    unsafe_allow_html=True,
)
st.markdown(
    f'<p style="color:#888;margin-top:0;">Portfolio intelligence summary &mdash; {datetime.now().strftime("%B %d, %Y")}</p>',
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# KPI Cards Row
# ---------------------------------------------------------------------------

st.markdown("### Portfolio Overview")

def _kpi(label, value, color, sublabel=""):
    return (
        f'<div style="background:#1e1e2e;border-top:3px solid {color};'
        f'border-radius:8px;padding:16px;text-align:center;">'
        f'<div style="color:{color};font-size:32px;font-weight:800;">{value}</div>'
        f'<div style="color:#cdd6f4;font-size:13px;font-weight:600;margin-top:4px;">{label}</div>'
        f'<div style="color:#555;font-size:10px;margin-top:2px;">{sublabel}</div>'
        f'</div>'
    )

tiers = data.get("tiers", {})
pipeline = data.get("pipeline", {})
leases = data.get("upcoming_leases", {})

c1, c2, c3, c4, c5, c6, c7, c8 = st.columns(8)
c1.markdown(_kpi("Hot", tiers.get("hot", 0), "#ff4b4b", "Score 80+"), unsafe_allow_html=True)
c2.markdown(_kpi("Strong", tiers.get("strong", 0), "#ff8c00", "Score 60-79"), unsafe_allow_html=True)
c3.markdown(_kpi("Medium", tiers.get("medium", 0), "#1f77b4", "Score 40-59"), unsafe_allow_html=True)
c4.markdown(_kpi("Watchlist", tiers.get("watchlist", 0), "#888", "Score 20-39"), unsafe_allow_html=True)
c5.markdown(_kpi("Total Leads", tiers.get("total", 0), "#cdd6f4"), unsafe_allow_html=True)
c6.markdown(_kpi("Active Projects", pipeline.get("count", 0), "#4fc3f7",
    f'{pipeline.get("total_sf", 0) / 1_000_000:.1f}M SF' if pipeline.get("total_sf") else ""), unsafe_allow_html=True)
c7.markdown(_kpi("Leases Expiring", leases.get("count", 0), "#a6e3a1",
    f'Next 12mo'), unsafe_allow_html=True)
c8.markdown(_kpi("Overdue Tasks", data.get("overdue_follow_ups", 0),
    "#ff4b4b" if data.get("overdue_follow_ups", 0) > 0 else "#a6e3a1",
    f'{data.get("due_this_week", 0)} due this week'), unsafe_allow_html=True)

st.write("")

# ---------------------------------------------------------------------------
# Status + Confidence breakdown
# ---------------------------------------------------------------------------

col_status, col_conf, col_activity = st.columns(3)

with col_status:
    st.markdown("#### Lead Status Pipeline")
    status_labels = {"new": "New", "contacted": "Contacted", "qualified": "Qualified", "disqualified": "Disqualified"}
    status_colors = {"new": "#f9e2af", "contacted": "#4fc3f7", "qualified": "#a6e3a1", "disqualified": "#666"}
    sc = data.get("status_counts", {})

    pipeline_html = '<div style="display:flex;gap:4px;margin-bottom:12px;">'
    total = sum(sc.values()) or 1
    for s, label in status_labels.items():
        count = sc.get(s, 0)
        pct = max(5, round(count / total * 100))
        color = status_colors.get(s, "#888")
        pipeline_html += (
            f'<div style="flex:{pct};background:{color}33;border-radius:4px;padding:8px 4px;text-align:center;">'
            f'<div style="color:{color};font-size:18px;font-weight:800;">{count}</div>'
            f'<div style="color:#888;font-size:10px;">{label}</div>'
            f'</div>'
        )
    pipeline_html += '</div>'
    st.markdown(pipeline_html, unsafe_allow_html=True)

with col_conf:
    st.markdown("#### Confidence Breakdown")
    conf_config = {
        "confirmed": {"color": "#ff4b4b", "label": "Confirmed"},
        "strong": {"color": "#ff8c00", "label": "Strong"},
        "emerging": {"color": "#1f77b4", "label": "Emerging"},
        "speculative": {"color": "#888", "label": "Speculative"},
        "unscored": {"color": "#444", "label": "Unscored"},
    }
    conf = data.get("confidence", {})
    for tier, cfg in conf_config.items():
        count = conf.get(tier, 0)
        if count > 0:
            st.markdown(
                f'<div style="display:flex;justify-content:space-between;padding:4px 0;">'
                f'<span style="color:{cfg["color"]};font-size:13px;">{cfg["label"]}</span>'
                f'<span style="color:#cdd6f4;font-weight:700;">{count}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )

with col_activity:
    st.markdown("#### Broker Activity")
    st.markdown(
        f'<div style="background:#1e1e2e;border-radius:8px;padding:16px;">'
        f'<div style="display:flex;justify-content:space-between;margin-bottom:8px;">'
        f'<span style="color:#888;">Last 7 days</span>'
        f'<span style="color:#a6e3a1;font-weight:700;font-size:18px;">{data.get("activity_7d", 0)}</span>'
        f'</div>'
        f'<div style="display:flex;justify-content:space-between;margin-bottom:8px;">'
        f'<span style="color:#888;">Last 30 days</span>'
        f'<span style="color:#4fc3f7;font-weight:700;font-size:18px;">{data.get("activity_30d", 0)}</span>'
        f'</div>'
        f'<div style="display:flex;justify-content:space-between;">'
        f'<span style="color:#888;">Overdue follow-ups</span>'
        f'<span style="color:{"#ff4b4b" if data.get("overdue_follow_ups", 0) > 0 else "#a6e3a1"};'
        f'font-weight:700;font-size:18px;">{data.get("overdue_follow_ups", 0)}</span>'
        f'</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

st.write("")

# ---------------------------------------------------------------------------
# Top Priority Leads
# ---------------------------------------------------------------------------

st.markdown("### Top Priority Leads")
st.caption("Highest-scoring leads with intelligence summaries — your call list for this week")

top_leads = data.get("top_leads", [])
if not top_leads:
    st.info("No scored leads yet. Run the pipeline to populate.")
else:
    CONF_COLORS = {"confirmed": "#ff4b4b", "strong": "#ff8c00", "emerging": "#1f77b4", "speculative": "#888"}

    for i, lead in enumerate(top_leads, 1):
        score = lead.get("score", 0)
        conf = lead.get("confidence_tier") or "speculative"
        conf_color = CONF_COLORS.get(conf, "#888")

        # Tier color
        if score >= 80:
            score_color = "#ff4b4b"
        elif score >= 60:
            score_color = "#ff8c00"
        elif score >= 40:
            score_color = "#1f77b4"
        else:
            score_color = "#888"

        summary = lead.get("intelligence_summary") or "No intelligence generated yet."
        sf_text = f'{lead["estimated_sf"]:,} SF' if lead.get("estimated_sf") else "TBD"
        tl_text = lead.get("timeline") or "TBD"
        sub_text = lead.get("target_submarket") or "TBD"
        region_text = lead.get("market_region") or ""
        status = lead.get("status", "new")

        st.markdown(
            f'<div style="background:#1e1e2e;border-left:4px solid {score_color};'
            f'border-radius:6px;padding:14px 16px;margin-bottom:8px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:flex-start;">'
            f'  <div style="flex:1;">'
            f'    <div style="display:flex;align-items:center;gap:10px;margin-bottom:6px;">'
            f'      <span style="color:#555;font-size:12px;">#{i}</span>'
            f'      <span style="color:#e0e0f0;font-weight:700;font-size:16px;">{lead["name"]}</span>'
            f'      <span style="background:{conf_color}22;color:{conf_color};padding:2px 8px;'
            f'      border-radius:10px;font-size:10px;font-weight:600;">{conf.title()}</span>'
            f'      <span style="color:#555;font-size:11px;">{status.upper()}</span>'
            f'    </div>'
            f'    <div style="color:#bac2de;font-size:13px;line-height:1.5;margin-bottom:8px;">{summary}</div>'
            f'    <div style="display:flex;gap:20px;font-size:11px;">'
            f'      <span style="color:#888;">Est. SF: <span style="color:#a6e3a1;">{sf_text}</span></span>'
            f'      <span style="color:#888;">Timeline: <span style="color:#f9e2af;">{tl_text}</span></span>'
            f'      <span style="color:#888;">Submarket: <span style="color:#89b4fa;">{sub_text}</span></span>'
            f'      <span style="color:#888;">Region: <span style="color:#cdd6f4;">{region_text}</span></span>'
            f'    </div>'
            f'  </div>'
            f'  <div style="text-align:center;min-width:60px;">'
            f'    <div style="color:{score_color};font-size:28px;font-weight:800;">{score:.0f}</div>'
            f'    <div style="color:#555;font-size:10px;">{lead.get("signal_count", 0)} signals</div>'
            f'  </div>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

st.write("")

# ---------------------------------------------------------------------------
# Follow-ups & Activity (two columns)
# ---------------------------------------------------------------------------

col_left, col_right = st.columns(2)

with col_left:
    st.markdown("### Pending Follow-ups")
    if df_follow_ups.empty:
        st.info("No pending follow-ups. Add them from Company Intelligence pages.")
    else:
        PRIORITY_ICONS = {"high": "🔴", "normal": "🟡", "low": "🔵"}
        for _, fu in df_follow_ups.iterrows():
            days = fu.get("days_until_due")
            if days is not None and days < 0:
                due_color = "#ff4b4b"
                due_text = f"OVERDUE ({abs(int(days))}d)"
            elif days is not None and days <= 3:
                due_color = "#ff8c00"
                due_text = f"Due in {int(days)}d"
            elif days is not None and days <= 7:
                due_color = "#f9e2af"
                due_text = f"Due in {int(days)}d"
            else:
                due_color = "#888"
                due_text = fu.get("due_date", "")

            icon = PRIORITY_ICONS.get(fu.get("priority", "normal"), "🟡")
            company = fu.get("company_name", "")
            contact = fu.get("contact_name") or ""
            action = fu.get("action", "")
            score = fu.get("score")
            score_text = f' ({score:.0f}pts)' if score else ""

            row_id = fu.get("id")
            col_info, col_btn = st.columns([5, 1])
            with col_info:
                st.markdown(
                    f'<div style="background:#1e1e2e;border-radius:6px;padding:10px 14px;margin-bottom:4px;">'
                    f'<div style="display:flex;justify-content:space-between;">'
                    f'<span style="color:#cdd6f4;font-weight:600;">{icon} {company}{score_text}</span>'
                    f'<span style="color:{due_color};font-size:12px;font-weight:600;">{due_text}</span>'
                    f'</div>'
                    f'<div style="color:#bac2de;font-size:13px;margin-top:4px;">{action}</div>'
                    f'<div style="color:#555;font-size:11px;margin-top:2px;">'
                    f'{"Contact: " + contact if contact else ""}'
                    f'{" &middot; " + str(fu["notes"]) if fu.get("notes") else ""}'
                    f'</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with col_btn:
                st.write("")
                if st.button("Done", key=f"fu_done_{row_id}", use_container_width=True):
                    complete_follow_up(int(row_id))
                    st.cache_data.clear()
                    st.rerun()

with col_right:
    st.markdown("### Recent Activity")
    if df_activities.empty:
        st.info("No activities logged yet. Log calls and meetings from Company Intelligence.")
    else:
        ACTIVITY_ICONS = {
            "call": "📞", "email": "📧", "meeting": "🤝",
            "tour": "🏭", "note": "📝", "proposal": "📄",
        }
        for _, act in df_activities.iterrows():
            icon = ACTIVITY_ICONS.get(act.get("activity_type", ""), "📌")
            company = act.get("company_name", "")
            subject = act.get("subject", "")
            outcome = act.get("outcome") or ""
            contact = act.get("contact_name") or ""
            dt = act.get("activity_date", "")
            if isinstance(dt, str) and len(dt) >= 10:
                dt = dt[:10]

            outcome_html = ""
            if outcome:
                outcome_colors = {
                    "interested": "#a6e3a1",
                    "not_ready": "#f9e2af",
                    "no_answer": "#888",
                    "left_vm": "#4fc3f7",
                }
                oc = outcome_colors.get(outcome, "#888")
                outcome_html = (
                    f'<span style="background:{oc}22;color:{oc};padding:1px 6px;'
                    f'border-radius:8px;font-size:10px;margin-left:8px;">{outcome.replace("_", " ").title()}</span>'
                )

            st.markdown(
                f'<div style="background:#1e1e2e;border-radius:6px;padding:10px 14px;margin-bottom:4px;">'
                f'<div style="display:flex;justify-content:space-between;">'
                f'<span style="color:#cdd6f4;font-size:13px;">{icon} <b>{company}</b>{outcome_html}</span>'
                f'<span style="color:#555;font-size:11px;">{dt}</span>'
                f'</div>'
                f'<div style="color:#bac2de;font-size:12px;margin-top:2px;">{subject}</div>'
                f'<div style="color:#555;font-size:10px;margin-top:2px;">'
                f'{f"with {contact}" if contact else ""}'
                f'</div>'
                f'</div>',
                unsafe_allow_html=True,
            )

st.write("")

# ---------------------------------------------------------------------------
# Regional Breakdown
# ---------------------------------------------------------------------------

st.markdown("### Regional Breakdown")

regions = data.get("region_counts", [])
if not regions:
    st.info("No regional data available.")
else:
    region_cols = st.columns(min(4, len(regions)))
    for idx, region in enumerate(regions[:8]):
        col = region_cols[idx % 4]
        r_name = region.get("region", "Unknown")
        r_count = region.get("count", 0)
        r_avg = region.get("avg_score", 0)
        r_sf = region.get("total_sf", 0)
        sf_text = f"{r_sf / 1_000_000:.1f}M SF" if r_sf >= 1_000_000 else (f"{r_sf / 1000:.0f}K SF" if r_sf > 0 else "--")

        col.markdown(
            f'<div style="background:#1e1e2e;border-radius:8px;padding:12px;margin-bottom:8px;">'
            f'<div style="color:#cdd6f4;font-weight:700;font-size:14px;">{r_name}</div>'
            f'<div style="display:flex;justify-content:space-between;margin-top:8px;">'
            f'<div style="text-align:center;">'
            f'<div style="color:#ff8c00;font-size:20px;font-weight:800;">{r_count}</div>'
            f'<div style="color:#666;font-size:10px;">Leads</div></div>'
            f'<div style="text-align:center;">'
            f'<div style="color:#4fc3f7;font-size:20px;font-weight:800;">{r_avg:.0f}</div>'
            f'<div style="color:#666;font-size:10px;">Avg Score</div></div>'
            f'<div style="text-align:center;">'
            f'<div style="color:#a6e3a1;font-size:14px;font-weight:700;">{sf_text}</div>'
            f'<div style="color:#666;font-size:10px;">Est. Demand</div></div>'
            f'</div></div>',
            unsafe_allow_html=True,
        )

        # Start new row every 4
        if (idx + 1) % 4 == 0 and idx + 1 < len(regions):
            region_cols = st.columns(min(4, len(regions) - idx - 1))

st.write("")

# ---------------------------------------------------------------------------
# Recommended Actions
# ---------------------------------------------------------------------------

st.markdown("### Recommended Actions")

actions = []

# Overdue follow-ups
overdue = data.get("overdue_follow_ups", 0)
if overdue > 0:
    actions.append(("🔴", f"**{overdue} overdue follow-up{'s' if overdue > 1 else ''}** — clear these before end of day"))

# Hot leads not yet contacted
hot_new = sum(1 for l in top_leads if l.get("score", 0) >= 80 and l.get("status") == "new")
if hot_new > 0:
    actions.append(("🔥", f"**{hot_new} hot lead{'s' if hot_new > 1 else ''} not yet contacted** — these are your highest priority calls"))

# Strong leads not yet contacted
strong_new = sum(1 for l in top_leads if 60 <= l.get("score", 0) < 80 and l.get("status") == "new")
if strong_new > 0:
    actions.append(("⚡", f"**{strong_new} strong lead{'s' if strong_new > 1 else ''} awaiting outreach** — schedule calls this week"))

# Due this week
due_week = data.get("due_this_week", 0)
if due_week > 0:
    actions.append(("📅", f"**{due_week} follow-up{'s' if due_week > 1 else ''} due this week** — review and plan"))

# Upcoming lease expirations
lease_count = leases.get("count", 0)
if lease_count > 0:
    lease_sf = leases.get("total_sf", 0)
    sf_str = f"{lease_sf / 1_000_000:.1f}M" if lease_sf >= 1_000_000 else f"{lease_sf / 1000:.0f}K"
    actions.append(("📋", f"**{lease_count} leases expiring** in the next 12 months ({sf_str} SF) — cross-reference with leads"))

if not actions:
    actions.append(("✅", "All caught up! Run the pipeline to discover new leads."))

for icon, text in actions:
    st.markdown(
        f'<div style="background:#1e1e2e;border-radius:6px;padding:10px 14px;margin-bottom:6px;">'
        f'<span style="font-size:16px;">{icon}</span> '
        f'<span style="color:#cdd6f4;font-size:14px;">{text}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )
