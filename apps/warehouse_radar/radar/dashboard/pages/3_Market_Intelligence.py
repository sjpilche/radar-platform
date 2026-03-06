"""
radar/dashboard/pages/3_Market_Intelligence.py

Illinois Industrial Market Intelligence:
  - Upload MarketBeat PDF or enter metrics manually
  - Hero snapshot cards with QoQ deltas
  - Submarket comparison table (color-coded)
  - Trend charts across quarters
  - Smart callouts (auto-generated insights)
  - CSV export for presentations
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st
from datetime import datetime

from radar.config import SUBMARKETS, MARKET_REGIONS, ILLINOIS_MARKETS
from radar.db.database import init_db, insert_market_report, upsert_submarket_metrics
from radar.dashboard.queries import (
    get_available_reports,
    get_latest_market_snapshot,
    get_submarket_comparison,
    get_metric_trend,
    get_market_csv,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Market Intelligence | Radar",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

METRIC_CONFIG = {
    "vacancy_rate_pct": {
        "label": "Vacancy Rate",
        "format": "{:.1f}%",
        "delta_suffix": "bps",
        "delta_mult": 100,
        "inverse": True,          # lower = better (green)
        "color": "#4fc3f7",
    },
    "asking_rent_psf": {
        "label": "Asking Rent",
        "format": "${:.2f}/SF",
        "delta_suffix": "",
        "delta_mult": 1,
        "inverse": False,
        "color": "#a6e3a1",
    },
    "net_absorption_msf": {
        "label": "Net Absorption",
        "format": "{:.1f}M SF",
        "delta_suffix": "MSF",
        "delta_mult": 1,
        "inverse": False,
        "color": "#ff8c00",
    },
    "under_construction_msf": {
        "label": "Pipeline",
        "format": "{:.1f}M SF",
        "delta_suffix": "MSF",
        "delta_mult": 1,
        "inverse": False,
        "color": "#ba68c8",
    },
    "rent_growth_yoy_pct": {
        "label": "Rent Growth",
        "format": "{:+.1f}%",
        "delta_suffix": "pp",
        "delta_mult": 1,
        "inverse": False,
        "color": "#ffd54f",
    },
}

HERO_METRICS = [
    "vacancy_rate_pct", "asking_rent_psf", "net_absorption_msf",
    "under_construction_msf", "rent_growth_yoy_pct",
]


# ---------------------------------------------------------------------------
# Sidebar: upload + quarter selector + manual entry
# ---------------------------------------------------------------------------

def render_sidebar() -> tuple[int | None, str]:
    """Render sidebar controls. Returns (selected report_id or None, selected region)."""
    with st.sidebar:
        st.markdown("## 📊 Market Intelligence")
        st.caption("Illinois Industrial Market Data")
        st.divider()

        # --- PDF Upload ---
        st.markdown("### Upload Report")
        uploaded = st.file_uploader(
            "Drop a MarketBeat PDF",
            type=["pdf"],
            help="Cushman & Wakefield, CBRE, JLL, or Colliers",
        )

        publisher = st.selectbox(
            "Publisher",
            ["Cushman & Wakefield", "CBRE", "JLL", "Colliers"],
            index=0,
        )

        if uploaded is not None:
            if st.button("Parse & Import", type="primary", use_container_width=True):
                _handle_pdf_upload(uploaded, publisher)

        st.divider()

        # --- Quarter selector ---
        st.markdown("### Select Quarter")
        df_reports = get_available_reports()
        if df_reports.empty:
            st.info("No reports uploaded yet.")
            # --- Manual entry (always visible when empty) ---
            st.divider()
            st.markdown("### Manual Entry")
            _render_manual_entry()
            return None, "All Illinois"

        report_options = {
            f"{r['quarter']} ({r['publisher']})": int(r["id"])
            for _, r in df_reports.iterrows()
        }
        selected_label = st.selectbox(
            "Report",
            list(report_options.keys()),
        )
        selected_report_id = report_options[selected_label]

        st.caption(f"{len(df_reports)} report(s) in database")

        st.divider()

        # --- Region filter ---
        st.markdown("### Region")
        sel_region = st.selectbox(
            "Market Region",
            ["All Illinois"] + MARKET_REGIONS,
            index=0,
            key="mi_region",
        )

        st.divider()

        # --- Manual entry ---
        _me_subs = ILLINOIS_MARKETS.get(sel_region, SUBMARKETS) if sel_region != "All Illinois" else SUBMARKETS
        with st.expander("Manual Entry"):
            _render_manual_entry(region_subs=_me_subs)

        st.divider()
        st.caption("Lead Board | Company Intelligence")

    return selected_report_id, sel_region


def _handle_pdf_upload(uploaded, publisher: str) -> None:
    """Parse uploaded PDF and insert into database."""
    try:
        from radar.parsers.marketbeat_parser import parse_marketbeat_pdf

        pdf_bytes = uploaded.read()
        with st.spinner("Extracting tables from PDF..."):
            result = parse_marketbeat_pdf(pdf_bytes, publisher=publisher)

        for w in result.get("warnings", []):
            st.warning(w)

        quarter = result.get("quarter")
        if not quarter:
            quarter = st.text_input(
                "Could not detect quarter. Enter manually:",
                placeholder="2025-Q4",
                key="manual_quarter_input",
            )
            if not quarter:
                st.stop()

        report_id = insert_market_report(
            quarter=quarter,
            publisher=publisher,
            source_file=uploaded.name,
        )

        if result.get("overall"):
            upsert_submarket_metrics(
                report_id=report_id,
                submarket="OVERALL",
                **result["overall"],
            )

        count = 0
        for sm in result.get("submarkets", []):
            submarket_name = sm.pop("submarket")
            upsert_submarket_metrics(
                report_id=report_id,
                submarket=submarket_name,
                **sm,
            )
            count += 1

        st.success(
            f"Imported {quarter} ({publisher}): "
            f"{'overall + ' if result.get('overall') else ''}"
            f"{count} submarkets"
        )
        st.cache_data.clear()
        st.rerun()

    except ImportError:
        st.error("pdfplumber not installed. Run: pip install pdfplumber>=0.10.0")
    except Exception as e:
        st.error(f"Parse error: {e}")


def _render_manual_entry(region_subs: list[str] | None = None) -> None:
    """Manual metric entry form for brokers without PDFs."""
    subs = region_subs if region_subs is not None else SUBMARKETS
    quarter = st.text_input("Quarter", placeholder="2026-Q1", key="me_quarter")
    submarket = st.selectbox(
        "Submarket",
        ["OVERALL"] + subs,
        key="me_submarket",
    )

    col1, col2 = st.columns(2)
    with col1:
        vacancy = st.number_input("Vacancy %", 0.0, 100.0, step=0.1, key="me_vac")
        absorption = st.number_input("Absorption (MSF)", step=0.1, key="me_abs")
        construction = st.number_input("Under Construction (MSF)", step=0.1, key="me_con")
        deliveries = st.number_input("Deliveries (MSF)", step=0.1, key="me_del")
    with col2:
        rent = st.number_input("Asking Rent ($/SF)", step=0.01, key="me_rent")
        direct_vac = st.number_input("Direct Vacancy %", 0.0, 100.0, step=0.1, key="me_dvac")
        rent_growth = st.number_input("Rent Growth YoY %", step=0.1, key="me_rg")
        inventory = st.number_input("Inventory (MSF)", step=0.1, key="me_inv")

    if st.button("Save", key="me_save", use_container_width=True):
        if not quarter:
            st.error("Quarter is required.")
            return
        report_id = insert_market_report(quarter=quarter, publisher="Manual")
        upsert_submarket_metrics(
            report_id=report_id,
            submarket=submarket,
            vacancy_rate_pct=vacancy or None,
            net_absorption_msf=absorption or None,
            under_construction_msf=construction or None,
            deliveries_msf=deliveries or None,
            asking_rent_psf=rent or None,
            direct_vacancy_pct=direct_vac or None,
            rent_growth_yoy_pct=rent_growth or None,
            total_inventory_msf=inventory or None,
        )
        st.success(f"Saved {submarket} for {quarter}")
        st.cache_data.clear()
        st.rerun()


# ---------------------------------------------------------------------------
# Hero snapshot cards
# ---------------------------------------------------------------------------

def render_hero_cards() -> None:
    """Big metric cards with QoQ delta arrows."""
    df = get_latest_market_snapshot()
    if df.empty:
        return

    current = df.iloc[0]
    prior = df.iloc[1] if len(df) > 1 else None

    cols = st.columns(len(HERO_METRICS))
    for col, metric_key in zip(cols, HERO_METRICS):
        cfg = METRIC_CONFIG[metric_key]
        val = current.get(metric_key)

        if val is None or pd.isna(val):
            col.markdown(
                f'<div style="background:#1e1e2e;border-radius:8px;padding:16px;text-align:center;">'
                f'<div style="color:#555;font-size:24px;font-weight:800;">--</div>'
                f'<div style="color:#888;font-size:12px;">{cfg["label"]}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            continue

        formatted = cfg["format"].format(val)

        # Calculate delta vs prior quarter
        delta_html = ""
        if prior is not None:
            prior_val = prior.get(metric_key)
            if prior_val is not None and not pd.isna(prior_val) and prior_val != 0:
                raw_delta = val - prior_val
                delta_display = raw_delta * cfg["delta_mult"]

                if cfg["inverse"]:
                    arrow_color = "#a6e3a1" if raw_delta < 0 else "#ff4b4b"
                    arrow = "\u2193" if raw_delta < 0 else "\u2191"
                else:
                    arrow_color = "#a6e3a1" if raw_delta > 0 else "#ff4b4b"
                    arrow = "\u2191" if raw_delta > 0 else "\u2193"

                if abs(delta_display) < 0.1:
                    arrow = "\u2192"
                    arrow_color = "#888"

                delta_html = (
                    f'<div style="color:{arrow_color};font-size:13px;'
                    f'font-weight:600;margin-top:4px;">'
                    f'{arrow} {abs(delta_display):.1f}{cfg["delta_suffix"]} QoQ</div>'
                )

        col.markdown(
            f'<div style="background:#1e1e2e;border-top:3px solid {cfg["color"]};'
            f'border-radius:8px;padding:16px;text-align:center;">'
            f'<div style="color:{cfg["color"]};font-size:28px;font-weight:800;line-height:1;">'
            f'{formatted}</div>'
            f'<div style="color:#888;font-size:12px;margin-top:4px;">{cfg["label"]}</div>'
            f'{delta_html}'
            f'</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Submarket comparison table
# ---------------------------------------------------------------------------

def _cell_color(value: float, metric: str, all_values: pd.Series) -> str:
    """Return background color for a cell based on where value falls in range."""
    if pd.isna(value) or all_values.empty:
        return "transparent"

    vmin, vmax = all_values.min(), all_values.max()
    if vmax == vmin:
        return "transparent"

    norm = (value - vmin) / (vmax - vmin)

    inverse_metrics = {"vacancy_rate_pct", "direct_vacancy_pct"}
    if metric in inverse_metrics:
        norm = 1.0 - norm

    if norm >= 0.5:
        t = (norm - 0.5) * 2
        return f"rgba(166, 227, 161, {t * 0.25})"
    else:
        t = (0.5 - norm) * 2
        return f"rgba(255, 75, 75, {t * 0.25})"


def render_submarket_table(report_id: int, region_subs: list[str] | None = None) -> None:
    """Submarket comparison with color-coded performance cells."""
    df = get_submarket_comparison(report_id)
    if region_subs and not df.empty:
        df = df[df["submarket"].isin(region_subs + ["OVERALL"])]
    if df.empty:
        st.info("No submarket data for this report. Add submarkets via Manual Entry.")
        return

    st.subheader("Submarket Comparison")

    display_cols = {
        "submarket":              ("Submarket",    None),
        "vacancy_rate_pct":       ("Vacancy %",    "{:.1f}%"),
        "net_absorption_msf":     ("Absorption",   "{:.2f}"),
        "asking_rent_psf":        ("Rent $/SF",    "${:.2f}"),
        "under_construction_msf": ("Pipeline",     "{:.1f}"),
        "rent_growth_yoy_pct":    ("Rent Growth",  "{:+.1f}%"),
    }

    # Build HTML table
    header_html = ""
    for col_key, (label, _) in display_cols.items():
        align = "left" if col_key == "submarket" else "right"
        header_html += (
            f'<th style="padding:10px 12px;text-align:{align};'
            f'background:#0e0e1a;color:#888;font-size:11px;text-transform:uppercase;'
            f'letter-spacing:.06em;border-bottom:2px solid #333;">{label}</th>'
        )

    rows_html = ""
    for i, (_, row) in enumerate(df.iterrows()):
        bg = "#1a1a2e" if i % 2 == 0 else "#13131f"
        row_html = ""
        for col_key, (_, fmt) in display_cols.items():
            val = row.get(col_key)
            if col_key == "submarket":
                row_html += (
                    f'<td style="padding:10px 12px;font-weight:600;color:#e0e0f0;'
                    f'background:{bg};">{val}</td>'
                )
            else:
                cell_bg = _cell_color(val, col_key, df[col_key].dropna()) if col_key in df.columns else "transparent"
                if val is not None and not pd.isna(val) and fmt:
                    formatted = fmt.format(val)
                else:
                    formatted = "--"
                row_html += (
                    f'<td style="padding:10px 12px;text-align:right;color:#cdd6f4;'
                    f'background:{cell_bg};font-variant-numeric:tabular-nums;">'
                    f'{formatted}</td>'
                )
        rows_html += f'<tr style="border-bottom:1px solid #222;">{row_html}</tr>'

    st.markdown(
        f'<div style="overflow-x:auto;border-radius:8px;border:1px solid #222;">'
        f'<table style="width:100%;border-collapse:collapse;">'
        f'<thead><tr>{header_html}</tr></thead>'
        f'<tbody>{rows_html}</tbody></table></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Trend charts
# ---------------------------------------------------------------------------

def render_trend_charts() -> None:
    """Altair line charts for key metrics across quarters."""
    st.subheader("Market Trends")

    metric_tabs = st.tabs(["Vacancy", "Rents", "Absorption", "Pipeline"])

    chart_configs = [
        ("vacancy_rate_pct",       "Vacancy Rate (%)",         metric_tabs[0]),
        ("asking_rent_psf",        "Asking Rent ($/SF/Yr)",    metric_tabs[1]),
        ("net_absorption_msf",     "Net Absorption (MSF)",     metric_tabs[2]),
        ("under_construction_msf", "Under Construction (MSF)", metric_tabs[3]),
    ]

    for metric, y_title, tab in chart_configs:
        with tab:
            df = get_metric_trend(metric, n_quarters=8)
            if df.empty:
                st.info(f"Not enough data for {y_title} trend. Upload multiple quarters.")
                continue

            # Separate OVERALL line from submarkets
            df_overall = df[df["submarket"] == "OVERALL"].copy()
            df_subs = df[df["submarket"] != "OVERALL"].copy()

            layers = []

            if not df_subs.empty:
                sub_lines = (
                    alt.Chart(df_subs)
                    .mark_line(strokeWidth=1.5, opacity=0.6, strokeDash=[4, 4])
                    .encode(
                        x=alt.X("quarter:N", title="Quarter",
                                 sort=None,
                                 axis=alt.Axis(labelColor="#888", titleColor="#888")),
                        y=alt.Y("value:Q", title=y_title,
                                 axis=alt.Axis(labelColor="#888", titleColor="#888")),
                        color=alt.Color("submarket:N",
                                        legend=alt.Legend(
                                            title="Submarket",
                                            labelColor="#cdd6f4",
                                            titleColor="#888",
                                            orient="bottom",
                                        )),
                        tooltip=[
                            alt.Tooltip("quarter:N", title="Quarter"),
                            alt.Tooltip("submarket:N", title="Submarket"),
                            alt.Tooltip("value:Q", title=y_title, format=".2f"),
                        ],
                    )
                )
                layers.append(sub_lines)

            if not df_overall.empty:
                overall_line = (
                    alt.Chart(df_overall)
                    .mark_line(strokeWidth=3, color="#cdd6f4")
                    .encode(
                        x=alt.X("quarter:N", sort=None),
                        y=alt.Y("value:Q"),
                        tooltip=[
                            alt.Tooltip("quarter:N", title="Quarter"),
                            alt.Tooltip("value:Q", title=f"Market {y_title}", format=".2f"),
                        ],
                    )
                )
                layers.append(overall_line)

            if not layers:
                st.info(f"No data for {y_title}.")
                continue

            chart = layers[0]
            for layer in layers[1:]:
                chart = chart + layer

            chart = (
                chart
                .properties(height=300)
                .configure_view(fill="#13131f", stroke=None)
                .configure(background="#13131f")
                .configure_axis(gridColor="#222", domainColor="#333")
            )

            st.altair_chart(chart, use_container_width=True)


# ---------------------------------------------------------------------------
# Smart callouts — auto-generated insights
# ---------------------------------------------------------------------------

def render_callouts(report_id: int, region_subs: list[str] | None = None) -> None:
    """Generate contextual insights from the data."""
    df = get_submarket_comparison(report_id)
    if region_subs and not df.empty:
        df = df[df["submarket"].isin(region_subs + ["OVERALL"])]
    if df.empty or len(df) < 2:
        return

    st.subheader("Key Insights")

    insights = []

    # Tightest submarket (lowest vacancy)
    vac_col = "vacancy_rate_pct"
    if vac_col in df.columns and df[vac_col].notna().any():
        tightest = df.loc[df[vac_col].idxmin()]
        market_avg = df[vac_col].mean()
        delta_bps = round((market_avg - tightest[vac_col]) * 100)
        insights.append({
            "color": "#a6e3a1",
            "text": f"**Tightest market: {tightest['submarket']}** at "
                    f"{tightest[vac_col]:.1f}% vacancy "
                    f"-- {delta_bps} bps below the {market_avg:.1f}% submarket average",
        })

        # Softest submarket
        softest = df.loc[df[vac_col].idxmax()]
        if softest["submarket"] != tightest["submarket"]:
            insights.append({
                "color": "#ff4b4b",
                "text": f"**Softest market: {softest['submarket']}** at "
                        f"{softest[vac_col]:.1f}% vacancy "
                        f"-- watch for concessions and tenant-favorable deals",
            })

    # Highest rent growth
    rg_col = "rent_growth_yoy_pct"
    if rg_col in df.columns and df[rg_col].notna().any():
        hottest = df.loc[df[rg_col].idxmax()]
        if hottest[rg_col] > 0:
            insights.append({
                "color": "#ffd54f",
                "text": f"**Fastest rent growth: {hottest['submarket']}** at "
                        f"+{hottest[rg_col]:.1f}% YoY "
                        f"-- landlord pricing power is strong here",
            })

    # Most active absorption
    abs_col = "net_absorption_msf"
    if abs_col in df.columns and df[abs_col].notna().any():
        most_active = df.loc[df[abs_col].idxmax()]
        if most_active[abs_col] > 0:
            insights.append({
                "color": "#ff8c00",
                "text": f"**Most active: {most_active['submarket']}** absorbed "
                        f"{most_active[abs_col]:.2f}M SF "
                        f"-- strongest demand signal this quarter",
            })

    # Largest pipeline
    con_col = "under_construction_msf"
    if con_col in df.columns and df[con_col].notna().any():
        biggest_pipe = df.loc[df[con_col].idxmax()]
        if biggest_pipe[con_col] > 0:
            insights.append({
                "color": "#ba68c8",
                "text": f"**Biggest pipeline: {biggest_pipe['submarket']}** with "
                        f"{biggest_pipe[con_col]:.1f}M SF under construction "
                        f"-- new supply may soften rents in 12-18 months",
            })

    # Render insight cards
    for ins in insights:
        st.markdown(
            f'<div style="background:#1e1e2e;border-left:4px solid {ins["color"]};'
            f'border-radius:6px;padding:12px 16px;margin-bottom:8px;">'
            f'<span style="color:#cdd6f4;font-size:13px;">{ins["text"]}</span>'
            f'</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    init_db()

    report_id, sel_region = render_sidebar()

    # Determine region-filtered submarkets
    if sel_region != "All Illinois":
        region_subs = ILLINOIS_MARKETS.get(sel_region, [])
        region_label = sel_region
    else:
        region_subs = SUBMARKETS
        region_label = "Illinois"

    # Header
    hdr_col, export_col = st.columns([4, 1])
    with hdr_col:
        st.markdown(f"# 📊 {region_label} Market Intelligence")
        df_snap = get_latest_market_snapshot()
        if not df_snap.empty:
            quarter = df_snap.iloc[0]["quarter"]
            publisher = df_snap.iloc[0]["publisher"]
            st.caption(f"Latest data: **{quarter}** via {publisher}")
        else:
            st.caption("Upload a MarketBeat PDF or enter data manually to get started.")

    with export_col:
        if report_id:
            st.write("")
            st.write("")
            csv_data = get_market_csv(report_id)
            st.download_button(
                label="Export CSV",
                data=csv_data,
                file_name=f"market_data_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True,
            )

    st.write("")

    if report_id is None:
        st.warning(
            "No market data yet. Upload a MarketBeat PDF from the sidebar, "
            "or use the Manual Entry form to type in numbers."
        )
        return

    # Hero cards
    render_hero_cards()
    st.write("")

    # Two-column: table + insights
    col_table, col_insights = st.columns([3, 1])

    _filter_subs = region_subs if sel_region != "All Illinois" else None
    with col_table:
        render_submarket_table(report_id, region_subs=_filter_subs)

    with col_insights:
        render_callouts(report_id, region_subs=_filter_subs)

    st.write("")

    # Trend charts
    render_trend_charts()


if __name__ == "__main__":
    main()
