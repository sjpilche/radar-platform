"""
radar/dashboard/pages/4_Lease_Radar.py

Lease Expiration Radar:
  - CSV bulk import (flexible column matching)
  - Manual entry via sidebar form
  - Urgency hero cards (Critical / Active / Approaching / Planning)
  - Expiration timeline (Altair scatter chart)
  - Filterable lease table with countdown badges
  - Smart callouts (demand concentration, high-priority targets)
  - CSV export of filtered view
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st
from datetime import date

from radar.config import SUBMARKETS, MARKET_REGIONS, ILLINOIS_MARKETS
from radar.db.database import (
    init_db,
    upsert_company,
    upsert_lease_expiration,
    fire_lease_signal,
)
from radar.parsers.lease_csv_parser import import_lease_csv
from radar.dashboard.queries import (
    get_lease_expirations,
    get_lease_urgency_counts,
    get_lease_timeline_data,
    get_lease_csv,
    get_unique_landlords,
    get_lease_stats,
    get_lease_with_market_context,
    get_outreach_csv,
    get_lease_audit_log,
    get_import_runs,
    get_import_errors,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Lease Radar | Radar",
    page_icon="📋",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

URGENCY_CONFIG = {
    "Critical": {
        "color": "#ff4b4b",
        "bg": "rgba(255,75,75,0.12)",
        "icon": "🔴",
        "label": "<6 months",
        "cta": "They're already looking",
    },
    "Active": {
        "color": "#ff8c00",
        "bg": "rgba(255,140,0,0.12)",
        "icon": "🟠",
        "label": "6-12 months",
        "cta": "Call them NOW",
    },
    "Approaching": {
        "color": "#f9e2af",
        "bg": "rgba(249,226,175,0.12)",
        "icon": "🟡",
        "label": "12-18 months",
        "cta": "Start the conversation",
    },
    "Planning": {
        "color": "#4fc3f7",
        "bg": "rgba(79,195,247,0.12)",
        "icon": "🔵",
        "label": "18-24 months",
        "cta": "Get on the radar",
    },
}

TIER_ORDER = ["Critical", "Active", "Approaching", "Planning"]


# ---------------------------------------------------------------------------
# Init
# ---------------------------------------------------------------------------

init_db()


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("Import Leases")

    # CSV Upload
    uploaded = st.file_uploader(
        "Upload CSV (CoStar, assessor, broker)",
        type=["csv"],
        help="Column names are auto-detected. Needs at minimum: tenant/company + expiration/end date.",
    )
    if uploaded is not None:
        if st.button("Import CSV", type="primary", use_container_width=True):
            raw = uploaded.read()
            result = import_lease_csv(raw, source="csv_import", filename=uploaded.name)

            parsed = result["parsed"]
            if parsed["warnings"]:
                for w in parsed["warnings"]:
                    st.warning(w)

            if result["inserted"] or result["updated"]:
                fail_part = f", {result['failed']} failed" if result["failed"] else ""
                st.success(
                    f"Run #{result['run_id']}: "
                    f"{result['inserted']} inserted, {result['updated']} updated"
                    f"{fail_part}."
                )
                if parsed["skipped"]:
                    st.info(f"Skipped {len(parsed['skipped'])} rows (see Import History below).")
                st.rerun()
            elif not parsed["warnings"]:
                st.warning("No leases found in CSV.")

    st.divider()
    st.header("Filters")

    months_ahead = st.slider("Expiring within (months)", 3, 36, 24)

    landlords = get_unique_landlords()
    sel_landlord = st.selectbox(
        "Landlord",
        ["All"] + landlords,
        index=0,
    )

    sel_region = st.selectbox(
        "Region",
        ["All Illinois"] + MARKET_REGIONS,
        index=0,
    )

    # Filter submarket options by selected region
    if sel_region != "All Illinois":
        region_subs = ILLINOIS_MARKETS.get(sel_region, [])
    else:
        region_subs = SUBMARKETS

    sel_submarket = st.selectbox(
        "Submarket",
        ["All"] + region_subs,
        index=0,
    )

    sf_range = st.slider(
        "Square feet range",
        min_value=0,
        max_value=500000,
        value=(0, 500000),
        step=5000,
        format="%d SF",
    )

    st.divider()

    # Manual entry
    with st.expander("Add Lease Manually", expanded=False):
        with st.form("manual_lease", clear_on_submit=True):
            m_company = st.text_input("Company Name *")
            m_building = st.text_input("Building Name")
            m_address = st.text_input("Building Address *")
            m_sf = st.number_input("Square Feet", min_value=0, step=1000)
            m_submarket = st.selectbox("Submarket", [""] + region_subs)
            m_lease_end = st.date_input("Lease End Date *", value=None)
            m_landlord = st.text_input("Landlord")
            m_notes = st.text_area("Notes", height=60)

            submitted = st.form_submit_button("Add Lease", type="primary", use_container_width=True)
            if submitted:
                if not m_company or not m_address or not m_lease_end:
                    st.error("Company, Address, and Lease End Date are required.")
                else:
                    cid = upsert_company(name=m_company)
                    lid = upsert_lease_expiration(
                        company_id=cid,
                        building_name=m_building or None,
                        building_address=m_address,
                        square_feet=m_sf if m_sf > 0 else None,
                        submarket=m_submarket if m_submarket else None,
                        lease_end=m_lease_end,
                        landlord=m_landlord or None,
                        source="manual",
                        notes=m_notes or None,
                    )
                    if lid:
                        fire_lease_signal(
                            company_id=cid,
                            building_name=m_building,
                            square_feet=m_sf if m_sf > 0 else None,
                            lease_end=m_lease_end,
                            submarket=m_submarket if m_submarket else None,
                        )
                        st.success(f"Lease added for {m_company}.")
                        st.rerun()


# ---------------------------------------------------------------------------
# Main content
# ---------------------------------------------------------------------------

st.markdown(
    '<h1 style="margin-bottom:0;">Lease Expiration Radar</h1>',
    unsafe_allow_html=True,
)

stats = get_lease_stats()
st.markdown(
    f'<p style="color:#888;margin-top:0;">'
    f'{stats["total"]} total leases tracked  &middot;  '
    f'{stats["expiring_24mo"]} expiring within 24 months</p>',
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Urgency hero cards
# ---------------------------------------------------------------------------

urgency_df = get_lease_urgency_counts()

cols = st.columns(4)
for col, tier in zip(cols, TIER_ORDER):
    cfg = URGENCY_CONFIG[tier]
    row = urgency_df[urgency_df["urgency_tier"] == tier]
    count = int(row["lease_count"].iloc[0]) if len(row) else 0
    total_sf = int(row["total_sf"].iloc[0]) if len(row) else 0

    sf_display = f"{total_sf:,} SF" if total_sf else "0 SF"

    col.markdown(
        f'<div style="background:{cfg["bg"]};border-top:3px solid {cfg["color"]};'
        f'border-radius:8px;padding:16px;text-align:center;">'
        f'<div style="color:{cfg["color"]};font-size:36px;font-weight:800;line-height:1;">'
        f'{count}</div>'
        f'<div style="color:{cfg["color"]};font-size:14px;font-weight:600;margin-top:2px;">'
        f'{tier}</div>'
        f'<div style="color:#888;font-size:12px;">{cfg["label"]}</div>'
        f'<div style="color:#aaa;font-size:11px;margin-top:4px;">{sf_display}</div>'
        f'<div style="color:#666;font-size:10px;font-style:italic;margin-top:2px;">'
        f'{cfg["cta"]}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Timeline scatter chart
# ---------------------------------------------------------------------------

st.markdown("### Expiration Timeline")

timeline_df = get_lease_timeline_data()

if timeline_df.empty:
    st.info("No lease data yet. Import a CSV or add leases manually via the sidebar.")
else:
    timeline_df["lease_end"] = pd.to_datetime(timeline_df["lease_end"])
    timeline_df["square_feet"] = timeline_df["square_feet"].fillna(10000)
    timeline_df["tooltip_label"] = (
        timeline_df["company_name"] + " — " +
        timeline_df["building_name"].fillna("Unknown") + " (" +
        timeline_df["square_feet"].astype(int).apply(lambda x: f"{x:,}") + " SF)"
    )

    color_scale = alt.Scale(
        domain=["Critical", "Active", "Approaching", "Planning"],
        range=["#ff4b4b", "#ff8c00", "#f9e2af", "#4fc3f7"],
    )

    chart = (
        alt.Chart(timeline_df)
        .mark_circle(opacity=0.8, stroke="#333", strokeWidth=1)
        .encode(
            x=alt.X("lease_end:T", title="Lease End Date", axis=alt.Axis(
                format="%b %Y", labelColor="#888", titleColor="#cdd6f4",
                gridColor="#333",
            )),
            y=alt.Y("submarket:N", title="Submarket", sort=SUBMARKETS, axis=alt.Axis(
                labelColor="#888", titleColor="#cdd6f4",
            )),
            size=alt.Size("square_feet:Q", title="Square Feet",
                          scale=alt.Scale(range=[80, 800]),
                          legend=None),
            color=alt.Color("urgency_tier:N", title="Urgency",
                            scale=color_scale,
                            legend=alt.Legend(orient="bottom", titleColor="#cdd6f4",
                                             labelColor="#888")),
            tooltip=[
                alt.Tooltip("company_name:N", title="Company"),
                alt.Tooltip("building_name:N", title="Building"),
                alt.Tooltip("submarket:N", title="Submarket"),
                alt.Tooltip("square_feet:Q", title="SF", format=","),
                alt.Tooltip("lease_end:T", title="Expires", format="%b %d, %Y"),
                alt.Tooltip("urgency_tier:N", title="Urgency"),
            ],
        )
        .properties(height=300)
        .configure_view(stroke=None, fill="#13131f")
        .configure(background="#13131f")
    )

    st.altair_chart(chart, use_container_width=True)


# ---------------------------------------------------------------------------
# Lease table + Smart callouts
# ---------------------------------------------------------------------------

# Apply filters
filter_sub = sel_submarket if sel_submarket != "All" else None
filter_ll = sel_landlord if sel_landlord != "All" else None

df = get_lease_expirations(
    months_ahead=months_ahead,
    submarket=filter_sub,
    min_sf=sf_range[0] if sf_range[0] > 0 else None,
    max_sf=sf_range[1] if sf_range[1] < 500000 else None,
    landlord=filter_ll,
)

# Region filter: if a region is selected but no specific submarket, filter to region's subs
if sel_region != "All Illinois" and filter_sub is None and not df.empty:
    df = df[df["submarket"].isin(region_subs)]

left, right = st.columns([3, 1])

with left:
    st.markdown("### Lease Expirations")

    if df.empty:
        st.info("No leases match the current filters.")
    else:
        def urgency_badge(tier):
            cfg = URGENCY_CONFIG.get(tier, {"color": "#888", "bg": "rgba(128,128,128,0.1)"})
            return (
                f'<span style="background:{cfg["bg"]};color:{cfg["color"]};'
                f'padding:2px 8px;border-radius:4px;font-size:12px;font-weight:600;">'
                f'{tier}</span>'
            )

        def format_sf(val):
            if pd.isna(val) or val is None:
                return "--"
            return f"{int(val):,}"

        def countdown_badge(days):
            if pd.isna(days):
                return "--"
            days = int(days)
            if days < 0:
                return f'<span style="color:#ff4b4b;font-weight:600;">Expired</span>'
            months = days / 30.0
            if months < 6:
                color = "#ff4b4b"
            elif months < 12:
                color = "#ff8c00"
            elif months < 18:
                color = "#f9e2af"
            else:
                color = "#4fc3f7"
            return (
                f'<span style="color:{color};font-weight:600;">'
                f'{int(months)}mo ({days}d)</span>'
            )

        # Build display table
        display_rows = []
        for _, row in df.iterrows():
            display_rows.append({
                "Urgency": urgency_badge(row["urgency_tier"]),
                "Countdown": countdown_badge(row["days_to_expiry"]),
                "Company": row["company_name"],
                "Building": row.get("building_name") or "--",
                "SF": format_sf(row.get("square_feet")),
                "Submarket": row.get("submarket") or "--",
                "Lease End": row["lease_end"],
                "Landlord": row.get("landlord") or "--",
            })

        display_df = pd.DataFrame(display_rows)
        st.markdown(
            display_df.to_html(escape=False, index=False),
            unsafe_allow_html=True,
        )

with right:
    st.markdown("### Key Insights")

    if not df.empty:
        # Demand concentration by submarket
        sub_demand = (
            df.dropna(subset=["square_feet"])
            .groupby("submarket")
            .agg(count=("id", "size"), total_sf=("square_feet", "sum"))
            .sort_values("total_sf", ascending=False)
        )
        if not sub_demand.empty:
            top = sub_demand.iloc[0]
            st.markdown(
                f'<div style="background:rgba(255,140,0,0.08);border-left:3px solid #ff8c00;'
                f'padding:12px;border-radius:4px;margin-bottom:12px;">'
                f'<div style="color:#ff8c00;font-size:13px;font-weight:700;">'
                f'Demand Concentration</div>'
                f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                f'{int(top["count"])} lease(s) in <b>{top.name}</b> expiring within '
                f'{months_ahead}mo &mdash; {int(top["total_sf"]):,} SF of potential demand</div>'
                f'</div>',
                unsafe_allow_html=True,
            )

        # Largest upcoming expiration
        if "square_feet" in df.columns:
            biggest = df.dropna(subset=["square_feet"]).sort_values("square_feet", ascending=False)
            if not biggest.empty:
                b = biggest.iloc[0]
                st.markdown(
                    f'<div style="background:rgba(255,75,75,0.08);border-left:3px solid #ff4b4b;'
                    f'padding:12px;border-radius:4px;margin-bottom:12px;">'
                    f'<div style="color:#ff4b4b;font-size:13px;font-weight:700;">'
                    f'Largest Upcoming</div>'
                    f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                    f'<b>{b["company_name"]}</b> &mdash; {int(b["square_feet"]):,} SF at '
                    f'{b.get("building_name") or b["building_address"]}<br>'
                    f'Expires {b["lease_end"]}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

        # Critical outreach targets
        critical = df[df["urgency_tier"] == "Critical"]
        if not critical.empty:
            names = critical["company_name"].unique()[:5]
            st.markdown(
                f'<div style="background:rgba(255,75,75,0.08);border-left:3px solid #ff4b4b;'
                f'padding:12px;border-radius:4px;margin-bottom:12px;">'
                f'<div style="color:#ff4b4b;font-size:13px;font-weight:700;">'
                f'Priority Outreach ({len(critical)} leases)</div>'
                f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                + "<br>".join(f"&bull; {n}" for n in names) +
                f'</div></div>',
                unsafe_allow_html=True,
            )

        # Active pipeline
        active = df[df["urgency_tier"] == "Active"]
        if not active.empty:
            active_sf = active["square_feet"].sum()
            st.markdown(
                f'<div style="background:rgba(255,140,0,0.08);border-left:3px solid #ff8c00;'
                f'padding:12px;border-radius:4px;margin-bottom:12px;">'
                f'<div style="color:#ff8c00;font-size:13px;font-weight:700;">'
                f'Active Pipeline</div>'
                f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                f'{len(active)} leases expiring in 6-12 months<br>'
                f'{int(active_sf):,} SF total potential demand</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
    else:
        st.markdown(
            '<div style="color:#888;font-size:13px;">'
            'No data to generate insights. Import leases to get started.</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Market context
# ---------------------------------------------------------------------------

if not df.empty:
    mkt_df = get_lease_with_market_context(months_ahead=months_ahead, submarket=filter_sub)
    has_market_data = not mkt_df.empty and mkt_df["vacancy_rate_pct"].notna().any()

    if has_market_data:
        st.markdown("### Submarket Conditions")
        st.caption("Vacancy, rent, and absorption for submarkets with expiring leases")

        sub_context = (
            mkt_df.dropna(subset=["vacancy_rate_pct"])
            .groupby("submarket")
            .agg(
                leases=("id", "count"),
                total_sf=("square_feet", "sum"),
                vacancy=("vacancy_rate_pct", "first"),
                rent=("asking_rent_psf", "first"),
                absorption=("net_absorption_msf", "first"),
            )
            .sort_values("leases", ascending=False)
        )

        if not sub_context.empty:
            mkt_cols = st.columns(min(len(sub_context), 4))
            for i, (sub_name, row) in enumerate(sub_context.iterrows()):
                col = mkt_cols[i % len(mkt_cols)]
                vacancy_color = "#ff4b4b" if row["vacancy"] < 4 else ("#ff8c00" if row["vacancy"] < 7 else "#a6e3a1")
                col.markdown(
                    f'<div style="background:#1a1a2e;border-radius:8px;padding:12px;margin-bottom:8px;">'
                    f'<div style="color:#cdd6f4;font-size:13px;font-weight:700;">{sub_name}</div>'
                    f'<div style="color:#888;font-size:11px;margin-top:4px;">'
                    f'{int(row["leases"])} leases &middot; {int(row["total_sf"]):,} SF</div>'
                    f'<div style="margin-top:8px;">'
                    f'<span style="color:{vacancy_color};font-size:18px;font-weight:700;">'
                    f'{row["vacancy"]:.1f}%</span> '
                    f'<span style="color:#666;font-size:11px;">vacancy</span></div>'
                    f'<div style="color:#888;font-size:11px;margin-top:2px;">'
                    f'${row["rent"]:.2f}/SF asking' if row["rent"] else ''
                    f'</div></div>',
                    unsafe_allow_html=True,
                )


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

st.divider()

exp_c1, exp_c2 = st.columns(2)

with exp_c1:
    csv_data = get_lease_csv(months_ahead=months_ahead, submarket=filter_sub)
    st.download_button(
        label="Download Lease Data (CSV)",
        data=csv_data,
        file_name=f"lease_radar_{date.today().isoformat()}.csv",
        mime="text/csv",
        use_container_width=True,
    )

with exp_c2:
    outreach_csv = get_outreach_csv(urgency_tiers=["Critical", "Active"])
    st.download_button(
        label="Download Outreach List (CSV)",
        data=outreach_csv,
        file_name=f"outreach_list_{date.today().isoformat()}.csv",
        mime="text/csv",
        use_container_width=True,
        help="Critical + Active leases with primary contact info",
    )


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------

with st.expander("Lease Audit Log", expanded=False):
    audit_df = get_lease_audit_log(limit=50)
    if audit_df.empty:
        st.caption("No audit entries yet.")
    else:
        ACTION_ICONS = {
            "created": "🆕", "updated": "✏️", "deleted": "🗑️",
            "signal_fired": "📡", "signal_removed": "🔇", "csv_import": "📥",
        }
        for _, entry in audit_df.iterrows():
            icon = ACTION_ICONS.get(entry.get("action", ""), "📌")
            ts = str(entry.get("created_at", ""))[:16]
            company = entry.get("company_name", "Unknown")
            action = entry.get("action", "")
            detail_parts = []
            if entry.get("field_changed"):
                detail_parts.append(f'{entry["field_changed"]}: {entry.get("old_value", "?")} -> {entry.get("new_value", "?")}')
            elif entry.get("new_value"):
                detail_parts.append(str(entry["new_value"]))
            detail_text = " ".join(detail_parts)
            actor = entry.get("actor", "system")

            st.markdown(
                f'<div style="background:#1e1e2e;border-radius:4px;padding:6px 10px;margin-bottom:3px;font-size:11px;">'
                f'{icon} <span style="color:#cdd6f4;">{company}</span> '
                f'<span style="color:#888;">({action})</span>'
                f'{f" &mdash; {detail_text}" if detail_text else ""}'
                f'<br><span style="color:#555;">{ts} &middot; {actor}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# Import History
# ---------------------------------------------------------------------------

with st.expander("Import History", expanded=False):
    runs_df = get_import_runs(limit=10)
    if runs_df.empty:
        st.caption("No import runs yet.")
    else:
        for _, run in runs_df.iterrows():
            run_id = int(run["id"])
            fname = run.get("filename") or "unknown"
            started = str(run.get("started_at", ""))[:16]
            finished = str(run.get("finished_at", ""))[:16] if run.get("finished_at") else "in progress"
            ins = int(run.get("rows_inserted", 0))
            upd = int(run.get("rows_updated", 0))
            fail = int(run.get("rows_failed", 0))
            total = int(run.get("rows_total", 0))

            if fail > 0:
                status_color = "#ff4b4b"
                status_icon = "&#9888;"
            else:
                status_color = "#a6e3a1"
                status_icon = "&#10003;"

            st.markdown(
                f'<div style="background:#1e1e2e;border-left:3px solid {status_color};'
                f'border-radius:4px;padding:8px 12px;margin-bottom:4px;font-size:12px;">'
                f'<span style="color:{status_color};">{status_icon}</span> '
                f'<span style="color:#cdd6f4;font-weight:600;">Run #{run_id}</span> '
                f'<span style="color:#888;">&mdash; {fname}</span><br>'
                f'<span style="color:#888;font-size:11px;">'
                f'{started} &rarr; {finished} &middot; '
                f'{total} rows: {ins} new, {upd} updated, {fail} failed'
                f'</span></div>',
                unsafe_allow_html=True,
            )

            # Drill-down: show errors for this run
            if fail > 0:
                with st.expander(f"Errors for Run #{run_id} ({fail} errors)", expanded=False):
                    errs_df = get_import_errors(run_id)
                    if errs_df.empty:
                        st.caption("No error details recorded.")
                    else:
                        for _, err in errs_df.iterrows():
                            row_num = err.get("row_number", "?")
                            msg = err.get("error_message", "")
                            raw = err.get("raw_row_json", "")
                            st.markdown(
                                f'<div style="background:#2a1a1a;border-radius:4px;'
                                f'padding:6px 10px;margin-bottom:3px;font-size:11px;">'
                                f'<span style="color:#ff4b4b;">Row {row_num}:</span> '
                                f'<span style="color:#cdd6f4;">{msg}</span>'
                                f'</div>',
                                unsafe_allow_html=True,
                            )
                            if raw:
                                st.code(raw, language="json")
