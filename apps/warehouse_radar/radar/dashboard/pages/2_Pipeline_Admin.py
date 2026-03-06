"""
radar/dashboard/pages/2_Pipeline_Admin.py

Pipeline control panel and system health view:
  - Run individual pipeline stages or all at once
  - DB table stats and row counts
  - Signal type breakdown bar chart
  - Collection activity over time
  - Processing queue status
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import importlib
import pandas as pd
import altair as alt
import streamlit as st
from datetime import datetime

from radar.db.database import init_db
from radar.dashboard.queries import (
    get_db_stats,
    get_signal_type_breakdown,
    get_pipeline_activity,
    get_signal_activity,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Pipeline Admin | Radar",
    page_icon="⚙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Pipeline stage definitions
# ---------------------------------------------------------------------------

STAGES = [
    {
        "key":    "jsearch",
        "label":  "1 -- Collect Jobs (JSearch API)",
        "desc":   "Fetches warehouse/logistics job postings via JSearch (Google Jobs, Indeed, LinkedIn, Glassdoor).",
        "module": "radar.collectors.jobs.jsearch_collector",
        "func":   "run",
        "writes": "job_listings",
        "icon":   "🔍",
    },
    {
        "key":    "news",
        "label":  "2 — Collect News (Google News RSS)",
        "desc":   "Fetches expansion, funding, and logistics news for Chicago industrial market.",
        "module": "radar.collectors.news.news_collector",
        "func":   "run",
        "writes": "news_mentions",
        "icon":   "📰",
    },
    {
        "key":    "job_proc",
        "label":  "3 — Process Job Listings",
        "desc":   "Classifies job titles into events: warehouse_hire, logistics_exec_hire, warehouse_manager_hire.",
        "module": "radar.processors.job_processor",
        "func":   "run",
        "writes": "company_events",
        "icon":   "⚙️",
    },
    {
        "key":    "news_proc",
        "label":  "4 — Process News Mentions",
        "desc":   "Classifies headlines into events: expansion_announced, market_entry, funding_raised.",
        "module": "radar.processors.news_processor",
        "func":   "run",
        "writes": "company_events",
        "icon":   "⚙️",
    },
    {
        "key":    "hiring_sig",
        "label":  "5 — Detect Hiring Signals",
        "desc":   "Fires HIRING_SPIKE, LOGISTICS_EXECUTIVE_HIRE, WAREHOUSE_MANAGER_HIRE signals.",
        "module": "radar.signals.hiring_signals",
        "func":   "run",
        "writes": "signals",
        "icon":   "📡",
    },
    {
        "key":    "expansion_sig",
        "label":  "6 — Detect Expansion Signals",
        "desc":   "Fires DISTRIBUTION_EXPANSION, NEW_MARKET_ENTRY, FUNDING_ROUND, GROWTH_FUNDING signals.",
        "module": "radar.signals.expansion_signals",
        "func":   "run",
        "writes": "signals",
        "icon":   "📡",
    },
    {
        "key":    "scorer",
        "label":  "7 — Score Leads",
        "desc":   "Computes weighted decay-adjusted scores. Upserts leads table.",
        "module": "radar.scoring.lead_scoring",
        "func":   "run",
        "writes": "leads",
        "icon":   "🏆",
    },
]


def run_stage(stage: dict) -> tuple[int, str | None]:
    """Run one pipeline stage. Returns (result_count, error_message)."""
    try:
        mod    = importlib.import_module(stage["module"])
        result = getattr(mod, stage["func"])()
        return (result or 0, None)
    except Exception as e:
        return (0, str(e))


# ---------------------------------------------------------------------------
# Sidebar: run all
# ---------------------------------------------------------------------------

def render_sidebar() -> None:
    with st.sidebar:
        st.markdown("## ⚙️ Pipeline Admin")
        st.divider()

        if st.button("▶ Run Full Pipeline", type="primary", use_container_width=True):
            results = {}
            errors  = {}
            prog    = st.progress(0, text="Starting...")
            for i, stage in enumerate(STAGES):
                prog.progress(i / len(STAGES), text=stage["label"])
                count, err = run_stage(stage)
                results[stage["key"]] = count
                if err:
                    errors[stage["key"]] = err
            prog.progress(1.0, text="Done!")
            st.session_state["pipeline_results"] = results
            st.session_state["pipeline_errors"]  = errors
            st.session_state["pipeline_ran_at"]  = datetime.now().strftime("%b %d %H:%M:%S")
            st.cache_data.clear()
            if errors:
                st.warning(f"Pipeline complete with {len(errors)} error(s).")
            else:
                st.success("Pipeline complete!")
            st.rerun()

        if "pipeline_ran_at" in st.session_state:
            st.caption(f"Last run: {st.session_state['pipeline_ran_at']}")

        st.divider()
        st.caption("← Lead Board for ranked leads")
        st.caption("← Company Intelligence for drilldown")


# ---------------------------------------------------------------------------
# DB stats
# ---------------------------------------------------------------------------

def render_db_stats(stats: dict) -> None:
    st.subheader("Database")

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Companies",    stats["companies"])
    c2.metric("Job Listings", stats["job_listings"],
              delta=f"-{stats['unprocessed_jobs']} pending" if stats["unprocessed_jobs"] else None,
              delta_color="inverse")
    c3.metric("News Mentions", stats["news_mentions"],
              delta=f"-{stats['unprocessed_news']} pending" if stats["unprocessed_news"] else None,
              delta_color="inverse")
    c4.metric("Events",   stats["company_events"])
    c5.metric("Signals",  stats["signals"])
    c6.metric("Leads",    stats["leads"])

    if stats["unprocessed_jobs"] or stats["unprocessed_news"]:
        st.warning(
            f"Processing queue: **{stats['unprocessed_jobs']}** job listings "
            f"and **{stats['unprocessed_news']}** news mentions are unprocessed. "
            f"Run stages 3–4 to process them."
        )
    else:
        st.success("All raw data has been processed. Queue is empty.")


# ---------------------------------------------------------------------------
# Signal breakdown chart
# ---------------------------------------------------------------------------

def render_signal_breakdown(df: pd.DataFrame) -> None:
    st.subheader("Signal Type Breakdown")

    if df.empty:
        st.info("No signals detected yet.")
        return

    SIGNAL_COLORS = {
        "HIRING_SPIKE":                   "#4fc3f7",
        "LOGISTICS_EXECUTIVE_HIRE":       "#ba68c8",
        "WAREHOUSE_MANAGER_HIRE":         "#64b5f6",
        "DISTRIBUTION_EXPANSION":         "#ff8c00",
        "NEW_MARKET_ENTRY":               "#ff4b4b",
        "MANUFACTURING_CAPACITY_INCREASE":"#81c784",
        "FUNDING_ROUND":                  "#ffd54f",
        "GROWTH_FUNDING":                 "#ffb300",
        "LEASE_EXPIRY_KNOWN":             "#ef5350",
    }

    df["color"] = df["signal_type"].map(SIGNAL_COLORS).fillna("#888")

    chart = (
        alt.Chart(df)
        .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
        .encode(
            y=alt.Y(
                "signal_type:N",
                title=None,
                sort="-x",
                axis=alt.Axis(labelColor="#aaa", labelFontSize=12),
            ),
            x=alt.X(
                "total_signals:Q",
                title="Total Signals",
                axis=alt.Axis(labelColor="#888", titleColor="#888"),
            ),
            color=alt.Color(
                "signal_type:N",
                scale=alt.Scale(
                    domain=list(SIGNAL_COLORS.keys()),
                    range=list(SIGNAL_COLORS.values()),
                ),
                legend=None,
            ),
            tooltip=[
                alt.Tooltip("signal_type:N",          title="Signal"),
                alt.Tooltip("total_signals:Q",         title="Count"),
                alt.Tooltip("companies_affected:Q",    title="Companies"),
                alt.Tooltip("avg_weight:Q",            title="Avg Weight", format=".1f"),
            ],
        )
        .properties(height=280)
        .configure_view(fill="#13131f", stroke=None)
        .configure(background="#13131f")
        .configure_axis(gridColor="#222", domainColor="#333")
    )
    st.altair_chart(chart, use_container_width=True)

    # Table view
    with st.expander("Signal breakdown table"):
        display_df = df[["signal_type", "total_signals", "companies_affected", "avg_weight", "latest"]].copy()
        display_df.columns = ["Signal Type", "Total", "Companies", "Avg Weight", "Latest"]
        display_df["Avg Weight"] = display_df["Avg Weight"].round(1)
        st.dataframe(display_df, use_container_width=True, hide_index=True)


# ---------------------------------------------------------------------------
# Collection activity chart
# ---------------------------------------------------------------------------

def render_collection_activity() -> None:
    st.subheader("Collection Activity (Last 30 Days)")

    df = get_pipeline_activity(lookback_days=30)
    if df.empty:
        st.info("No collection activity in the last 30 days.")
        return

    df["day"] = pd.to_datetime(df["day"])

    chart = (
        alt.Chart(df)
        .mark_area(opacity=0.7, interpolate="monotone")
        .encode(
            x=alt.X("day:T", title=None,
                    axis=alt.Axis(format="%b %d", labelColor="#888")),
            y=alt.Y("count:Q", title="Records collected",
                    axis=alt.Axis(labelColor="#888", titleColor="#888")),
            color=alt.Color(
                "type:N",
                scale=alt.Scale(
                    domain=["job_listing", "news_mention"],
                    range=["#4fc3f7", "#ff8c00"],
                ),
                legend=alt.Legend(
                    title=None, labelColor="#cdd6f4", orient="top-right"
                ),
            ),
            tooltip=[
                alt.Tooltip("day:T",    title="Date", format="%b %d"),
                alt.Tooltip("type:N",   title="Type"),
                alt.Tooltip("count:Q",  title="Count"),
            ],
        )
        .properties(height=200)
        .configure_view(fill="#13131f", stroke=None)
        .configure(background="#13131f")
        .configure_axis(gridColor="#222", domainColor="#333")
    )
    st.altair_chart(chart, use_container_width=True)


# ---------------------------------------------------------------------------
# Stage-by-stage controls
# ---------------------------------------------------------------------------

def render_stage_controls() -> None:
    st.subheader("Run Individual Stages")
    st.caption("Use these to re-run a specific stage without running the full pipeline.")

    results = st.session_state.get("pipeline_results", {})
    errors  = st.session_state.get("pipeline_errors",  {})

    for stage in STAGES:
        col_icon, col_info, col_btn, col_result = st.columns([0.3, 3, 1, 1.5])

        with col_icon:
            st.markdown(f"<br>{stage['icon']}", unsafe_allow_html=True)

        with col_info:
            st.markdown(f"**{stage['label']}**")
            st.caption(f"Writes to: `{stage['writes']}`  ·  {stage['desc']}")

        with col_btn:
            st.write("")
            if st.button("Run", key=f"run_{stage['key']}", use_container_width=True):
                with st.spinner(f"Running {stage['label']}..."):
                    count, err = run_stage(stage)
                    if err:
                        st.session_state["pipeline_errors"][stage["key"]] = err
                    else:
                        st.session_state.setdefault("pipeline_results", {})[stage["key"]] = count
                    st.cache_data.clear()
                    st.rerun()

        with col_result:
            st.write("")
            key = stage["key"]
            if key in errors:
                st.markdown(f"<span style='color:#ff4b4b;font-size:12px;'>❌ {errors[key][:40]}</span>", unsafe_allow_html=True)
            elif key in results:
                st.markdown(f"<span style='color:#a6e3a1;font-size:13px;'>✓ {results[key]} rows</span>", unsafe_allow_html=True)

        st.divider()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    init_db()
    render_sidebar()

    st.markdown("# ⚙️ Pipeline Admin")
    st.caption("Monitor system health, run pipeline stages, and inspect data volumes.")
    st.write("")

    stats = get_db_stats()
    render_db_stats(stats)
    st.write("")

    col_left, col_right = st.columns(2)

    with col_left:
        df_signals = get_signal_type_breakdown()
        render_signal_breakdown(df_signals)

    with col_right:
        render_collection_activity()

    st.write("")
    render_stage_controls()


if __name__ == "__main__":
    main()
