"""
radar/dashboard/pages/8_Regional_Comparison.py

Regional Market Comparison:
  - Side-by-side region cards with key metrics
  - Lead activity by region (bar chart)
  - Signal density heat map
  - Supply pipeline comparison
  - Lease expiration exposure by region
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st

from radar.config import MARKET_REGIONS, ILLINOIS_MARKETS, SUBMARKET_TO_REGION
from radar.db.database import init_db, get_connection

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Regional Comparison | Radar",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="expanded",
)

init_db()

# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300)
def load_region_stats() -> pd.DataFrame:
    """Aggregate key stats per region from leads, signals, developments, leases."""
    with get_connection() as conn:
        rows = []
        for region in MARKET_REGIONS:
            subs = ILLINOIS_MARKETS[region]
            sub_placeholders = ",".join(["?"] * len(subs))

            # Lead counts and avg score
            lead_row = conn.execute(
                f"""
                SELECT COUNT(*) AS lead_count,
                       COALESCE(AVG(l.score), 0) AS avg_score,
                       COALESCE(SUM(l.signal_count), 0) AS total_signals
                FROM leads l
                WHERE l.target_submarket IN ({sub_placeholders})
                   OR l.market_region = ?
                """,
                (*subs, region),
            ).fetchone()

            # Development pipeline
            dev_row = conn.execute(
                f"""
                SELECT COUNT(*) AS dev_count,
                       COALESCE(SUM(square_feet), 0) AS pipeline_sf
                FROM developments
                WHERE status IN ('under_construction', 'approved', 'filed')
                  AND (submarket IN ({sub_placeholders}) OR market_region = ?)
                """,
                (*subs, region),
            ).fetchone()

            # Lease expirations within 24 months
            lease_row = conn.execute(
                f"""
                SELECT COUNT(*) AS lease_count,
                       COALESCE(SUM(square_feet), 0) AS expiring_sf
                FROM lease_expirations
                WHERE submarket IN ({sub_placeholders})
                  AND lease_end BETWEEN DATE('now') AND DATE('now', '+24 months')
                """,
                subs,
            ).fetchone()

            # Market metrics (latest report)
            metric_row = conn.execute(
                f"""
                SELECT sm.vacancy_rate_pct, sm.asking_rent_psf, sm.net_absorption_msf
                FROM submarket_metrics sm
                JOIN market_reports mr ON mr.id = sm.report_id
                WHERE sm.submarket = 'OVERALL'
                  AND sm.market_region = ?
                ORDER BY mr.quarter DESC
                LIMIT 1
                """,
                (region,),
            ).fetchone()

            rows.append({
                "region": region,
                "submarkets": len(subs),
                "lead_count": lead_row["lead_count"],
                "avg_score": round(lead_row["avg_score"], 1),
                "total_signals": lead_row["total_signals"],
                "dev_count": dev_row["dev_count"],
                "pipeline_sf": dev_row["pipeline_sf"],
                "lease_count": lease_row["lease_count"],
                "expiring_sf": lease_row["expiring_sf"],
                "vacancy_pct": metric_row["vacancy_rate_pct"] if metric_row else None,
                "rent_psf": metric_row["asking_rent_psf"] if metric_row else None,
                "absorption_msf": metric_row["net_absorption_msf"] if metric_row else None,
            })

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.markdown(
    '<h1 style="margin-bottom:0;">Regional Market Comparison</h1>',
    unsafe_allow_html=True,
)
st.markdown(
    '<p style="color:#888;margin-top:0;">Side-by-side view of all 12 Illinois industrial regions</p>',
    unsafe_allow_html=True,
)

df = load_region_stats()

# ---------------------------------------------------------------------------
# Region overview cards
# ---------------------------------------------------------------------------

st.markdown("### Region Overview")

# Show top regions in rows of 4
for row_start in range(0, len(df), 4):
    cols = st.columns(4)
    for col, (_, r) in zip(cols, df.iloc[row_start:row_start + 4].iterrows()):
        # Color intensity by lead count
        if r["lead_count"] >= 10:
            border_color = "#ff4b4b"
        elif r["lead_count"] >= 5:
            border_color = "#ff8c00"
        elif r["lead_count"] >= 1:
            border_color = "#f9e2af"
        else:
            border_color = "#333"

        vacancy_str = f'{r["vacancy_pct"]:.1f}%' if r["vacancy_pct"] is not None else "--"
        rent_str = f'${r["rent_psf"]:.2f}' if r["rent_psf"] is not None else "--"

        col.markdown(
            f'<div style="background:#1e1e2e;border-top:3px solid {border_color};'
            f'border-radius:8px;padding:16px;margin-bottom:8px;">'
            f'<div style="color:#cdd6f4;font-weight:700;font-size:15px;">{r["region"]}</div>'
            f'<div style="color:#555;font-size:11px;margin-bottom:8px;">'
            f'{r["submarkets"]} submarket{"s" if r["submarkets"] > 1 else ""}</div>'
            f'<div style="display:flex;justify-content:space-between;margin-top:4px;">'
            f'  <div style="text-align:center;">'
            f'    <div style="color:#ff8c00;font-size:20px;font-weight:800;">{r["lead_count"]}</div>'
            f'    <div style="color:#666;font-size:10px;">Leads</div>'
            f'  </div>'
            f'  <div style="text-align:center;">'
            f'    <div style="color:#4fc3f7;font-size:20px;font-weight:800;">{r["dev_count"]}</div>'
            f'    <div style="color:#666;font-size:10px;">Projects</div>'
            f'  </div>'
            f'  <div style="text-align:center;">'
            f'    <div style="color:#a6e3a1;font-size:20px;font-weight:800;">{r["lease_count"]}</div>'
            f'    <div style="color:#666;font-size:10px;">Leases</div>'
            f'  </div>'
            f'</div>'
            f'<div style="display:flex;justify-content:space-between;margin-top:8px;'
            f'padding-top:8px;border-top:1px solid #333;">'
            f'  <span style="color:#888;font-size:11px;">Vac: {vacancy_str}</span>'
            f'  <span style="color:#888;font-size:11px;">Rent: {rent_str}</span>'
            f'  <span style="color:#888;font-size:11px;">Avg: {r["avg_score"]:.0f}pts</span>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

st.write("")

# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

chart_left, chart_right = st.columns(2)

with chart_left:
    st.markdown("### Lead Activity by Region")
    active_df = df[df["lead_count"] > 0].sort_values("lead_count", ascending=False)
    if active_df.empty:
        st.info("No leads tracked yet. Run the pipeline to populate.")
    else:
        bar = (
            alt.Chart(active_df)
            .mark_bar(cornerRadiusEnd=4, color="#ff8c00")
            .encode(
                y=alt.Y("region:N", title=None, sort="-x",
                         axis=alt.Axis(labelColor="#cdd6f4")),
                x=alt.X("lead_count:Q", title="Active Leads",
                         axis=alt.Axis(labelColor="#888")),
                tooltip=[
                    alt.Tooltip("region:N", title="Region"),
                    alt.Tooltip("lead_count:Q", title="Leads"),
                    alt.Tooltip("avg_score:Q", title="Avg Score", format=".0f"),
                ],
            )
            .properties(height=300)
            .configure_view(stroke=None, fill="#13131f")
            .configure(background="#13131f")
        )
        st.altair_chart(bar, use_container_width=True)

with chart_right:
    st.markdown("### Supply Pipeline by Region")
    pipeline_df = df[df["pipeline_sf"] > 0].sort_values("pipeline_sf", ascending=False)
    if pipeline_df.empty:
        st.info("No development pipeline data. Add projects via Development Pipeline.")
    else:
        pipeline_df["pipeline_msf"] = pipeline_df["pipeline_sf"] / 1_000_000
        bar2 = (
            alt.Chart(pipeline_df)
            .mark_bar(cornerRadiusEnd=4, color="#4fc3f7")
            .encode(
                y=alt.Y("region:N", title=None, sort="-x",
                         axis=alt.Axis(labelColor="#cdd6f4")),
                x=alt.X("pipeline_msf:Q", title="Pipeline (M SF)",
                         axis=alt.Axis(labelColor="#888", format=".1f")),
                tooltip=[
                    alt.Tooltip("region:N", title="Region"),
                    alt.Tooltip("dev_count:Q", title="Projects"),
                    alt.Tooltip("pipeline_msf:Q", title="M SF", format=".1f"),
                ],
            )
            .properties(height=300)
            .configure_view(stroke=None, fill="#13131f")
            .configure(background="#13131f")
        )
        st.altair_chart(bar2, use_container_width=True)

st.write("")

# ---------------------------------------------------------------------------
# Lease exposure
# ---------------------------------------------------------------------------

st.markdown("### Lease Expiration Exposure by Region")

lease_df = df[df["lease_count"] > 0].sort_values("expiring_sf", ascending=False)
if lease_df.empty:
    st.info("No lease data. Import leases via the Lease Radar page.")
else:
    lease_df["expiring_ksf"] = lease_df["expiring_sf"] / 1000
    bar3 = (
        alt.Chart(lease_df)
        .mark_bar(cornerRadiusEnd=4, color="#a6e3a1")
        .encode(
            y=alt.Y("region:N", title=None, sort="-x",
                     axis=alt.Axis(labelColor="#cdd6f4")),
            x=alt.X("expiring_ksf:Q", title="Expiring SF (K)",
                     axis=alt.Axis(labelColor="#888", format=",.0f")),
            tooltip=[
                alt.Tooltip("region:N", title="Region"),
                alt.Tooltip("lease_count:Q", title="Leases"),
                alt.Tooltip("expiring_ksf:Q", title="K SF", format=",.0f"),
            ],
        )
        .properties(height=250)
        .configure_view(stroke=None, fill="#13131f")
        .configure(background="#13131f")
    )
    st.altair_chart(bar3, use_container_width=True)

st.write("")

# ---------------------------------------------------------------------------
# Comparison table
# ---------------------------------------------------------------------------

st.markdown("### Full Comparison Table")

def fmt_sf(val):
    if val == 0:
        return "--"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    return f"{val / 1000:.0f}K"

header_html = "".join(
    f'<th style="padding:10px 12px;text-align:{align};background:#0e0e1a;'
    f'color:#888;font-size:11px;text-transform:uppercase;letter-spacing:.06em;'
    f'border-bottom:2px solid #333;">{h}</th>'
    for h, align in [
        ("Region", "left"), ("Subs", "center"), ("Leads", "center"),
        ("Avg Score", "center"), ("Signals", "center"),
        ("Projects", "center"), ("Pipeline SF", "right"),
        ("Leases", "center"), ("Expiring SF", "right"),
        ("Vacancy", "right"), ("Rent", "right"),
    ]
)

rows_html = ""
for i, (_, r) in enumerate(df.iterrows()):
    bg = "#1a1a2e" if i % 2 == 0 else "#13131f"
    vacancy_str = f'{r["vacancy_pct"]:.1f}%' if r["vacancy_pct"] is not None else "--"
    rent_str = f'${r["rent_psf"]:.2f}' if r["rent_psf"] is not None else "--"
    rows_html += (
        f'<tr style="background:{bg};border-bottom:1px solid #222;">'
        f'<td style="padding:10px 12px;font-weight:600;color:#e0e0f0;">{r["region"]}</td>'
        f'<td style="padding:10px 12px;text-align:center;color:#888;">{r["submarkets"]}</td>'
        f'<td style="padding:10px 12px;text-align:center;color:#ff8c00;font-weight:700;">{r["lead_count"]}</td>'
        f'<td style="padding:10px 12px;text-align:center;color:#cdd6f4;">{r["avg_score"]:.0f}</td>'
        f'<td style="padding:10px 12px;text-align:center;color:#cdd6f4;">{r["total_signals"]}</td>'
        f'<td style="padding:10px 12px;text-align:center;color:#4fc3f7;">{r["dev_count"]}</td>'
        f'<td style="padding:10px 12px;text-align:right;color:#4fc3f7;">{fmt_sf(r["pipeline_sf"])}</td>'
        f'<td style="padding:10px 12px;text-align:center;color:#a6e3a1;">{r["lease_count"]}</td>'
        f'<td style="padding:10px 12px;text-align:right;color:#a6e3a1;">{fmt_sf(r["expiring_sf"])}</td>'
        f'<td style="padding:10px 12px;text-align:right;color:#cdd6f4;">{vacancy_str}</td>'
        f'<td style="padding:10px 12px;text-align:right;color:#cdd6f4;">{rent_str}</td>'
        f'</tr>'
    )

st.markdown(
    f'<div style="overflow-x:auto;border-radius:8px;border:1px solid #222;">'
    f'<table style="width:100%;border-collapse:collapse;">'
    f'<thead><tr>{header_html}</tr></thead>'
    f'<tbody>{rows_html}</tbody></table></div>',
    unsafe_allow_html=True,
)
