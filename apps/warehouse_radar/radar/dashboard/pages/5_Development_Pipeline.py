"""
radar/dashboard/pages/5_Development_Pipeline.py

Industrial Development Pipeline Tracker:
  - Hero cards: Under Construction / Approved / Filed / Rumored
  - Delivery timeline scatter chart
  - Supply pipeline by submarket (stacked bar)
  - Development table with delivery countdown
  - Supply vs Demand cross-reference
  - CSV import + manual entry
  - CSV export
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st
from datetime import date

from radar.config import SUBMARKETS, MARKET_REGIONS, ILLINOIS_MARKETS
from radar.db.database import init_db, upsert_development, update_development_status
from radar.parsers.development_csv_parser import parse_development_csv
from radar.dashboard.queries import (
    get_developments,
    get_development_status_counts,
    get_development_timeline_data,
    get_submarket_supply_pipeline,
    get_supply_demand_match,
    get_unique_developers,
    get_development_stats,
    get_development_csv,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Development Pipeline | Radar",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STATUS_CONFIG = {
    "under_construction": {
        "color": "#ff4b4b", "bg": "rgba(255,75,75,0.12)",
        "icon": "🏗️", "label": "Under Construction",
        "cta": "Call developer NOW",
    },
    "approved": {
        "color": "#ff8c00", "bg": "rgba(255,140,0,0.12)",
        "icon": "✅", "label": "Approved",
        "cta": "Get on the shortlist",
    },
    "filed": {
        "color": "#f9e2af", "bg": "rgba(249,226,175,0.12)",
        "icon": "📋", "label": "Filed / Pending",
        "cta": "Track this project",
    },
    "rumored": {
        "color": "#4fc3f7", "bg": "rgba(79,195,247,0.12)",
        "icon": "👂", "label": "Rumored",
        "cta": "Verify & monitor",
    },
    "delivered": {
        "color": "#a6e3a1", "bg": "rgba(166,227,161,0.12)",
        "icon": "🏢", "label": "Delivered",
        "cta": "Available for lease",
    },
}

STATUS_ORDER = ["under_construction", "approved", "filed", "rumored", "delivered"]

DELIVERY_PHASE_COLORS = {
    "Imminent":  "#ff4b4b",
    "Near-term": "#ff8c00",
    "Mid-term":  "#f9e2af",
    "Long-term": "#4fc3f7",
    "Overdue":   "#ff4b4b",
}

# ---------------------------------------------------------------------------
# Init
# ---------------------------------------------------------------------------

init_db()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("Import Developments")

    # CSV upload
    uploaded = st.file_uploader(
        "Upload CSV (permits, zoning, broker data)",
        type=["csv"],
        help="Column names auto-detected. Needs: project name or address + municipality.",
    )
    if uploaded is not None:
        if st.button("Import CSV", type="primary", use_container_width=True):
            raw = uploaded.read()
            result = parse_development_csv(raw)

            if result["warnings"]:
                for w in result["warnings"]:
                    st.warning(w)

            if result["developments"]:
                imported = 0
                for dev in result["developments"]:
                    did = upsert_development(**dev)
                    if did:
                        imported += 1
                st.success(f"Imported {imported} developments.")
                if result["skipped"]:
                    st.info(f"Skipped {len(result['skipped'])} rows.")
                    with st.expander("Skipped rows"):
                        for s in result["skipped"]:
                            st.text(f"Row {s['row']}: {s['reason']}")
                st.rerun()
            elif not result["warnings"]:
                st.warning("No developments found in CSV.")

    st.divider()
    st.header("Filters")

    # Status filter
    status_opts = ["All"] + [STATUS_CONFIG[s]["label"] for s in STATUS_ORDER if s != "delivered"]
    sel_status_label = st.selectbox("Status", status_opts, index=0)
    status_label_to_key = {v["label"]: k for k, v in STATUS_CONFIG.items()}
    sel_status = status_label_to_key.get(sel_status_label) if sel_status_label != "All" else None

    # Region filter
    sel_region = st.selectbox("Region", ["All Illinois"] + MARKET_REGIONS, index=0)

    # Filter submarket options by selected region
    if sel_region != "All Illinois":
        region_subs = ILLINOIS_MARKETS.get(sel_region, [])
    else:
        region_subs = SUBMARKETS

    # Submarket filter
    sel_submarket = st.selectbox("Submarket", ["All"] + region_subs, index=0)
    sel_submarket = sel_submarket if sel_submarket != "All" else None

    # Developer filter
    developers = get_unique_developers()
    sel_developer = st.selectbox("Developer", ["All"] + developers, index=0)
    sel_developer = sel_developer if sel_developer != "All" else None

    # SF range
    sf_range = st.slider(
        "Square feet range",
        min_value=0,
        max_value=2_000_000,
        value=(0, 2_000_000),
        step=25_000,
        format="%d SF",
    )

    st.divider()

    # Manual entry
    with st.expander("Add Development Manually", expanded=False):
        with st.form("manual_dev", clear_on_submit=True):
            m_name = st.text_input("Project Name *")
            m_developer = st.text_input("Developer")
            m_municipality = st.text_input("Municipality *")
            m_address = st.text_input("Address")
            m_submarket = st.selectbox("Submarket", [""] + region_subs)
            m_sf = st.number_input("Square Feet", min_value=0, step=25000)
            m_type = st.selectbox("Building Type", ["spec", "build_to_suit", "expansion", "redevelopment"])
            m_status = st.selectbox("Status", ["filed", "approved", "under_construction", "rumored"])
            m_delivery = st.date_input("Expected Delivery", value=None)
            m_clear_ht = st.number_input("Clear Height (ft)", min_value=0, step=2, value=0)
            m_docks = st.number_input("Dock Doors", min_value=0, step=1, value=0)
            m_trailers = st.number_input("Trailer Parking", min_value=0, step=5, value=0)
            m_permit = st.text_input("Permit Number")
            m_zoning = st.text_input("Zoning Case")
            m_notes = st.text_area("Notes", height=60)

            submitted = st.form_submit_button("Add Development", type="primary", use_container_width=True)
            if submitted:
                if not m_name or not m_municipality:
                    st.error("Project Name and Municipality are required.")
                else:
                    did = upsert_development(
                        project_name=m_name,
                        developer=m_developer or None,
                        municipality=m_municipality,
                        address=m_address or None,
                        submarket=m_submarket if m_submarket else None,
                        square_feet=m_sf if m_sf > 0 else None,
                        building_type=m_type,
                        status=m_status,
                        expected_delivery=m_delivery,
                        clear_height_ft=m_clear_ht if m_clear_ht > 0 else None,
                        dock_doors=m_docks if m_docks > 0 else None,
                        trailer_parking=m_trailers if m_trailers > 0 else None,
                        permit_number=m_permit or None,
                        zoning_case=m_zoning or None,
                        source="manual",
                        notes=m_notes or None,
                    )
                    st.success(f"Added: {m_name}")
                    st.rerun()


# ---------------------------------------------------------------------------
# Main content
# ---------------------------------------------------------------------------

st.markdown(
    '<h1 style="margin-bottom:0;">Industrial Development Pipeline</h1>',
    unsafe_allow_html=True,
)

stats = get_development_stats()
st.markdown(
    f'<p style="color:#888;margin-top:0;">'
    f'{stats["total"]} active projects tracked  &middot;  '
    f'{stats["under_construction_count"]} under construction '
    f'({stats["under_construction_sf"]:,} SF)  &middot;  '
    f'{stats["approved_count"]} approved ({stats["approved_sf"]:,} SF)</p>',
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Hero cards
# ---------------------------------------------------------------------------

status_df = get_development_status_counts()

hero_statuses = ["under_construction", "approved", "filed", "rumored"]
cols = st.columns(4)

for col, status_key in zip(cols, hero_statuses):
    cfg = STATUS_CONFIG[status_key]
    row = status_df[status_df["status"] == status_key]
    count = int(row["project_count"].iloc[0]) if len(row) else 0
    total_sf = int(row["total_sf"].iloc[0]) if len(row) else 0
    sf_display = f"{total_sf:,} SF" if total_sf else "0 SF"

    col.markdown(
        f'<div style="background:{cfg["bg"]};border-top:3px solid {cfg["color"]};'
        f'border-radius:8px;padding:16px;text-align:center;">'
        f'<div style="color:{cfg["color"]};font-size:36px;font-weight:800;line-height:1;">'
        f'{count}</div>'
        f'<div style="color:{cfg["color"]};font-size:14px;font-weight:600;margin-top:2px;">'
        f'{cfg["icon"]} {cfg["label"]}</div>'
        f'<div style="color:#aaa;font-size:12px;margin-top:4px;">{sf_display}</div>'
        f'<div style="color:#666;font-size:10px;font-style:italic;margin-top:2px;">'
        f'{cfg["cta"]}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Delivery Timeline scatter chart
# ---------------------------------------------------------------------------

st.markdown("### Delivery Timeline")

timeline_df = get_development_timeline_data()

if timeline_df.empty:
    st.info("No development data yet. Import a CSV or add projects manually via the sidebar.")
else:
    timeline_df["expected_delivery"] = pd.to_datetime(timeline_df["expected_delivery"])
    timeline_df["square_feet"] = timeline_df["square_feet"].fillna(50000)
    timeline_df["tooltip_label"] = (
        timeline_df["project_name"] + " (" +
        timeline_df["developer"].fillna("TBD") + ") - " +
        timeline_df["square_feet"].astype(int).apply(lambda x: f"{x:,}") + " SF"
    )

    phase_order = ["Imminent", "Near-term", "Mid-term", "Long-term"]
    phase_colors = [DELIVERY_PHASE_COLORS[p] for p in phase_order]

    color_scale = alt.Scale(domain=phase_order, range=phase_colors)

    chart = (
        alt.Chart(timeline_df)
        .mark_circle(opacity=0.8, stroke="#333", strokeWidth=1)
        .encode(
            x=alt.X("expected_delivery:T", title="Expected Delivery", axis=alt.Axis(
                format="%b %Y", labelColor="#888", titleColor="#cdd6f4",
                gridColor="#333",
            )),
            y=alt.Y("submarket:N", title="Submarket", sort=SUBMARKETS, axis=alt.Axis(
                labelColor="#888", titleColor="#cdd6f4",
            )),
            size=alt.Size("square_feet:Q", title="Square Feet",
                          scale=alt.Scale(range=[100, 1200]),
                          legend=None),
            color=alt.Color("delivery_phase:N", title="Phase",
                            scale=color_scale,
                            legend=alt.Legend(orient="bottom", titleColor="#cdd6f4",
                                             labelColor="#888")),
            tooltip=[
                alt.Tooltip("project_name:N", title="Project"),
                alt.Tooltip("developer:N", title="Developer"),
                alt.Tooltip("municipality:N", title="Municipality"),
                alt.Tooltip("submarket:N", title="Submarket"),
                alt.Tooltip("square_feet:Q", title="SF", format=","),
                alt.Tooltip("expected_delivery:T", title="Delivery", format="%b %Y"),
                alt.Tooltip("status:N", title="Status"),
            ],
        )
        .properties(height=300)
        .configure_view(stroke=None, fill="#13131f")
        .configure(background="#13131f")
    )

    st.altair_chart(chart, use_container_width=True)


# ---------------------------------------------------------------------------
# Supply Pipeline by Submarket + Supply-Demand Match
# ---------------------------------------------------------------------------

col_left, col_right = st.columns([2, 1])

with col_left:
    st.markdown("### Supply Pipeline by Submarket")

    supply_df = get_submarket_supply_pipeline()

    if supply_df.empty:
        st.info("No submarket data available.")
    else:
        # Stacked horizontal bar chart
        supply_long = pd.melt(
            supply_df,
            id_vars=["submarket"],
            value_vars=["under_construction_sf", "approved_sf", "planned_sf"],
            var_name="phase",
            value_name="sf",
        )
        phase_labels = {
            "under_construction_sf": "Under Construction",
            "approved_sf": "Approved",
            "planned_sf": "Filed / Rumored",
        }
        phase_colors_map = {
            "Under Construction": "#ff4b4b",
            "Approved": "#ff8c00",
            "Filed / Rumored": "#f9e2af",
        }
        supply_long["phase_label"] = supply_long["phase"].map(phase_labels)
        supply_long = supply_long[supply_long["sf"] > 0]

        if not supply_long.empty:
            bar = (
                alt.Chart(supply_long)
                .mark_bar(cornerRadiusEnd=3)
                .encode(
                    y=alt.Y("submarket:N", title=None, sort="-x", axis=alt.Axis(
                        labelColor="#cdd6f4", titleColor="#888")),
                    x=alt.X("sf:Q", title="Square Feet", axis=alt.Axis(
                        labelColor="#888", titleColor="#888", format=",.0s")),
                    color=alt.Color("phase_label:N", title="Phase",
                                    scale=alt.Scale(
                                        domain=list(phase_colors_map.keys()),
                                        range=list(phase_colors_map.values())),
                                    legend=alt.Legend(orient="bottom",
                                                     titleColor="#cdd6f4",
                                                     labelColor="#888")),
                    tooltip=[
                        alt.Tooltip("submarket:N", title="Submarket"),
                        alt.Tooltip("phase_label:N", title="Phase"),
                        alt.Tooltip("sf:Q", title="SF", format=","),
                    ],
                )
                .properties(height=250)
                .configure_view(stroke=None, fill="#13131f")
                .configure(background="#13131f")
            )
            st.altair_chart(bar, use_container_width=True)

with col_right:
    st.markdown("### Supply vs Demand")

    match_df = get_supply_demand_match()

    if match_df.empty:
        st.info("Run the full pipeline to see supply-demand matching.")
    else:
        for _, r in match_df.iterrows():
            sub = r["submarket"]
            demand_count = int(r["tenant_demand_count"])
            demand_sf = int(r["tenant_demand_sf"]) if r["tenant_demand_sf"] else 0
            supply_count = int(r["supply_project_count"])
            supply_sf = int(r["supply_pipeline_sf"]) if r["supply_pipeline_sf"] else 0

            # Color-code: more demand than supply = opportunity
            if demand_sf > 0 and supply_sf == 0:
                border_color = "#ff4b4b"
                insight = "Demand with NO supply"
            elif demand_sf > supply_sf and supply_sf > 0:
                border_color = "#ff8c00"
                insight = "Demand exceeds supply"
            elif supply_sf > 0 and demand_sf == 0:
                border_color = "#4fc3f7"
                insight = "Supply seeking tenants"
            else:
                border_color = "#a6e3a1"
                insight = "Balanced"

            st.markdown(
                f'<div style="background:#1e1e2e;border-left:3px solid {border_color};'
                f'border-radius:4px;padding:10px 12px;margin-bottom:8px;">'
                f'<div style="color:#cdd6f4;font-weight:700;font-size:13px;">{sub}</div>'
                f'<div style="display:flex;justify-content:space-between;margin-top:4px;">'
                f'  <span style="color:#ff8c00;font-size:11px;">'
                f'    {demand_count} tenant{"s" if demand_count != 1 else ""}'
                f'    ({demand_sf:,} SF)</span>'
                f'  <span style="color:#4fc3f7;font-size:11px;">'
                f'    {supply_count} project{"s" if supply_count != 1 else ""}'
                f'    ({supply_sf:,} SF)</span>'
                f'</div>'
                f'<div style="color:{border_color};font-size:10px;font-style:italic;'
                f'margin-top:2px;">{insight}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# Development table
# ---------------------------------------------------------------------------

st.markdown("### Development Projects")

df = get_developments(
    status=sel_status,
    submarket=sel_submarket,
    developer=sel_developer,
    min_sf=sf_range[0] if sf_range[0] > 0 else None,
    max_sf=sf_range[1] if sf_range[1] < 2_000_000 else None,
)

# Region filter: if a region is selected but no specific submarket, filter to region's subs
if sel_region != "All Illinois" and sel_submarket is None and not df.empty:
    df = df[df["submarket"].isin(region_subs)]

if df.empty:
    st.info("No developments match the current filters.")
else:
    def status_badge(status_val):
        cfg = STATUS_CONFIG.get(status_val, {"color": "#888", "bg": "rgba(128,128,128,0.1)", "label": status_val})
        return (
            f'<span style="background:{cfg["bg"]};color:{cfg["color"]};'
            f'padding:2px 8px;border-radius:4px;font-size:11px;font-weight:600;">'
            f'{cfg.get("icon", "")} {cfg["label"]}</span>'
        )

    def delivery_badge(days, phase):
        if pd.isna(days) or days is None:
            return '<span style="color:#666;">TBD</span>'
        days = int(days)
        color = DELIVERY_PHASE_COLORS.get(phase, "#888")
        if days <= 0:
            return f'<span style="color:#ff4b4b;font-weight:700;">Overdue</span>'
        months = days / 30.0
        return (
            f'<span style="color:{color};font-weight:600;">'
            f'{int(months)}mo ({days}d)</span>'
        )

    def format_sf(val):
        if pd.isna(val) or val is None:
            return "--"
        return f"{int(val):,}"

    def specs_cell(row):
        parts = []
        if row.get("clear_height_ft") and not pd.isna(row["clear_height_ft"]):
            parts.append(f'{int(row["clear_height_ft"])}ft clear')
        if row.get("dock_doors") and not pd.isna(row["dock_doors"]):
            parts.append(f'{int(row["dock_doors"])} docks')
        if row.get("trailer_parking") and not pd.isna(row["trailer_parking"]):
            parts.append(f'{int(row["trailer_parking"])} trailers')
        return '<br>'.join(parts) if parts else "--"

    # Build display rows
    rows_html = ""
    for i, (_, row) in enumerate(df.iterrows(), 1):
        bg = "#1a1a2e" if i % 2 == 0 else "#13131f"

        project_cell = (
            f'<span style="font-weight:600;color:#e0e0f0;">{row["project_name"]}</span>'
            f'<br><span style="font-size:11px;color:#666;">'
            f'{row.get("developer") or "TBD"} &middot; {row["municipality"]}</span>'
        )

        rows_html += f"""
        <tr style="background:{bg};border-bottom:1px solid #222;">
          <td style="padding:10px 8px;color:#555;font-size:12px;width:32px;">{i}</td>
          <td style="padding:10px 12px;min-width:220px;">{project_cell}</td>
          <td style="padding:10px 12px;width:140px;">{status_badge(row["status"])}</td>
          <td style="padding:10px 12px;width:90px;text-align:right;color:#a6e3a1;font-weight:600;">
            {format_sf(row.get("square_feet"))}</td>
          <td style="padding:10px 12px;width:100px;color:#89b4fa;font-size:12px;">
            {row.get("submarket") or "--"}</td>
          <td style="padding:10px 12px;width:100px;">
            {delivery_badge(row.get("days_to_delivery"), row.get("delivery_phase"))}</td>
          <td style="padding:10px 12px;width:130px;font-size:11px;color:#888;">
            {specs_cell(row)}</td>
          <td style="padding:10px 12px;font-size:11px;color:#666;max-width:200px;">
            {(row.get("notes") or "--")[:100]}</td>
        </tr>"""

    headers = ["#", "Project", "Status", "SF", "Submarket", "Delivery", "Specs", "Notes"]
    header_html = "".join(
        f'<th style="padding:10px 12px;text-align:left;background:#0e0e1a;'
        f'color:#888;font-size:11px;text-transform:uppercase;letter-spacing:.06em;'
        f'border-bottom:2px solid #333;">{h}</th>'
        for h in headers
    )
    st.markdown(
        f'<div style="overflow-x:auto;border-radius:8px;border:1px solid #222;">'
        f'<table style="width:100%;border-collapse:collapse;">'
        f'<thead><tr>{header_html}</tr></thead>'
        f'<tbody>{rows_html}</tbody></table></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Key Insights callout
# ---------------------------------------------------------------------------

if not df.empty:
    st.markdown("### Key Insights")

    insight_cols = st.columns(3)

    # Imminent deliveries
    imminent = df[df["delivery_phase"] == "Imminent"]
    if not imminent.empty:
        with insight_cols[0]:
            names = []
            for _, r in imminent.iterrows():
                names.append(f"&bull; {r['project_name']} ({format_sf(r.get('square_feet'))} SF, {r['municipality']})")
            st.markdown(
                f'<div style="background:rgba(255,75,75,0.08);border-left:3px solid #ff4b4b;'
                f'padding:12px;border-radius:4px;">'
                f'<div style="color:#ff4b4b;font-size:13px;font-weight:700;">'
                f'Delivering in 90 Days ({len(imminent)} projects)</div>'
                f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                + "<br>".join(names[:5])
                + f'</div></div>',
                unsafe_allow_html=True,
            )

    # Biggest projects
    biggest = df.dropna(subset=["square_feet"]).sort_values("square_feet", ascending=False).head(3)
    if not biggest.empty:
        with insight_cols[1]:
            names = []
            for _, r in biggest.iterrows():
                names.append(f"&bull; {r['project_name']} &mdash; {format_sf(r.get('square_feet'))} SF")
            st.markdown(
                f'<div style="background:rgba(255,140,0,0.08);border-left:3px solid #ff8c00;'
                f'padding:12px;border-radius:4px;">'
                f'<div style="color:#ff8c00;font-size:13px;font-weight:700;">'
                f'Largest Projects</div>'
                f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                + "<br>".join(names)
                + f'</div></div>',
                unsafe_allow_html=True,
            )

    # Most active developer
    if "developer" in df.columns:
        dev_counts = df.dropna(subset=["developer"]).groupby("developer").agg(
            count=("id", "size"),
            total_sf=("square_feet", "sum"),
        ).sort_values("total_sf", ascending=False)
        if not dev_counts.empty:
            top_dev = dev_counts.iloc[0]
            with insight_cols[2]:
                st.markdown(
                    f'<div style="background:rgba(79,195,247,0.08);border-left:3px solid #4fc3f7;'
                    f'padding:12px;border-radius:4px;">'
                    f'<div style="color:#4fc3f7;font-size:13px;font-weight:700;">'
                    f'Most Active Developer</div>'
                    f'<div style="color:#cdd6f4;font-size:12px;margin-top:4px;">'
                    f'<b>{dev_counts.index[0]}</b><br>'
                    f'{int(top_dev["count"])} projects &middot; {int(top_dev["total_sf"]):,} SF total'
                    f'</div></div>',
                    unsafe_allow_html=True,
                )


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

st.divider()

csv_data = get_development_csv(status=sel_status, submarket=sel_submarket)
st.download_button(
    label="Download Development Data (CSV)",
    data=csv_data,
    file_name=f"development_pipeline_{date.today().isoformat()}.csv",
    mime="text/csv",
    use_container_width=False,
)
