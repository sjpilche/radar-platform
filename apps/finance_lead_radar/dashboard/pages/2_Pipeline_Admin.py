"""
dashboard/pages/2_Pipeline_Admin.py

Pipeline control panel and system health:
  - Run individual pipeline stages or all at once
  - DB table row counts
  - Signal type breakdown
  - Collector source breakdown
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent.parent))

import importlib
import streamlit as st
from config import DB_PATH
from radar_core.db.database import get_connection, init_db as core_init_db
from dashboard.app import OPS_CENTER_CSS, PIPELINE_STAGES, SIG_DOT_COLORS, SIGNAL_TAG_CLASS, init_db

st.set_page_config(
    page_title="Pipeline Admin | Finance Lead Radar",
    page_icon="⚙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.html(OPS_CENTER_CSS)

# ---------------------------------------------------------------------------
# Stage definitions for individual runs
# ---------------------------------------------------------------------------

STAGE_GROUPS = [
    {
        "group": "Collectors",
        "icon": "📥",
        "stages": [
            ("job_classifier",      "collectors.job_classifier",      "run", "Classify job CSVs"),
            ("linkedin_collector",  "collectors.linkedin_stub",       "run", "Import LinkedIn CSVs"),
            ("job_posts_collector", "collectors.job_posts_stub",      "run", "Import job postings"),
            ("sec_edgar_collector", "collectors.sec_edgar",           "run", "SEC EDGAR filings"),
            ("news_pr_collector",   "collectors.news_pr",             "run", "News & PR"),
            ("funding_collector",   "collectors.funding",             "run", "Funding data"),
            ("competitive_intel",   "collectors.competitive_intel",   "run", "Competitive intel"),
            ("visitor_intent",      "collectors.visitor_intent",      "run", "Visitor intent"),
            ("filing_monitor",      "collectors.filing_monitor",      "run", "Filing monitor"),
            ("tech_stack",          "collectors.tech_stack",          "run", "Tech stack"),
        ],
    },
    {
        "group": "Signals & Scoring",
        "icon": "📡",
        "stages": [
            ("trigger_signals",      "signals.trigger_signals",      "run", "Detect trigger signals"),
            ("lead_scoring",         "scoring.lead_scoring",         "run", "Score leads"),
            ("icp_scoring",          "scoring.icp_scoring",          "run", "Apply ICP scoring"),
            ("data_cleanup_scoring", "scoring.data_cleanup_scoring", "run", "Data cleanup pain score"),
            ("lead_qualification",  "scoring.lead_qualification",  "run", "Qualify leads for pilot"),
        ],
    },
    {
        "group": "Enrichment",
        "icon": "🔍",
        "stages": [
            ("linkedin_enrichment", "collectors.linkedin_enrichment", "run", "LinkedIn enrichment"),
            ("apollo_enrichment",   "collectors.apollo_enrichment",   "run", "Apollo enrichment"),
            ("email_finder",        "collectors.email_finder",        "run", "Email finder"),
        ],
    },
    {
        "group": "Output",
        "icon": "📤",
        "stages": [
            ("weekly_digest",   "digest.weekly_digest",       "run", "Weekly digest"),
            ("outreach_engine", "outreach.sequence_engine",   "run", "Outreach engine"),
        ],
    },
]


def run_single_stage(module_path, func_name):
    """Run a single pipeline stage. Returns (count, error)."""
    try:
        mod = importlib.import_module(module_path)
        n = getattr(mod, func_name)()
        return (n if isinstance(n, int) else 0, None)
    except Exception as exc:
        return (0, str(exc))


def main():
    init_db()

    with st.sidebar:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:12px;'
            'color:#f59e0b;letter-spacing:1.5px;text-transform:uppercase;">'
            'Pipeline Admin</div>',
            unsafe_allow_html=True,
        )
        st.divider()

        # Full pipeline run
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1px;text-transform:uppercase;margin-bottom:8px;">'
            'Full Pipeline</div>',
            unsafe_allow_html=True,
        )
        if st.button("Run All Stages", type="primary", use_container_width=True):
            bar = st.progress(0, text="Starting...")
            results = {}
            errors = []
            all_stages = []
            for group in STAGE_GROUPS:
                all_stages.extend(group["stages"])
            for i, (key, mod_path, func, label) in enumerate(all_stages):
                bar.progress(i / len(all_stages), text=label)
                count, err = run_single_stage(mod_path, func)
                results[key] = count
                if err:
                    errors.append(f"{key}: {err}")
            bar.progress(1.0, text="Complete!" if not errors else f"Done with {len(errors)} error(s)")
            st.session_state["admin_results"] = results
            st.session_state["admin_errors"] = errors
            st.rerun()

        if "admin_errors" in st.session_state and st.session_state["admin_errors"]:
            for e in st.session_state["admin_errors"][:5]:
                st.caption(f"⚠ {e}")

    # --- Main content ---
    st.markdown(
        '<div style="padding:20px 0 10px 0;">'
        '  <div style="font-family:\'DM Sans\',sans-serif;font-size:28px;font-weight:800;'
        '  color:#f59e0b;letter-spacing:2px;">PIPELINE ADMIN</div>'
        '  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;'
        '  color:#64748b;letter-spacing:3px;text-transform:uppercase;">'
        '  Run stages, view health, monitor data</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    # --- DB Stats ---
    if DB_PATH.exists():
        with get_connection(DB_PATH) as conn:
            tables = {
                "accounts":  conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],
                "leads":     conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0],
                "signals":   conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0],
                "triggers":  conn.execute("SELECT COUNT(*) FROM triggers").fetchone()[0],
                "contacts":  conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],
                "outreach":  conn.execute("SELECT COUNT(*) FROM outreach").fetchone()[0],
            }

            signal_breakdown = conn.execute("""
                SELECT signal_type, COUNT(*) as cnt, SUM(weight) as total_weight
                FROM signals GROUP BY signal_type ORDER BY cnt DESC
            """).fetchall()

            source_breakdown = conn.execute("""
                SELECT source, COUNT(*) as cnt
                FROM triggers GROUP BY source ORDER BY cnt DESC
            """).fetchall()

            pipeline_runs = conn.execute("""
                SELECT stage, status, records, started_at, finished_at, detail
                FROM pipeline_runs ORDER BY started_at DESC LIMIT 20
            """).fetchall()
    else:
        tables = {}
        signal_breakdown = []
        source_breakdown = []
        pipeline_runs = []

    # Table stats
    st.markdown(
        '<div class="section-hdr">'
        '  <div class="section-hdr-title">Database Health</div>'
        '  <div class="section-hdr-line"></div>'
        '</div>',
        unsafe_allow_html=True,
    )

    if tables:
        cols = st.columns(len(tables))
        color_map = {"accounts": "amber", "leads": "red", "signals": "green",
                     "triggers": "cyan", "contacts": "blue", "outreach": "amber"}
        for col, (table, count) in zip(cols, tables.items()):
            clr = color_map.get(table, "amber")
            col.markdown(
                f'<div class="stat-card {clr}">'
                f'  <div class="stat-label">{table}</div>'
                f'  <div class="stat-value {clr}">{count}</div>'
                f'  <div class="stat-delta">rows</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
    else:
        st.info("No database yet. Run the pipeline.")

    st.write("")

    # --- Stage runners ---
    st.markdown(
        '<div class="section-hdr">'
        '  <div class="section-hdr-title">Pipeline Stages</div>'
        '  <div class="section-hdr-line"></div>'
        '</div>',
        unsafe_allow_html=True,
    )

    for group in STAGE_GROUPS:
        st.markdown(
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;'
            f'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin:12px 0 8px 0;">'
            f'{group["icon"]} {group["group"]}</div>',
            unsafe_allow_html=True,
        )

        for key, mod_path, func, label in group["stages"]:
            col_label, col_btn, col_result = st.columns([3, 1, 2])
            with col_label:
                st.markdown(
                    f'<div style="font-size:13px;color:#e2e8f0;padding:6px 0;">{label}</div>'
                    f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;color:#64748b;">'
                    f'{mod_path}</div>',
                    unsafe_allow_html=True,
                )
            with col_btn:
                if st.button("Run", key=f"run_{key}", use_container_width=True):
                    count, err = run_single_stage(mod_path, func)
                    if err:
                        st.session_state[f"result_{key}"] = f"Error: {err}"
                    else:
                        st.session_state[f"result_{key}"] = f"+{count} records"
                    st.rerun()
            with col_result:
                result = st.session_state.get(f"result_{key}", "")
                if result:
                    is_err = result.startswith("Error")
                    color = "#ef4444" if is_err else "#10b981"
                    st.markdown(
                        f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;'
                        f'color:{color};padding:8px 0;">{result}</div>',
                        unsafe_allow_html=True,
                    )

    st.write("")

    # --- Signal breakdown ---
    col_sig, col_src = st.columns(2)

    with col_sig:
        st.markdown(
            '<div class="section-hdr">'
            '  <div class="section-hdr-title">Signal Breakdown</div>'
            '  <div class="section-hdr-line"></div>'
            '</div>',
            unsafe_allow_html=True,
        )
        if signal_breakdown:
            rows_html = ""
            for row in signal_breakdown:
                cls = SIGNAL_TAG_CLASS.get(row["signal_type"], "news")
                color = SIG_DOT_COLORS.get(cls, "#34d399")
                rows_html += (
                    f'<tr style="border-bottom:1px solid #252d3a;">'
                    f'<td style="padding:6px 10px;font-size:12px;color:#e2e8f0;">'
                    f'  <span style="display:inline-block;width:8px;height:8px;border-radius:50%;'
                    f'  background:{color};margin-right:8px;"></span>'
                    f'  {row["signal_type"].replace("_"," ").title()}</td>'
                    f'<td style="padding:6px 10px;font-size:12px;text-align:center;color:#94a3b8;">'
                    f'  {row["cnt"]}</td>'
                    f'<td style="padding:6px 10px;font-size:12px;text-align:right;color:{color};font-weight:600;">'
                    f'  {row["total_weight"]}</td>'
                    f'</tr>'
                )
            st.markdown(
                f'<div class="radar-panel">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'<thead><tr style="background:#141920;">'
                f'<th style="padding:6px 10px;font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'letter-spacing:1.5px;color:#64748b;text-align:left;">SIGNAL TYPE</th>'
                f'<th style="padding:6px 10px;font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'letter-spacing:1.5px;color:#64748b;text-align:center;">COUNT</th>'
                f'<th style="padding:6px 10px;font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'letter-spacing:1.5px;color:#64748b;text-align:right;">TOTAL WEIGHT</th>'
                f'</tr></thead><tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No signals yet.")

    with col_src:
        st.markdown(
            '<div class="section-hdr">'
            '  <div class="section-hdr-title">Collector Sources</div>'
            '  <div class="section-hdr-line"></div>'
            '</div>',
            unsafe_allow_html=True,
        )
        if source_breakdown:
            rows_html = ""
            for row in source_breakdown:
                rows_html += (
                    f'<tr style="border-bottom:1px solid #252d3a;">'
                    f'<td style="padding:6px 10px;font-size:12px;color:#e2e8f0;">{row["source"]}</td>'
                    f'<td style="padding:6px 10px;font-size:12px;text-align:right;color:#06b6d4;font-weight:600;">'
                    f'  {row["cnt"]}</td>'
                    f'</tr>'
                )
            st.markdown(
                f'<div class="radar-panel">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'<thead><tr style="background:#141920;">'
                f'<th style="padding:6px 10px;font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'letter-spacing:1.5px;color:#64748b;text-align:left;">SOURCE</th>'
                f'<th style="padding:6px 10px;font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'letter-spacing:1.5px;color:#64748b;text-align:right;">TRIGGERS</th>'
                f'</tr></thead><tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No triggers yet.")

    # --- Pipeline run log ---
    if pipeline_runs:
        with st.expander(f"Pipeline Run History ({len(pipeline_runs)} runs)"):
            for run in pipeline_runs:
                status_color = "#10b981" if run["status"] == "success" else (
                    "#f59e0b" if run["status"] == "running" else "#ef4444"
                )
                st.markdown(
                    f'`{run["started_at"][:16] if run["started_at"] else "-"}` &nbsp; '
                    f'<span style="color:{status_color};font-weight:600;">{run["status"]}</span> &nbsp; '
                    f'**{run["stage"]}** &nbsp;·&nbsp; '
                    f'{run["records"] or 0} records'
                    f'{" &middot; " + run["detail"] if run["detail"] else ""}',
                    unsafe_allow_html=True,
                )


main()
