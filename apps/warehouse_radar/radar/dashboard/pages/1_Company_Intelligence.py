"""
radar/dashboard/pages/1_Company_Intelligence.py

Deep-dive view for a single company:
  - Score + tier header
  - Signal timeline chart (signals over time)
  - Signal cards with weights and detail
  - Raw events log
  - Raw job listings and news mentions
  - CRM: status, notes, call log
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st
from datetime import datetime

import json

from radar.config import LEAD_TIERS, SIGNAL_WEIGHTS, SIGNAL_DECAY_DAYS
from radar.db.database import (
    init_db, update_lead_status,
    upsert_contact, update_contact, delete_contact,
    insert_activity, insert_follow_up, complete_follow_up, delete_follow_up,
)
from radar.dashboard.queries import (
    get_all_companies,
    get_company_detail,
    get_signals_for_company,
    get_signal_timeline,
    get_events_for_company,
    get_raw_jobs_for_company,
    get_raw_news_for_company,
    get_contacts_for_company,
    get_activities_for_company,
    get_follow_ups_for_company,
    get_leases_for_company,
    get_score_breakdown,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Company Intel | Doug's Warehouse World",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Inject matching CSS
st.html("""
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=DM+Sans:wght@300;400;500;600&display=swap" rel="stylesheet">
<style>
  :root {
    --amber: #f59e0b; --green: #10b981; --red: #ef4444; --cyan: #06b6d4;
    --text: #e2e8f0; --text2: #94a3b8; --text3: #64748b;
    --panel: #181e27; --border: #252d3a; --bg3: #141920;
  }
  .stApp { font-family: 'DM Sans', sans-serif; }
  #MainMenu, footer, header[data-testid="stHeader"] { visibility: hidden; height: 0; }
  section[data-testid="stSidebar"] { background: #0f1318 !important; border-right: 1px solid #252d3a !important; }
  ::-webkit-scrollbar { width: 5px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: #2e3847; border-radius: 3px; }
</style>
""")

# ---------------------------------------------------------------------------
# Constants / helpers
# ---------------------------------------------------------------------------

SIGNAL_ICONS = {
    "HIRING_SURGE":                   "📈",
    "HIRING_SPIKE":                   "👷",
    "LOGISTICS_EXECUTIVE_HIRE":       "👔",
    "WAREHOUSE_MANAGER_HIRE":         "📦",
    "DISTRIBUTION_EXPANSION":         "🏗️",
    "NEW_MARKET_ENTRY":               "🚀",
    "MANUFACTURING_CAPACITY_INCREASE":"🏭",
    "FUNDING_ROUND":                  "💰",
    "GROWTH_FUNDING":                 "💎",
    "LEASE_EXPIRY_KNOWN":             "📅",
    "CURRENT_LOCATION_CONSTRAINTS":   "📐",
}

SIGNAL_COLORS = {
    "HIRING_SURGE":                   "#00e676",
    "HIRING_SPIKE":                   "#4fc3f7",
    "LOGISTICS_EXECUTIVE_HIRE":       "#ba68c8",
    "WAREHOUSE_MANAGER_HIRE":         "#64b5f6",
    "DISTRIBUTION_EXPANSION":         "#ff8c00",
    "NEW_MARKET_ENTRY":               "#ff4b4b",
    "MANUFACTURING_CAPACITY_INCREASE":"#81c784",
    "FUNDING_ROUND":                  "#ffd54f",
    "GROWTH_FUNDING":                 "#ffb300",
    "LEASE_EXPIRY_KNOWN":             "#ef5350",
    "CURRENT_LOCATION_CONSTRAINTS":   "#ff7043",
}

STATUS_LABELS = {
    "new":          "🆕 New",
    "contacted":    "📞 Contacted",
    "qualified":    "✅ Qualified",
    "disqualified": "❌ Disqualified",
}


def tier_label(score: float) -> str:
    if score >= LEAD_TIERS["hot"]:      return "🔥 Hot Lead"
    if score >= LEAD_TIERS["strong"]:   return "⚡ Strong Lead"
    if score >= LEAD_TIERS["medium"]:   return "👀 Medium Lead"
    if score >= LEAD_TIERS["watchlist"]:return "📋 Watchlist"
    return "Below threshold"


def tier_color(score: float) -> str:
    if score >= LEAD_TIERS["hot"]:      return "#ef4444"
    if score >= LEAD_TIERS["strong"]:   return "#f59e0b"
    if score >= LEAD_TIERS["medium"]:   return "#06b6d4"
    return "#64748b"


def days_ago(dt_str: str | None) -> str:
    if not dt_str:
        return "—"
    try:
        dt    = datetime.fromisoformat(dt_str[:19])
        delta = (datetime.now() - dt).days
        if delta == 0:  return "Today"
        if delta == 1:  return "Yesterday"
        return f"{delta}d ago"
    except Exception:
        return dt_str[:10]


def decay_factor(signal_type: str, created_at: str) -> float:
    """Compute current decay multiplier for display (exponential half-life)."""
    import math
    decay_days = SIGNAL_DECAY_DAYS.get(signal_type)
    if decay_days is None:
        return 1.0
    try:
        dt       = datetime.fromisoformat(created_at[:19])
        days_old = max(0, (datetime.now() - dt).days)
        half_life = decay_days / 2.0
        return max(0.1, math.exp(-math.log(2) * days_old / half_life))
    except Exception:
        return 1.0


# ---------------------------------------------------------------------------
# Sidebar: company selector
# ---------------------------------------------------------------------------

def render_selector() -> int | None:
    with st.sidebar:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:12px;'
            'color:#f59e0b;letter-spacing:1.5px;text-transform:uppercase;">Company Intel</div>',
            unsafe_allow_html=True,
        )
        st.divider()

        df_companies = get_all_companies()
        if df_companies.empty:
            st.warning("No companies in DB. Run the pipeline first.")
            return None

        # Pre-select from session state (set by lead board)
        default_name = st.session_state.get("selected_company", None)
        names        = df_companies["name"].tolist()
        default_idx  = names.index(default_name) if default_name in names else 0

        selected_name = st.selectbox(
            "Select Company",
            names,
            index=default_idx,
        )
        st.session_state["selected_company"] = selected_name

        # Show quick stats for selected company
        row = df_companies[df_companies["name"] == selected_name].iloc[0]
        score = float(row["score"])
        if score > 0:
            color = tier_color(score)
            st.markdown(
                f'<div style="background:#181e27;border:1px solid #252d3a;border-left:3px solid {color};'
                f'padding:12px;border-radius:6px;margin-top:8px;">'
                f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:24px;'
                f'font-weight:700;color:{color};">{score:.1f}</div>'
                f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'color:#64748b;letter-spacing:1px;text-transform:uppercase;margin-top:4px;">'
                f'{tier_label(score)}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )

        st.divider()
        st.caption("← Back to Lead Board")

        company_id = int(df_companies[df_companies["name"] == selected_name]["id"].iloc[0])
        return company_id


# ---------------------------------------------------------------------------
# Company header
# ---------------------------------------------------------------------------

def render_header(detail: dict) -> None:
    score = float(detail.get("score") or 0)
    color = tier_color(score)

    col_name, col_score, col_sigs, col_status = st.columns([3, 1, 1, 1])

    with col_name:
        st.markdown(
            f"## {detail['name']}",
            help=f"Industry: {detail.get('industry','—')}  |  HQ: {detail.get('hq_city','—')}"
        )
        meta = []
        if detail.get("industry"):  meta.append(f"🏢 {detail['industry']}")
        if detail.get("hq_city"):   meta.append(f"📍 {detail['hq_city']}")
        if detail.get("website"):   meta.append(f"🌐 {detail['website']}")
        if meta:
            st.caption("  ·  ".join(meta))

    with col_score:
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:{color};'
            f'font-size:32px;font-weight:700;line-height:1;">{score:.1f}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">LEAD SCORE</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with col_sigs:
        sig_count = detail.get("signal_count") or 0
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:#10b981;'
            f'font-size:32px;font-weight:700;line-height:1;">{sig_count}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">SIGNALS</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with col_status:
        status = detail.get("status") or "unscored"
        label  = STATUS_LABELS.get(status, status)
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="color:#e2e8f0;font-size:16px;font-weight:600;">{label}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">STATUS</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    st.markdown(
        f'<div style="height:2px;background:linear-gradient(90deg,{color},{color}44,transparent);'
        f'border-radius:1px;margin:12px 0;"></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Signal timeline chart
# ---------------------------------------------------------------------------

def render_signal_timeline(company_id: int) -> None:
    df = get_signal_timeline(company_id, lookback_days=90)

    st.subheader("Signal Timeline")

    if df.empty:
        st.info("No signals in the last 90 days.")
        return

    # Pivot to get one column per signal type
    df["week_start"] = pd.to_datetime(df["week_start"])
    df["signal_label"] = df["signal_type"].apply(
        lambda s: f"{SIGNAL_ICONS.get(s, '📡')} {s.replace('_', ' ').title()}"
    )

    # Altair stacked bar chart
    color_scale = alt.Scale(
        domain=list(SIGNAL_ICONS.keys()),
        range=[SIGNAL_COLORS.get(k, "#888888") for k in SIGNAL_ICONS.keys()],
    )

    chart = (
        alt.Chart(df)
        .mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2)
        .encode(
            x=alt.X(
                "week_start:T",
                title="Week",
                axis=alt.Axis(format="%b %d", labelColor="#888", titleColor="#888"),
            ),
            y=alt.Y(
                "total_weight:Q",
                title="Signal Weight",
                axis=alt.Axis(labelColor="#888", titleColor="#888"),
            ),
            color=alt.Color(
                "signal_type:N",
                scale=color_scale,
                legend=alt.Legend(
                    title="Signal Type",
                    labelColor="#cdd6f4",
                    titleColor="#888",
                    orient="bottom",
                ),
            ),
            tooltip=[
                alt.Tooltip("week_start:T", title="Week", format="%b %d %Y"),
                alt.Tooltip("signal_type:N", title="Signal"),
                alt.Tooltip("count:Q", title="Count"),
                alt.Tooltip("total_weight:Q", title="Total Weight"),
            ],
        )
        .properties(height=220)
        .configure_view(fill="#181e27", stroke=None)
        .configure(background="#0a0c0f")
        .configure_axis(gridColor="#252d3a", domainColor="#252d3a")
    )

    st.altair_chart(chart, use_container_width=True)


# ---------------------------------------------------------------------------
# Signal cards
# ---------------------------------------------------------------------------

def render_score_breakdown(company_id: int, total_score: float) -> None:
    """Show how each signal contributes to the total score."""
    import math
    from radar.config import CONVERGENCE_MAX, CONVERGENCE_STEP, FRESHNESS_PENALTY_DAYS, FRESHNESS_PENALTY_FACTOR

    df = get_score_breakdown(company_id)
    if df.empty:
        return

    with st.expander(f"Score Breakdown — {total_score:.1f} pts", expanded=False):
        rows_html = ""
        raw_total = 0.0
        signal_types = set()

        for _, sig in df.iterrows():
            sig_type = sig["signal_type"]
            weight = int(sig["weight"])
            days_old = int(sig["days_old"]) if sig["days_old"] is not None else 0
            decay_days = SIGNAL_DECAY_DAYS.get(sig_type)
            signal_types.add(sig_type)

            if decay_days is None:
                d_factor = 1.0
            else:
                half_life = decay_days / 2.0
                d_factor = max(0.1, math.exp(-math.log(2) * days_old / half_life))

            contribution = weight * d_factor
            raw_total += contribution
            color = "#a6e3a1" if d_factor > 0.7 else "#fab387" if d_factor > 0.3 else "#f38ba8"

            rows_html += (
                f'<tr style="border-bottom:1px solid #252d3a;">'
                f'<td style="padding:4px 8px;font-size:12px;color:#e2e8f0;">{sig_type}</td>'
                f'<td style="padding:4px 8px;font-size:12px;text-align:center;">{weight}</td>'
                f'<td style="padding:4px 8px;font-size:12px;text-align:center;color:{color};">{d_factor:.0%}</td>'
                f'<td style="padding:4px 8px;font-size:12px;text-align:center;">{days_old}d</td>'
                f'<td style="padding:4px 8px;font-size:12px;text-align:right;font-weight:600;">{contribution:.1f}</td>'
                f'</tr>'
            )

        n_types = len(signal_types)
        convergence = min(CONVERGENCE_MAX, 1.0 + CONVERGENCE_STEP * (n_types - 1)) if n_types > 0 else 1.0

        st.markdown(
            f'<table style="width:100%;border-collapse:collapse;font-size:12px;">'
            f'<thead><tr style="background:#141920;color:#888;font-size:11px;">'
            f'<th style="padding:4px 8px;text-align:left;">Signal</th>'
            f'<th style="padding:4px 8px;text-align:center;">Weight</th>'
            f'<th style="padding:4px 8px;text-align:center;">Decay</th>'
            f'<th style="padding:4px 8px;text-align:center;">Age</th>'
            f'<th style="padding:4px 8px;text-align:right;">Points</th>'
            f'</tr></thead><tbody>{rows_html}</tbody></table>',
            unsafe_allow_html=True,
        )
        st.markdown(
            f'<div style="margin-top:8px;font-size:12px;color:#888;">'
            f'Raw total: {raw_total:.1f} x {convergence:.2f} convergence '
            f'({n_types} signal types) = **{raw_total * convergence:.1f}**'
            f'</div>',
            unsafe_allow_html=True,
        )


def render_signal_cards(company_id: int) -> None:
    df = get_signals_for_company(company_id)

    st.subheader("Active Signals")

    if df.empty:
        st.info("No signals detected yet. Run processors and signal detection after collecting data.")
        return

    for _, sig in df.iterrows():
        sig_type   = sig["signal_type"]
        weight     = int(sig["weight"])
        detail     = sig.get("detail") or "—"
        created    = sig.get("created_at") or ""
        icon       = SIGNAL_ICONS.get(sig_type, "📡")
        color      = SIGNAL_COLORS.get(sig_type, "#888")
        d_factor   = decay_factor(sig_type, created)
        eff_weight = round(weight * d_factor, 1)
        age        = days_ago(created)
        decay_days = SIGNAL_DECAY_DAYS.get(sig_type)
        decay_note = f"no decay" if decay_days is None else f"{decay_days}d decay window"

        # Score contribution bar
        bar_pct = min(100, round(weight / 40 * 100))  # 40 = max weight (LEASE_EXPIRY)
        decay_pct = round(d_factor * 100)

        st.markdown(
            f"""
            <div style="background:#181e27;border-left:4px solid {color};
            border-radius:6px;padding:14px 16px;margin-bottom:10px;">

              <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">
                <div>
                  <span style="font-size:16px;">{icon}</span>
                  <span style="font-weight:700;color:#e2e8f0;font-size:15px;margin-left:6px;">
                    {sig_type.replace("_", " ").title()}
                  </span>
                </div>
                <div style="text-align:right;">
                  <span style="color:{color};font-size:18px;font-weight:800;">{eff_weight}</span>
                  <span style="color:#555;font-size:12px;">pts</span>
                  <div style="color:#555;font-size:10px;">({weight} × {decay_pct}% decay)</div>
                </div>
              </div>

              <div style="color:#bac2de;font-size:13px;margin-bottom:10px;line-height:1.5;">
                {detail[:250]}
              </div>

              <div style="display:flex;justify-content:space-between;align-items:center;">
                <div style="flex:1;background:#252d3a;border-radius:3px;height:4px;margin-right:12px;">
                  <div style="width:{bar_pct}%;background:{color};height:4px;border-radius:3px;"></div>
                </div>
                <span style="font-size:11px;color:#555;">{age}  ·  {decay_note}</span>
              </div>

            </div>
            """,
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Events log
# ---------------------------------------------------------------------------

def render_events_log(company_id: int) -> None:
    df = get_events_for_company(company_id)

    with st.expander(f"Company Events Log ({len(df)} events)"):
        if df.empty:
            st.caption("No events yet.")
            return

        EVENT_ICONS = {
            "warehouse_hire":        "👷",
            "logistics_exec_hire":   "👔",
            "warehouse_manager_hire":"📦",
            "expansion_announced":   "🏗️",
            "market_entry":          "🚀",
            "funding_raised":        "💰",
            "growth_funding_raised": "💎",
            "manufacturing_expansion":"🏭",
            "lease_expiry":          "📅",
        }
        for _, ev in df.iterrows():
            icon   = EVENT_ICONS.get(ev["event_type"], "•")
            detail = ev.get("detail") or ""
            st.markdown(
                f'`{ev["occurred_at"]}` &nbsp; {icon} &nbsp; '
                f'**{ev["event_type"]}** &nbsp;·&nbsp; '
                f'<span style="color:#666;font-size:12px;">{detail[:100]}</span>',
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# Raw data tabs
# ---------------------------------------------------------------------------

def render_raw_data(company_name: str) -> None:
    with st.expander("Raw Source Data"):
        t_jobs, t_news = st.tabs(["Job Listings", "News Mentions"])

        with t_jobs:
            df = get_raw_jobs_for_company(company_name)
            if df.empty:
                st.caption("No job listings collected yet.")
            else:
                st.dataframe(
                    df[["job_title", "location", "source", "date_posted", "url"]],
                    use_container_width=True,
                    hide_index=True,
                )

        with t_news:
            df = get_raw_news_for_company(company_name)
            if df.empty:
                st.caption("No news mentions collected yet.")
            else:
                st.dataframe(
                    df[["headline", "source", "published_date", "url"]],
                    use_container_width=True,
                    hide_index=True,
                )


# ---------------------------------------------------------------------------
# CRM panel
# ---------------------------------------------------------------------------

def render_crm(detail: dict) -> None:
    company_id     = int(detail["id"])
    current_status = detail.get("status") or "new"
    current_notes  = detail.get("notes") or ""

    st.subheader("CRM")

    status_opts = ["new", "contacted", "qualified", "disqualified"]

    # Status pipeline visual
    pipeline_html = '<div style="display:flex;gap:0;margin-bottom:16px;">'
    for i, s in enumerate(status_opts):
        is_current = (s == current_status)
        bg    = "#ff8c00" if is_current else "#1e1e2e"
        color = "#fff"    if is_current else "#555"
        br_l  = "8px 0 0 8px" if i == 0 else ("0 8px 8px 0" if i == len(status_opts)-1 else "0")
        pipeline_html += (
            f'<div style="flex:1;padding:8px 0;text-align:center;background:{bg};'
            f'border-radius:{br_l};color:{color};font-size:12px;font-weight:{"700" if is_current else "400"};">'
            f'{STATUS_LABELS.get(s, s)}</div>'
        )
    pipeline_html += '</div>'
    st.markdown(pipeline_html, unsafe_allow_html=True)

    col_left, col_right = st.columns(2)

    with col_left:
        new_status = st.selectbox(
            "Update Status",
            status_opts,
            index=status_opts.index(current_status),
            format_func=lambda s: STATUS_LABELS.get(s, s),
            key=f"ci_status_{company_id}",
        )

    with col_right:
        st.write("")
        st.write("")
        c1, c2 = st.columns(2)
        with c1:
            if st.button("📞 Contacted", use_container_width=True, key=f"ci_c_{company_id}"):
                update_lead_status(company_id, "contacted")
                st.cache_data.clear()
                st.rerun()
        with c2:
            if st.button("✅ Qualify", use_container_width=True, key=f"ci_q_{company_id}"):
                update_lead_status(company_id, "qualified")
                st.cache_data.clear()
                st.rerun()

    new_notes = st.text_area(
        "Broker Notes",
        value=current_notes,
        height=80,
        placeholder="General notes about this lead...",
        key=f"ci_notes_{company_id}",
    )

    if st.button("💾 Save", type="primary", key=f"ci_save_{company_id}"):
        update_lead_status(company_id, new_status, new_notes or None)
        st.cache_data.clear()
        st.success("Saved!")
        st.rerun()

    if detail.get("updated_at"):
        st.caption(f"Last updated: {detail['updated_at'][:16]}")

    st.write("")

    # ------------------------------------------------------------------
    # Leases
    # ------------------------------------------------------------------
    st.markdown("##### Leases")

    df_leases = get_leases_for_company(company_id)
    if not df_leases.empty:
        URGENCY_COLORS = {
            "Expired": "#ff4b4b", "Critical": "#ff4b4b", "Active": "#ff8c00",
            "Approaching": "#f9e2af", "Planning": "#4fc3f7", "Long-term": "#888",
        }
        for _, lse in df_leases.iterrows():
            tier = lse.get("urgency_tier", "Long-term")
            color = URGENCY_COLORS.get(tier, "#888")
            days = lse.get("days_to_expiry")
            if days is not None and int(days) < 0:
                countdown = "Expired"
            elif days is not None:
                countdown = f"{int(float(lse['months_to_expiry']))}mo ({int(days)}d)"
            else:
                countdown = "--"
            sf_text = f"{int(lse['square_feet']):,} SF" if lse.get("square_feet") else "--"
            sub_text = lse.get("submarket") or "--"
            bldg_text = lse.get("building_name") or lse.get("building_address") or "--"

            st.markdown(
                f'<div style="background:#181e27;border-left:3px solid {color};'
                f'border-radius:4px;padding:8px 10px;margin-bottom:4px;font-size:12px;">'
                f'<span style="color:{color};font-weight:700;">{tier}</span> '
                f'<span style="color:#e2e8f0;font-weight:600;">{bldg_text}</span>'
                f'<br><span style="color:#888;">{sf_text} &middot; {sub_text} &middot; '
                f'Expires {lse["lease_end"]}</span>'
                f'<br><span style="color:{color};font-size:11px;font-weight:600;">{countdown}</span>'
                + (f' &middot; Landlord: {lse["landlord"]}' if lse.get("landlord") else "")
                + '</div>',
                unsafe_allow_html=True,
            )
    else:
        st.caption("No leases tracked for this company.")

    st.write("")

    # ------------------------------------------------------------------
    # Contacts
    # ------------------------------------------------------------------
    st.markdown("##### Contacts")

    df_contacts = get_contacts_for_company(company_id)
    if not df_contacts.empty:
        for _, ct in df_contacts.iterrows():
            primary_badge = ' <span style="color:#a6e3a1;font-size:9px;">PRIMARY</span>' if ct.get("is_primary") else ""
            title_text = f' — {ct["title"]}' if ct.get("title") else ""
            phone_text = f'📞 {ct["phone"]}' if ct.get("phone") else ""
            email_text = f'📧 {ct["email"]}' if ct.get("email") else ""
            info_parts = [p for p in [phone_text, email_text] if p]

            ct_col, del_col = st.columns([5, 1])
            with ct_col:
                st.markdown(
                    f'<div style="background:#181e27;border-radius:4px;padding:8px 10px;margin-bottom:4px;font-size:12px;">'
                    f'<span style="color:#e2e8f0;font-weight:600;">{ct["name"]}</span>'
                    f'<span style="color:#888;">{title_text}</span>{primary_badge}<br>'
                    f'<span style="color:#666;">{" &middot; ".join(info_parts)}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with del_col:
                if st.button("🗑", key=f"del_ct_{ct['id']}", help="Delete contact"):
                    delete_contact(ct["id"])
                    st.cache_data.clear()
                    st.rerun()
    else:
        st.caption("No contacts yet.")

    with st.expander("Add Contact"):
        ct_name = st.text_input("Name", key=f"ct_name_{company_id}", placeholder="John Smith")
        ct_title = st.text_input("Title", key=f"ct_title_{company_id}", placeholder="VP Logistics")
        ct_c1, ct_c2 = st.columns(2)
        ct_phone = ct_c1.text_input("Phone", key=f"ct_phone_{company_id}", placeholder="312-555-0100")
        ct_email = ct_c2.text_input("Email", key=f"ct_email_{company_id}", placeholder="john@company.com")
        ct_primary = st.checkbox("Primary contact", key=f"ct_primary_{company_id}")
        if st.button("Add Contact", key=f"ct_add_{company_id}", use_container_width=True):
            if ct_name:
                upsert_contact(
                    company_id=company_id, name=ct_name,
                    title=ct_title or None, phone=ct_phone or None,
                    email=ct_email or None, is_primary=ct_primary,
                )
                st.cache_data.clear()
                st.rerun()
            else:
                st.warning("Contact name is required.")

    st.write("")

    # ------------------------------------------------------------------
    # Activity Log
    # ------------------------------------------------------------------
    st.markdown("##### Activity Log")

    df_activities = get_activities_for_company(company_id, limit=10)
    if not df_activities.empty:
        ACTIVITY_ICONS = {
            "call": "📞", "email": "📧", "meeting": "🤝",
            "tour": "🏭", "note": "📝", "proposal": "📄",
        }
        for _, act in df_activities.iterrows():
            icon = ACTIVITY_ICONS.get(act.get("activity_type", ""), "📌")
            outcome_text = ""
            if act.get("outcome"):
                outcome_text = f' <span style="color:#4fc3f7;font-size:10px;">({act["outcome"].replace("_", " ")})</span>'
            contact_text = f' with {act["contact_name"]}' if act.get("contact_name") else ""
            dt = (act.get("activity_date") or "")[:10]

            st.markdown(
                f'<div style="background:#181e27;border-radius:4px;padding:6px 10px;margin-bottom:3px;font-size:12px;">'
                f'{icon} <span style="color:#e2e8f0;">{act["subject"]}</span>{outcome_text}'
                f'<br><span style="color:#555;">{dt}{contact_text}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )
    else:
        st.caption("No activities logged yet.")

    with st.expander("Log Activity"):
        act_type = st.selectbox(
            "Type",
            ["call", "email", "meeting", "tour", "note", "proposal"],
            format_func=lambda t: {"call": "📞 Call", "email": "📧 Email", "meeting": "🤝 Meeting",
                                   "tour": "🏭 Tour", "note": "📝 Note", "proposal": "📄 Proposal"}[t],
            key=f"act_type_{company_id}",
        )
        act_subject = st.text_input("Subject", key=f"act_subject_{company_id}",
                                     placeholder="Left VM re: facility needs")
        act_detail = st.text_area("Notes", key=f"act_detail_{company_id}", height=60,
                                   placeholder="Detailed notes...")
        act_outcome = st.selectbox(
            "Outcome",
            [None, "interested", "not_ready", "no_answer", "left_vm"],
            format_func=lambda o: "-- Select --" if o is None else o.replace("_", " ").title(),
            key=f"act_outcome_{company_id}",
        )
        # Contact selector
        contact_options = [None] + df_contacts["id"].tolist() if not df_contacts.empty else [None]
        contact_labels = {None: "-- No contact --"}
        if not df_contacts.empty:
            for _, ct in df_contacts.iterrows():
                contact_labels[ct["id"]] = ct["name"]
        act_contact = st.selectbox(
            "Contact",
            contact_options,
            format_func=lambda c: contact_labels.get(c, "Unknown"),
            key=f"act_contact_{company_id}",
        )
        if st.button("Log Activity", key=f"act_log_{company_id}", use_container_width=True):
            if act_subject:
                insert_activity(
                    company_id=company_id, activity_type=act_type,
                    subject=act_subject, detail=act_detail or None,
                    outcome=act_outcome, contact_id=act_contact,
                )
                st.cache_data.clear()
                st.rerun()
            else:
                st.warning("Subject is required.")

    st.write("")

    # ------------------------------------------------------------------
    # Follow-ups
    # ------------------------------------------------------------------
    st.markdown("##### Follow-ups")

    df_follow_ups = get_follow_ups_for_company(company_id)
    if not df_follow_ups.empty:
        PRIORITY_ICONS = {"high": "🔴", "normal": "🟡", "low": "🔵"}
        for _, fu in df_follow_ups.iterrows():
            icon = PRIORITY_ICONS.get(fu.get("priority", "normal"), "🟡")
            due = fu.get("due_date", "")
            action = fu.get("action", "")
            contact = fu.get("contact_name") or ""

            # Color by urgency
            try:
                due_date = datetime.strptime(str(due)[:10], "%Y-%m-%d").date()
                days_until = (due_date - datetime.now().date()).days
                if days_until < 0:
                    due_color = "#ff4b4b"
                    due_label = f"OVERDUE ({abs(days_until)}d)"
                elif days_until <= 3:
                    due_color = "#ff8c00"
                    due_label = f"Due in {days_until}d"
                else:
                    due_color = "#888"
                    due_label = str(due)[:10]
            except (ValueError, TypeError):
                due_color = "#888"
                due_label = str(due)[:10]

            fu_col, btn_col, del_col = st.columns([4, 1, 1])
            with fu_col:
                st.markdown(
                    f'<div style="background:#181e27;border-radius:4px;padding:6px 10px;margin-bottom:3px;font-size:12px;">'
                    f'{icon} <span style="color:#e2e8f0;">{action}</span>'
                    f'<br><span style="color:{due_color};font-size:11px;">{due_label}</span>'
                    f'{f" &middot; {contact}" if contact else ""}'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with btn_col:
                if st.button("Done", key=f"fu_done_{fu['id']}_{company_id}", use_container_width=True):
                    complete_follow_up(int(fu["id"]))
                    st.cache_data.clear()
                    st.rerun()
            with del_col:
                if st.button("🗑", key=f"fu_del_{fu['id']}_{company_id}", help="Delete follow-up"):
                    delete_follow_up(int(fu["id"]))
                    st.cache_data.clear()
                    st.rerun()
    else:
        st.caption("No pending follow-ups.")

    with st.expander("Add Follow-up"):
        fu_action = st.text_input("Action", key=f"fu_action_{company_id}",
                                   placeholder="Call back re: tour schedule")
        fu_due = st.date_input("Due Date", key=f"fu_due_{company_id}")
        fu_priority = st.selectbox(
            "Priority",
            ["high", "normal", "low"],
            index=1,
            format_func=lambda p: {"high": "🔴 High", "normal": "🟡 Normal", "low": "🔵 Low"}[p],
            key=f"fu_priority_{company_id}",
        )
        fu_notes = st.text_input("Notes", key=f"fu_notes_{company_id}", placeholder="Optional notes...")
        if st.button("Add Follow-up", key=f"fu_add_{company_id}", use_container_width=True):
            if fu_action:
                insert_follow_up(
                    company_id=company_id, due_date=fu_due,
                    action=fu_action, priority=fu_priority,
                    notes=fu_notes or None,
                )
                st.cache_data.clear()
                st.rerun()
            else:
                st.warning("Action is required.")


# ---------------------------------------------------------------------------
# Intelligence panel
# ---------------------------------------------------------------------------

CONFIDENCE_CONFIG = {
    "confirmed":   {"color": "#ff4b4b", "bg": "#ff4b4b18", "icon": "🎯", "label": "Confirmed Mover"},
    "strong":      {"color": "#ff8c00", "bg": "#ff8c0018", "icon": "⚡", "label": "Strong Signal"},
    "emerging":    {"color": "#1f77b4", "bg": "#1f77b418", "icon": "📡", "label": "Emerging"},
    "speculative": {"color": "#888888", "bg": "#88888818", "icon": "🔍", "label": "Speculative"},
}


def render_intelligence(detail: dict) -> None:
    """Render the lead intelligence panel — narrative, SF, timeline, talking points."""
    summary = detail.get("intelligence_summary")
    if not summary:
        return

    confidence = detail.get("confidence_tier") or "speculative"
    conf_cfg = CONFIDENCE_CONFIG.get(confidence, CONFIDENCE_CONFIG["speculative"])
    estimated_sf = detail.get("estimated_sf")
    timeline = detail.get("timeline")
    submarket = detail.get("target_submarket")

    # Parse talking points
    tp_raw = detail.get("talking_points")
    try:
        talking_points = json.loads(tp_raw) if tp_raw else []
    except (json.JSONDecodeError, TypeError):
        talking_points = []

    st.subheader("Lead Intelligence")

    # Confidence badge + key metrics row
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.markdown(
            f'<div style="background:{conf_cfg["bg"]};border:1px solid {conf_cfg["color"]}44;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-size:22px;">{conf_cfg["icon"]}</div>'
            f'<div style="color:{conf_cfg["color"]};font-weight:700;font-size:14px;">'
            f'{conf_cfg["label"]}</div>'
            f'<div style="color:#666;font-size:10px;">CONFIDENCE</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    with m2:
        sf_text = f"{estimated_sf:,}" if estimated_sf else "TBD"
        st.markdown(
            f'<div style="background:#181e27;border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="color:#a6e3a1;font-size:20px;font-weight:800;">{sf_text}</div>'
            f'<div style="color:#888;font-size:10px;">EST. SQUARE FEET</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    with m3:
        tl_text = timeline or "TBD"
        st.markdown(
            f'<div style="background:#181e27;border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="color:#f9e2af;font-size:20px;font-weight:800;">{tl_text}</div>'
            f'<div style="color:#888;font-size:10px;">TIMELINE</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    with m4:
        sub_text = submarket or "TBD"
        st.markdown(
            f'<div style="background:#181e27;border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="color:#89b4fa;font-size:16px;font-weight:700;">{sub_text}</div>'
            f'<div style="color:#888;font-size:10px;">TARGET SUBMARKET</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    st.write("")

    # Narrative
    st.markdown(
        f'<div style="background:#181e27;border-left:4px solid {conf_cfg["color"]};'
        f'border-radius:6px;padding:14px 16px;margin-bottom:12px;">'
        f'<div style="color:#888;font-size:11px;text-transform:uppercase;'
        f'letter-spacing:.06em;margin-bottom:6px;">Broker Narrative</div>'
        f'<div style="color:#e2e8f0;font-size:14px;line-height:1.6;">{summary}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # Talking points
    if talking_points:
        tp_items = ""
        for i, tp in enumerate(talking_points, 1):
            tp_items += (
                f'<div style="display:flex;gap:10px;margin-bottom:10px;">'
                f'  <div style="min-width:24px;height:24px;background:#ff8c0033;color:#ff8c00;'
                f'  border-radius:50%;text-align:center;line-height:24px;font-size:12px;font-weight:700;">{i}</div>'
                f'  <div style="color:#bac2de;font-size:13px;line-height:1.5;">{tp}</div>'
                f'</div>'
            )

        st.markdown(
            f'<div style="background:#181e27;border-radius:6px;padding:14px 16px;">'
            f'<div style="color:#888;font-size:11px;text-transform:uppercase;'
            f'letter-spacing:.06em;margin-bottom:10px;">Talking Points for the Call</div>'
            f'{tp_items}'
            f'</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    init_db()

    company_id = render_selector()

    if company_id is None:
        st.info("No companies in database yet.")
        return

    detail = get_company_detail(company_id)
    if not detail:
        st.error("Company not found.")
        return

    if not detail.get("score"):
        st.warning("This company has no score yet. Run the full pipeline to generate signals and scoring.")

    render_header(detail)

    # Score composition breakdown
    score = float(detail.get("score") or 0)
    if score > 0:
        sig_df = get_signals_for_company(company_id)
        if not sig_df.empty:
            parts = []
            for _, sig in sig_df.iterrows():
                st_type = sig["signal_type"]
                w = int(sig["weight"])
                d = decay_factor(st_type, sig.get("created_at") or "")
                eff = round(w * d, 1)
                c = SIGNAL_COLORS.get(st_type, "#888")
                icon = SIGNAL_ICONS.get(st_type, "")
                name = st_type.replace("_", " ").title()
                parts.append(
                    f'<span style="color:{c};font-weight:600;">{icon} {name} ({eff})</span>'
                )
            parts_html = " &nbsp;+&nbsp; ".join(parts)
            st.markdown(
                f'<div style="background:#181e27;border-radius:6px;padding:10px 14px;'
                f'margin-bottom:12px;font-size:13px;">'
                f'<span style="color:#888;">Score breakdown:</span> &nbsp; {parts_html}'
                f' &nbsp;=&nbsp; <span style="color:#e2e8f0;font-weight:800;">{score:.1f}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )

    st.write("")

    # Intelligence panel — the broker payoff
    if detail.get("intelligence_summary"):
        render_intelligence(detail)
        st.write("")

    # Main layout: signals (wide) | CRM (narrow)
    col_intel, col_crm = st.columns([2, 1])

    with col_intel:
        render_signal_timeline(company_id)
        st.write("")
        render_score_breakdown(company_id, detail.get("score", 0.0))
        st.write("")
        render_signal_cards(company_id)
        st.write("")
        render_events_log(company_id)
        st.write("")
        render_raw_data(detail["name"])

    with col_crm:
        render_crm(detail)


if __name__ == "__main__":
    main()
