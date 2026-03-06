"""
radar/dashboard/pages/10_Hiring_Surge.py

Hiring Surge Intelligence:
  - Surge summary table: companies with active HIRING_SURGE, sorted by V30 desc
  - Surge trend chart: daily posting counts over 90 days with V7 rolling average
  - Surge vs baseline chart: current V30 vs 90-day baseline weekly average
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st

from radar.db.database import init_db
from radar.dashboard.queries import get_surge_signals, get_daily_rollup_chart

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Hiring Surge | Radar",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Dark theme
st.markdown("""
<style>
    .block-container { padding-top: 1.5rem; }
    .stMetric { background: rgba(255,255,255,0.03); border-radius: 8px; padding: 12px; }
    div[data-testid="stMetricValue"] { font-size: 2rem; }
</style>
""", unsafe_allow_html=True)

init_db()

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.title("Hiring Surge Intelligence")
st.caption(
    "Velocity-based surge detection: flags companies with anomalous hiring "
    "acceleration (MoM >= 30% or z-score >= 2.0 with V30 >= 5 postings)."
)

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------

df = get_surge_signals(limit=100)

if df.empty:
    st.info(
        "No HIRING_SURGE signals detected yet. "
        "Run the full pipeline: `python main.py --full-run`"
    )
    st.stop()

# ---------------------------------------------------------------------------
# Hero metrics
# ---------------------------------------------------------------------------

col1, col2, col3, col4 = st.columns(4)
col1.metric("Companies with Surge", len(df["company_id"].unique()))
col2.metric("Total Surge Signals", len(df))
col3.metric("Avg V30", f"{df['v30'].mean():.0f}" if "v30" in df.columns and df["v30"].notna().any() else "-")
col4.metric(
    "Max MoM Increase",
    f"+{df['mom_pct'].max():.0f}%" if "mom_pct" in df.columns and df["mom_pct"].notna().any() else "-",
)

st.divider()

# ---------------------------------------------------------------------------
# Surge summary table
# ---------------------------------------------------------------------------

st.subheader("Active Surge Signals")

display_cols = ["company_name", "industry", "v30", "mom_pct", "zscore", "velocity", "score", "status", "detected_at"]
available_cols = [c for c in display_cols if c in df.columns]
display = df[available_cols].copy()

rename_map = {
    "company_name": "Company",
    "industry": "Industry",
    "v30": "V30",
    "mom_pct": "MoM %",
    "zscore": "Z-Score",
    "velocity": "Vel/Wk",
    "score": "Lead Score",
    "status": "Status",
    "detected_at": "Detected",
}
display = display.rename(columns={k: v for k, v in rename_map.items() if k in display.columns})

st.dataframe(
    display,
    use_container_width=True,
    hide_index=True,
    column_config={
        "V30": st.column_config.NumberColumn(format="%d"),
        "MoM %": st.column_config.NumberColumn(format="%.0f%%"),
        "Z-Score": st.column_config.NumberColumn(format="%.1f"),
        "Vel/Wk": st.column_config.NumberColumn(format="%.1f"),
        "Lead Score": st.column_config.NumberColumn(format="%.1f"),
    },
)

# ---------------------------------------------------------------------------
# Company drill-down
# ---------------------------------------------------------------------------

st.divider()
st.subheader("Surge Trend Detail")

company_options = df[["company_id", "company_name"]].drop_duplicates()
company_map = dict(zip(company_options["company_name"], company_options["company_id"]))

if company_map:
    selected_name = st.selectbox("Select company", list(company_map.keys()))
    selected_id = company_map[selected_name]

    rollup = get_daily_rollup_chart(selected_id, days=90)

    if rollup.empty:
        st.info(f"No daily rollup data for {selected_name}.")
    else:
        rollup["post_date"] = pd.to_datetime(rollup["post_date"])
        rollup = rollup.sort_values("post_date")

        # V7 rolling average
        rollup["v7_avg"] = rollup["count"].rolling(7, min_periods=1).mean()

        # Daily posting bar chart + V7 line overlay
        base = alt.Chart(rollup).encode(
            x=alt.X("post_date:T", title="Date"),
        )

        bars = base.mark_bar(color="#4fc3f7", opacity=0.6).encode(
            y=alt.Y("count:Q", title="Daily Postings"),
            tooltip=[
                alt.Tooltip("post_date:T", title="Date"),
                alt.Tooltip("count:Q", title="Postings"),
            ],
        )

        line = base.mark_line(color="#00e676", strokeWidth=2.5).encode(
            y=alt.Y("v7_avg:Q", title="7-Day Avg"),
            tooltip=[
                alt.Tooltip("post_date:T", title="Date"),
                alt.Tooltip("v7_avg:Q", title="7-Day Avg", format=".1f"),
            ],
        )

        chart = (bars + line).properties(
            title=f"{selected_name} - Daily Postings (90 days)",
            height=350,
        ).configure_axis(
            labelColor="#999",
            titleColor="#ccc",
            gridColor="rgba(255,255,255,0.05)",
        ).configure_title(color="#eee")

        st.altair_chart(chart, use_container_width=True)

        # Breakdown by type
        st.caption("Posting breakdown (last 90 days)")
        totals = rollup[["wh_count", "mgr_count", "exec_count"]].sum()
        bcol1, bcol2, bcol3 = st.columns(3)
        bcol1.metric("Warehouse Hires", int(totals["wh_count"]))
        bcol2.metric("Manager Hires", int(totals["mgr_count"]))
        bcol3.metric("Executive Hires", int(totals["exec_count"]))

        # Show company's surge metrics from signal detail
        company_signals = df[df["company_id"] == selected_id].iloc[0]
        st.caption("Latest surge metrics")
        mcol1, mcol2, mcol3, mcol4 = st.columns(4)
        mcol1.metric("V30", f"{company_signals.get('v30', '-')}")
        mcol2.metric("MoM", f"+{company_signals.get('mom_pct', 0):.0f}%" if pd.notna(company_signals.get("mom_pct")) else "-")
        mcol3.metric("Z-Score", f"{company_signals.get('zscore', '-')}")
        mcol4.metric("Velocity", f"{company_signals.get('velocity', '-')}/wk" if pd.notna(company_signals.get("velocity")) else "-")
