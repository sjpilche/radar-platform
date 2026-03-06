"""
radar/dashboard/app.py — Lead Board (home page)

Run with:
    streamlit run radar/dashboard/app.py

Answers one question: Who should my brother call today?
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from radar.config import DB_PATH, LEAD_TIERS, MIN_DISPLAY_SCORE, MARKET_REGIONS
from radar.db.database import init_db, update_lead_status, upsert_lead_feedback, get_all_lead_feedback, FEEDBACK_STATUSES
from radar.dashboard.queries import (
    get_ranked_leads,
    get_leads_by_status,
    get_score_distribution,
    get_recently_scored_leads,
    get_last_run_timestamp,
    get_leads_csv,
    get_new_signals_since,
    get_score_movers,
    get_pipeline_health,
    get_todays_call_list,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Doug's Illinois Warehouse World",
    page_icon="🏭",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Global CSS — ops-center dark theme
# ---------------------------------------------------------------------------

st.html("""
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=DM+Sans:wght@300;400;500;600&display=swap" rel="stylesheet">
<style>
  :root {
    --amber: #f59e0b;
    --amber-dim: #b45309;
    --amber-glow: rgba(245,158,11,0.12);
    --green: #10b981;
    --green-dim: #065f46;
    --red: #ef4444;
    --red-dim: #7f1d1d;
    --cyan: #06b6d4;
    --blue: #3b82f6;
    --text: #e2e8f0;
    --text2: #94a3b8;
    --text3: #64748b;
    --panel: #181e27;
    --panel2: #1d2430;
    --border: #252d3a;
    --border2: #2e3847;
    --bg: #0a0c0f;
    --bg2: #0f1318;
    --bg3: #141920;
  }

  /* Main content area */
  .stApp { font-family: 'DM Sans', sans-serif; }

  /* Sidebar styling */
  section[data-testid="stSidebar"] {
    background: var(--bg2) !important;
    border-right: 1px solid var(--border) !important;
  }

  /* Hide Streamlit branding */
  #MainMenu, footer, header[data-testid="stHeader"] { visibility: hidden; height: 0; }

  /* Tab styling */
  .stTabs [data-baseweb="tab-list"] {
    gap: 0;
    border-bottom: 1px solid var(--border);
  }
  .stTabs [data-baseweb="tab"] {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    letter-spacing: 1px;
    text-transform: uppercase;
    color: var(--text3);
    border-bottom: 2px solid transparent;
    padding: 10px 18px;
  }
  .stTabs [data-baseweb="tab"]:hover { color: var(--text2); }
  .stTabs [aria-selected="true"] {
    color: var(--amber) !important;
    border-bottom-color: var(--amber) !important;
  }

  /* Expander styling */
  .streamlit-expanderHeader { font-family: 'DM Sans', sans-serif; }

  /* Custom scrollbar */
  ::-webkit-scrollbar { width: 5px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: var(--border2); border-radius: 3px; }

  /* Stat card component */
  .stat-card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px 16px;
    position: relative;
    overflow: hidden;
    transition: all 0.2s;
  }
  .stat-card:hover { border-color: var(--border2); }
  .stat-card::before {
    content: '';
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 2px;
    opacity: 0;
    transition: opacity 0.2s;
  }
  .stat-card:hover::before { opacity: 1; }
  .stat-card.amber::before { background: var(--amber); }
  .stat-card.red::before { background: var(--red); }
  .stat-card.green::before { background: var(--green); }
  .stat-card.cyan::before { background: var(--cyan); }
  .stat-label {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    color: var(--text3);
    letter-spacing: 1.5px;
    text-transform: uppercase;
    margin-bottom: 8px;
  }
  .stat-value {
    font-size: 28px;
    font-weight: 800;
    line-height: 1;
    color: var(--text);
  }
  .stat-value.amber { color: var(--amber); }
  .stat-value.green { color: var(--green); }
  .stat-value.red { color: var(--red); }
  .stat-value.cyan { color: var(--cyan); }
  .stat-delta {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10px;
    margin-top: 6px;
    color: var(--text3);
  }

  /* Section header */
  .section-hdr {
    display: flex;
    align-items: center;
    gap: 12px;
    margin: 16px 0 12px 0;
  }
  .section-hdr-title {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 1.5px;
    color: var(--text2);
    text-transform: uppercase;
    white-space: nowrap;
  }
  .section-hdr-line { flex: 1; height: 1px; background: var(--border); }
  .section-hdr-meta {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10px;
    color: var(--text3);
    white-space: nowrap;
  }

  /* Score bar */
  .score-cell { display: flex; align-items: center; gap: 10px; min-width: 120px; }
  .score-num {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 13px;
    font-weight: 600;
    width: 32px;
    text-align: right;
  }
  .score-bar-bg {
    flex: 1;
    height: 4px;
    background: var(--border);
    border-radius: 2px;
    overflow: hidden;
  }
  .score-bar-fill {
    height: 100%;
    border-radius: 2px;
    transition: width 0.6s cubic-bezier(0.4,0,0.2,1);
  }

  /* Signal tags */
  .sig-tag {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    padding: 3px 7px;
    border-radius: 3px;
    border: 1px solid;
    white-space: nowrap;
    display: inline-block;
    margin: 1px 2px;
  }
  .sig-tag.hiring { color: #fb923c; border-color: #7c2d12; background: rgba(251,146,60,0.08); }
  .sig-tag.lease { color: #a78bfa; border-color: #4c1d95; background: rgba(167,139,250,0.08); }
  .sig-tag.permit { color: var(--cyan); border-color: #164e63; background: rgba(6,182,212,0.08); }
  .sig-tag.news { color: #34d399; border-color: #064e3b; background: rgba(52,211,153,0.08); }
  .sig-tag.funding { color: #fbbf24; border-color: #78350f; background: rgba(251,191,36,0.08); }
  .sig-tag.warn { color: var(--red); border-color: var(--red-dim); background: rgba(239,68,68,0.08); }
  .sig-tag.growth { color: var(--blue); border-color: #1e3a5f; background: rgba(59,130,246,0.08); }

  /* Status badges */
  .status-badge {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    letter-spacing: 1px;
    padding: 3px 8px;
    border-radius: 3px;
    text-transform: uppercase;
    border: 1px solid;
    display: inline-block;
  }
  .status-badge.hot { color: var(--red); border-color: var(--red-dim); background: rgba(239,68,68,0.08); }
  .status-badge.warm { color: var(--amber); border-color: var(--amber-dim); background: var(--amber-glow); }
  .status-badge.watch { color: var(--text3); border-color: var(--border2); background: transparent; }
  .status-badge.engaged { color: var(--green); border-color: var(--green-dim); background: rgba(16,185,129,0.08); }

  /* Panel component */
  .radar-panel {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    margin-bottom: 12px;
  }
  .radar-panel-header {
    padding: 10px 16px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .radar-panel-title {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1.5px;
    color: var(--text2);
    text-transform: uppercase;
  }
  .radar-panel-body { padding: 14px 16px; }

  /* Signal feed items */
  .signal-item {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--border);
  }
  .signal-item:last-child { border-bottom: none; }
  .signal-dot {
    width: 8px; height: 8px;
    border-radius: 50%;
    margin-top: 4px;
    flex-shrink: 0;
  }
  .signal-dot.hiring { background: #fb923c; }
  .signal-dot.lease { background: #a78bfa; }
  .signal-dot.permit { background: var(--cyan); }
  .signal-dot.news { background: var(--green); }
  .signal-dot.funding { background: #fbbf24; }
  .signal-dot.warn { background: var(--red); }
  .signal-dot.growth { background: var(--blue); }
  .signal-company { font-weight: 500; color: var(--text); font-size: 13px; }
  .signal-desc { color: var(--text3); font-size: 11px; margin-top: 1px; }
  .signal-time {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    color: var(--text3);
    white-space: nowrap;
    flex-shrink: 0;
    margin-left: auto;
  }

  /* Call list card */
  .call-card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-left: 3px solid var(--amber);
    border-radius: 6px;
    padding: 14px 18px;
    margin: 8px 0;
    transition: border-color 0.2s;
  }
  .call-card:hover { border-color: var(--border2); border-left-color: var(--amber); }
  .call-card.hot { border-left-color: var(--red); }
  .call-card.strong { border-left-color: var(--amber); }
  .call-card.medium { border-left-color: var(--cyan); }

  /* Submarket bars */
  .submarket-row {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 10px;
  }
  .submarket-label {
    width: 120px;
    font-size: 12px;
    color: var(--text2);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .submarket-bar-bg {
    flex: 1;
    height: 6px;
    background: var(--border);
    border-radius: 3px;
    overflow: hidden;
  }
  .submarket-bar-fill {
    height: 100%;
    border-radius: 3px;
    background: linear-gradient(90deg, var(--cyan), var(--blue));
  }
  .submarket-count {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10px;
    color: var(--text3);
    width: 24px;
    text-align: right;
  }

  /* Lead table */
  .lead-table { width: 100%; border-collapse: collapse; }
  .lead-table thead th {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    color: var(--text3);
    text-align: left;
    padding: 10px 14px;
    border-bottom: 1px solid var(--border);
    background: var(--bg3);
    white-space: nowrap;
  }
  .lead-table tbody tr {
    border-bottom: 1px solid var(--border);
    transition: background 0.12s;
  }
  .lead-table tbody tr:hover { background: rgba(245,158,11,0.04); }
  .lead-table tbody tr:last-child { border-bottom: none; }
  .lead-table td { padding: 10px 14px; vertical-align: middle; }
  .rank-num {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    color: var(--text3);
  }
  .company-name { font-weight: 500; font-size: 13px; color: var(--text); }
  .company-sub {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10px;
    color: var(--text3);
  }

  /* Home hero section */
  .hero-container {
    padding: 20px 0 10px 0;
  }
  .hero-title {
    font-family: 'DM Sans', sans-serif;
    font-size: 36px;
    font-weight: 800;
    letter-spacing: 2px;
    color: #f59e0b;
    line-height: 1;
    margin-bottom: 4px;
  }
  .hero-subtitle {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    color: var(--text3);
    letter-spacing: 3px;
    text-transform: uppercase;
  }
  .hero-grid {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 14px;
    margin: 24px 0;
  }
  .hero-stat {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 20px;
    position: relative;
    overflow: hidden;
    transition: all 0.3s;
  }
  .hero-stat:hover {
    border-color: var(--border2);
    transform: translateY(-2px);
    box-shadow: 0 8px 24px rgba(0,0,0,0.3);
  }
  .hero-stat::before {
    content: '';
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 3px;
    opacity: 0.7;
    transition: opacity 0.3s;
  }
  .hero-stat:hover::before { opacity: 1; }
  .hero-stat.amber::before { background: linear-gradient(90deg, var(--amber), transparent); }
  .hero-stat.red::before { background: linear-gradient(90deg, var(--red), transparent); }
  .hero-stat.green::before { background: linear-gradient(90deg, var(--green), transparent); }
  .hero-stat.cyan::before { background: linear-gradient(90deg, var(--cyan), transparent); }
  .hero-stat.blue::before { background: linear-gradient(90deg, var(--blue), transparent); }
  .hero-stat-label {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    color: var(--text3);
    letter-spacing: 2px;
    text-transform: uppercase;
    margin-bottom: 10px;
  }
  .hero-stat-value {
    font-size: 38px;
    font-weight: 800;
    line-height: 1;
  }
  .hero-stat-value.amber { color: var(--amber); }
  .hero-stat-value.red { color: var(--red); }
  .hero-stat-value.green { color: var(--green); }
  .hero-stat-value.cyan { color: var(--cyan); }
  .hero-stat-value.blue { color: var(--blue); }
  .hero-stat-delta {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10px;
    color: var(--text3);
    margin-top: 8px;
  }

  /* Quick-action cards */
  .action-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 14px;
    margin: 16px 0;
  }
  .action-card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 22px 20px;
    transition: all 0.3s;
    cursor: pointer;
  }
  a.action-card-link {
    text-decoration: none;
    color: inherit;
    display: block;
  }
  .action-card:hover {
    border-color: var(--amber-dim);
    background: var(--panel2);
    transform: translateY(-1px);
  }
  .action-card-icon {
    font-size: 28px;
    margin-bottom: 12px;
  }
  .action-card-title {
    font-family: 'DM Sans', sans-serif;
    font-size: 15px;
    font-weight: 600;
    color: var(--text);
    margin-bottom: 6px;
  }
  .action-card-desc {
    font-size: 12px;
    color: var(--text3);
    line-height: 1.4;
  }

  /* Signal feed on home */
  .home-signal-feed {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
  }
  .home-feed-header {
    padding: 14px 20px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .home-feed-title {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 2px;
    color: var(--text2);
    text-transform: uppercase;
  }
  .home-feed-live {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    color: var(--green);
  }
  .home-feed-body {
    padding: 6px 20px;
  }
  .home-feed-item {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: 12px 0;
    border-bottom: 1px solid var(--border);
  }
  .home-feed-item:last-child { border-bottom: none; }
  .feed-dot {
    width: 10px; height: 10px;
    border-radius: 50%;
    margin-top: 3px;
    flex-shrink: 0;
    box-shadow: 0 0 6px currentColor;
  }
  .feed-dot.hiring { background: #fb923c; color: #fb923c; }
  .feed-dot.lease { background: #a78bfa; color: #a78bfa; }
  .feed-dot.permit { background: var(--cyan); color: var(--cyan); }
  .feed-dot.news { background: var(--green); color: var(--green); }
  .feed-dot.funding { background: #fbbf24; color: #fbbf24; }
  .feed-dot.warn { background: var(--red); color: var(--red); }
  .feed-dot.growth { background: var(--blue); color: var(--blue); }
  .feed-text { flex: 1; }
  .feed-company { font-weight: 600; color: var(--text); font-size: 13px; }
  .feed-desc { color: var(--text3); font-size: 11px; margin-top: 2px; }
  .feed-time {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    color: var(--text3);
    white-space: nowrap;
    margin-left: auto;
  }

  /* Top leads mini-table */
  .top-leads-table {
    width: 100%;
    border-collapse: collapse;
  }
  .top-leads-table th {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 9px;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    color: var(--text3);
    text-align: left;
    padding: 10px 14px;
    border-bottom: 1px solid var(--border);
  }
  .top-leads-table td {
    padding: 10px 14px;
    vertical-align: middle;
    border-bottom: 1px solid var(--border);
  }
  .top-leads-table tr:last-child td { border-bottom: none; }
  .top-leads-table tr:hover { background: rgba(245,158,11,0.04); }

  /* Pulse animation */
  @keyframes pulse-glow {
    0%, 100% { opacity: 1; box-shadow: 0 0 4px var(--green); }
    50% { opacity: 0.5; box-shadow: 0 0 8px var(--green); }
  }
  .pulse-live {
    display: inline-block;
    width: 6px; height: 6px;
    border-radius: 50%;
    background: var(--green);
    margin-right: 6px;
    animation: pulse-glow 2s ease-in-out infinite;
  }
</style>
""")


# ---------------------------------------------------------------------------
# Shared style constants
# ---------------------------------------------------------------------------

TIER_CONFIG = {
    "Hot (80+)":        {"color": "#ef4444", "border": "#7f1d1d", "badge": "hot",   "label": "HOT"},
    "Strong (60-79)":   {"color": "#f59e0b", "border": "#78350f", "badge": "warm",  "label": "WARM"},
    "Medium (40-59)":   {"color": "#06b6d4", "border": "#164e63", "badge": "watch", "label": "WATCH"},
    "Watchlist (20-39)":{"color": "#64748b", "border": "#334155", "badge": "watch", "label": "WATCH"},
}

# Map signal types to tag CSS classes
SIGNAL_TAG_CLASS = {
    "HIRING_SPIKE":              "hiring",
    "HIRING_SURGE":              "hiring",
    "LOGISTICS_EXECUTIVE_HIRE":  "hiring",
    "WAREHOUSE_MANAGER_HIRE":    "hiring",
    "DISTRIBUTION_EXPANSION":    "news",
    "NEW_MARKET_ENTRY":          "news",
    "CORPORATE_EXPANSION":       "news",
    "MANUFACTURING_CAPACITY_INCREASE": "news",
    "PE_BACKED_EXPANSION":       "funding",
    "FUNDING_ROUND":             "funding",
    "GROWTH_FUNDING":            "funding",
    "FUNDING_ANNOUNCED":         "funding",
    "LEASE_EXPIRY_KNOWN":        "lease",
    "LEASE_EXPIRY_SOON":         "lease",
    "LEASE_EXPIRY_APPROACHING":  "lease",
    "EXPANSION_PERMIT":          "permit",
    "WORKFORCE_RESTRUCTURING":   "warn",
    "INDUSTRY_GROWTH":           "growth",
}

STATUS_LABELS = {
    "new":          "New",
    "contacted":    "Contacted",
    "qualified":    "Qualified",
    "disqualified": "Disqualified",
}

def tier_for_score(score: float) -> str:
    if score >= 80: return "Hot (80+)"
    if score >= 60: return "Strong (60-79)"
    if score >= 40: return "Medium (40-59)"
    return "Watchlist (20-39)"

def score_bar_html(score: float, max_score: float = 100.0) -> str:
    tier  = tier_for_score(score)
    color = TIER_CONFIG.get(tier, {}).get("color", "#64748b")
    pct   = min(100, round(score / max_score * 100))
    return (
        f'<div class="score-cell">'
        f'  <span class="score-num" style="color:{color};">{score:.0f}</span>'
        f'  <div class="score-bar-bg">'
        f'    <div class="score-bar-fill" style="width:{pct}%;background:linear-gradient(90deg,{color}88,{color});"></div>'
        f'  </div>'
        f'</div>'
    )

def status_badge_html(score: float) -> str:
    tier = tier_for_score(score)
    cfg  = TIER_CONFIG.get(tier, {})
    return f'<span class="status-badge {cfg.get("badge","watch")}">{cfg.get("label","WATCH")}</span>'

def _signal_tag(signal_type: str, short_label: str = "") -> str:
    cls = SIGNAL_TAG_CLASS.get(signal_type, "news")
    label = short_label or signal_type.replace("_", " ").title()[:16]
    return f'<span class="sig-tag {cls}">{label}</span>'

def _signal_dot_class(signal_type: str) -> str:
    return SIGNAL_TAG_CLASS.get(signal_type, "news")


# ---------------------------------------------------------------------------
# Pipeline runner
# ---------------------------------------------------------------------------

def run_pipeline(progress_bar) -> dict:
    import importlib

    steps = [
        ("Collecting job listings (JSearch)...",      "radar.collectors.jobs.jsearch_collector",    "run"),
        ("Collecting news (Google News)...",          "radar.collectors.news.news_collector",       "run"),
        ("Collecting WARN Act filings...",            "radar.collectors.warn.warn_collector",       "run"),
        ("Collecting Chicago building permits...",    "radar.collectors.permits.permits_collector", "run"),
        ("Collecting SEC EDGAR filings...",           "radar.collectors.sec.sec_collector",         "run"),
        ("Processing job listings...",                "radar.processors.job_processor",             "run"),
        ("Processing news mentions...",               "radar.processors.news_processor",            "run"),
        ("Detecting hiring signals...",               "radar.signals.hiring_signals",               "run"),
        ("Detecting expansion signals...",            "radar.signals.expansion_signals",            "run"),
        ("Scoring leads...",                          "radar.scoring.lead_scoring",                 "run"),
        ("Generating intelligence...",                "radar.intelligence.lead_intel",              "run"),
    ]
    results = {}
    errors = []
    for i, (label, module_path, func_name) in enumerate(steps):
        progress_bar.progress((i) / len(steps), text=label)
        key = module_path.split(".")[-1]
        try:
            mod = importlib.import_module(module_path)
            n = getattr(mod, func_name)()
            results[key] = n if isinstance(n, int) else 0
        except Exception as exc:
            results[key] = 0
            errors.append(f"{key}: {exc}")

    progress_bar.progress(1.0, text="Complete!" if not errors else f"Done with {len(errors)} error(s)")
    if errors:
        results["_errors"] = errors
    return results


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

def _fmt_timestamp(iso: str | None) -> str:
    if not iso:
        return "never"
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(iso[:19])
        delta = (datetime.now() - dt)
        if delta.total_seconds() < 3600:
            mins = int(delta.total_seconds() / 60)
            return f"{mins}m ago"
        if delta.days == 0:
            return dt.strftime("Today %H:%M")
        if delta.days == 1:
            return "Yesterday"
        return dt.strftime("%b %d %H:%M")
    except Exception:
        return iso[:16]


def render_sidebar(df_all: pd.DataFrame) -> tuple[str, list, list, float, list, str]:
    with st.sidebar:
        # Ops-center branding
        st.markdown(
            '<div style="font-size:22px;font-weight:800;color:#f59e0b;'
            'letter-spacing:2px;line-height:1.1;font-family:\'DM Sans\',sans-serif;">'
            "DOUG'S<br>WAREHOUSE<br>WORLD"
            '</div>'
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            'color:#64748b;letter-spacing:3px;margin-top:6px;text-transform:uppercase;">'
            '<span style="display:inline-block;width:6px;height:6px;border-radius:50%;'
            'background:#10b981;margin-right:6px;"></span>'
            'Illinois Industrial Intel</div>',
            unsafe_allow_html=True,
        )

        # Pipeline status
        ts = get_last_run_timestamp()
        last_signal = _fmt_timestamp(ts["last_signal"])
        last_job    = _fmt_timestamp(ts["last_job"])
        st.markdown(
            f'<div style="background:#141920;border:1px solid #252d3a;border-radius:6px;'
            f'padding:10px 12px;margin:12px 0;">'
            f'  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'  color:#64748b;letter-spacing:1px;text-transform:uppercase;margin-bottom:6px;">Pipeline Status</div>'
            f'  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;color:#10b981;">'
            f'  Signals: {last_signal}</div>'
            f'  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;color:#64748b;margin-top:2px;">'
            f'  Jobs: {last_job}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        # Quick search
        company_names = sorted(df_all["company_name"].dropna().unique().tolist()) if not df_all.empty else []
        if company_names:
            search_pick = st.selectbox(
                "Find Company",
                options=[""] + company_names,
                index=0,
                key="sidebar_search",
                placeholder="Type to search...",
            )
            if search_pick:
                st.session_state["selected_company"] = search_pick
                st.markdown(
                    f'<a href="/Company_Intelligence" target="_self" '
                    f'style="color:#f59e0b;font-size:12px;font-family:\'IBM Plex Mono\',monospace;">'
                    f'View Intel &rarr;</a>',
                    unsafe_allow_html=True,
                )

        st.divider()

        # Pipeline runner
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1px;text-transform:uppercase;margin-bottom:8px;">Run Pipeline</div>',
            unsafe_allow_html=True,
        )
        if st.button("Run Pipeline", type="primary", use_container_width=True):
            bar = st.progress(0, text="Starting...")
            results = run_pipeline(bar)
            from datetime import datetime as _dt
            st.session_state["last_run"]     = _dt.now().strftime("%b %d %H:%M")
            st.session_state["last_results"] = results
            st.cache_data.clear()
            if "_errors" in results:
                st.warning(f"Pipeline finished with {len(results['_errors'])} error(s).")
            else:
                st.success("Done!")
            st.rerun()

        if "last_run" in st.session_state:
            st.caption(f"Last run: {st.session_state['last_run']}")
            r = st.session_state.get("last_results", {})
            if r:
                jobs = r.get('jsearch_collector') or 0
                news = r.get('news_collector') or 0
                sigs = (r.get('hiring_signals') or 0) + (r.get('expansion_signals') or 0)
                st.caption(f"Jobs +{jobs}  News +{news}  Signals +{sigs}")

        # Auto-refresh
        st.write("")
        auto_refresh = st.toggle("Auto-refresh", value=False, key="auto_refresh_toggle")
        if auto_refresh:
            interval_min = st.select_slider(
                "Interval",
                options=[5, 10, 15, 30, 60],
                value=30,
                format_func=lambda v: f"{v} min",
            )
            st_autorefresh(
                interval=interval_min * 60 * 1000,
                limit=None,
                key="dashboard_autorefresh",
            )
            st.caption(f"Refreshing every {interval_min} min")

        st.divider()

        # Filters
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1px;text-transform:uppercase;margin-bottom:8px;">Filters</div>',
            unsafe_allow_html=True,
        )

        region_opts = ["All Illinois"] + MARKET_REGIONS
        sel_region = st.selectbox("Market Region", region_opts, index=0)

        tier_opts = ["HOT", "WARM", "WATCH"]
        sel_tiers = st.multiselect("Tier", tier_opts, default=[], placeholder="All tiers")

        status_opts = list(STATUS_LABELS.keys())
        sel_statuses = st.multiselect("Status", status_opts,
                                      format_func=lambda s: STATUS_LABELS[s],
                                      default=[], placeholder="All statuses")

        min_score = st.slider("Min score", 0, 100, int(MIN_DISPLAY_SCORE), step=5)

        industries = sorted(df_all["industry"].dropna().unique().tolist())
        sel_industries = st.multiselect("Industry", industries, default=[], placeholder="All industries")

        sort_by = st.selectbox(
            "Sort By",
            ["Score (highest)", "Freshness (newest)", "Signal Count", "Last Updated"],
            index=0,
        )

        st.divider()

        hot    = int((df_all["score"] >= LEAD_TIERS["hot"]).sum())
        strong = int(((df_all["score"] >= LEAD_TIERS["strong"]) & (df_all["score"] < LEAD_TIERS["hot"])).sum())
        st.markdown(
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;color:#94a3b8;">'
            f'<span style="color:#ef4444;font-weight:700;">{hot}</span> hot  &middot;  '
            f'<span style="color:#f59e0b;font-weight:700;">{strong}</span> warm  &middot;  '
            f'<span style="color:#64748b;">{len(df_all)}</span> total'
            f'</div>',
            unsafe_allow_html=True,
        )

    return sel_region, sel_tiers, sel_statuses, float(min_score), sel_industries, sort_by


# ---------------------------------------------------------------------------
# Stat strip — 5 cards
# ---------------------------------------------------------------------------

def render_stat_strip(df: pd.DataFrame) -> None:
    hot       = int((df["score"] >= LEAD_TIERS["hot"]).sum())
    strong    = int(((df["score"] >= LEAD_TIERS["strong"]) & (df["score"] < LEAD_TIERS["hot"])).sum())
    medium    = int(((df["score"] >= LEAD_TIERS["medium"]) & (df["score"] < LEAD_TIERS["strong"])).sum())
    total     = len(df)
    avg_score = round(df["score"].mean()) if not df.empty else 0

    # Try to get signal count from last 7 days for delta
    new_sigs = ""
    try:
        df_new = get_new_signals_since(since_hours=168)  # 7 days
        if not df_new.empty:
            new_sigs = f"+{len(df_new)} this week"
    except Exception:
        pass

    cards = [
        ("Active Leads", str(total), "amber", f"{hot} hot, {strong} warm"),
        ("Hot Signals", str(hot), "red", "score 80+"),
        ("Strong", str(strong), "amber", "score 60-79"),
        ("Medium", str(medium), "cyan", "score 40-59"),
        ("Avg Score", str(avg_score), "", new_sigs or "across all leads"),
    ]

    cols = st.columns(5)
    for col, (label, value, color_cls, delta) in zip(cols, cards):
        col.markdown(
            f'<div class="stat-card {color_cls}">'
            f'  <div class="stat-label">{label}</div>'
            f'  <div class="stat-value {color_cls}">{value}</div>'
            f'  <div class="stat-delta">{delta}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Lead table
# ---------------------------------------------------------------------------

def apply_filters(
    df: pd.DataFrame,
    sel_tiers: list,
    sel_statuses: list,
    min_score: float,
    sel_industries: list,
) -> pd.DataFrame:
    df = df[df["score"] >= min_score].copy()
    if sel_tiers:
        tier_map = {"HOT": 80, "WARM": 60, "WATCH": 40}
        def matches_tier(score):
            t = tier_for_score(score)
            cfg = TIER_CONFIG.get(t, {})
            return cfg.get("label", "") in sel_tiers
        df = df[df["score"].apply(matches_tier)]
    if sel_statuses:
        df = df[df["status"].isin(sel_statuses)]
    if sel_industries:
        df = df[df["industry"].isin(sel_industries)]
    return df


def apply_sort(df: pd.DataFrame, sort_by: str) -> pd.DataFrame:
    if sort_by == "Freshness (newest)":
        return df.sort_values("freshness_days", ascending=True, na_position="last")
    elif sort_by == "Signal Count":
        return df.sort_values("signal_count", ascending=False)
    elif sort_by == "Last Updated":
        return df.sort_values("updated_at", ascending=False, na_position="last")
    return df


def render_lead_table(df: pd.DataFrame) -> None:
    if df.empty:
        st.info("No leads match your filters.")
        return

    max_score = max(df["score"].max(), 1.0)
    has_intel = "confidence_tier" in df.columns

    rows_html = ""
    for i, (_, row) in enumerate(df.iterrows(), 1):
        score = row["score"]
        tier  = tier_for_score(score)
        cfg   = TIER_CONFIG.get(tier, {})
        color = cfg.get("color", "#64748b")

        # Company cell
        industry = row.get("industry") or ""
        intel_snippet = ""
        if has_intel and row.get("intelligence_summary"):
            summary = str(row["intelligence_summary"])
            snippet = summary.split(".")[0] + "." if "." in summary else summary[:80]
            if len(snippet) > 90:
                snippet = snippet[:87] + "..."
            intel_snippet = f'<div style="font-size:10px;color:#94a3b8;margin-top:2px;font-style:italic;">{snippet}</div>'

        name_html = (
            f'<div>'
            f'  <span class="company-name">{row["company_name"]}</span>'
            f'  <div class="company-sub">{industry}</div>'
            f'  {intel_snippet}'
            f'</div>'
        )

        # Score bar
        bar = score_bar_html(score, max_score)

        # Signal tags (show top signals)
        sig_count = int(row.get("signal_count", 0))
        signals_html = f'<span class="company-sub">{sig_count} signal{"s" if sig_count != 1 else ""}</span>'

        # Submarket
        submarket = row.get("target_submarket") or row.get("hq_city") or ""
        sub_html = f'<span class="company-sub">{submarket}</span>' if submarket else ""

        # Status badge
        badge = status_badge_html(score)

        # Feedback status
        fb_status = row.get("feedback_status")
        fb_html = ""
        if fb_status:
            FB_COLORS = {
                "contacted": "#3b82f6", "qualified": "#10b981",
                "not_a_fit": "#64748b", "deal_in_progress": "#f59e0b", "signed": "#10b981",
            }
            FB_LABELS = {
                "contacted": "CONTACTED", "qualified": "QUALIFIED",
                "not_a_fit": "NOT A FIT", "deal_in_progress": "IN PROGRESS", "signed": "SIGNED",
            }
            fb_c = FB_COLORS.get(fb_status, "#64748b")
            fb_l = FB_LABELS.get(fb_status, fb_status.upper())
            fb_html = (
                f'<span style="font-family:\'IBM Plex Mono\',monospace;font-size:8px;'
                f'letter-spacing:1px;padding:2px 6px;border-radius:3px;'
                f'border:1px solid {fb_c}44;color:{fb_c};background:{fb_c}11;">{fb_l}</span>'
            )

        rows_html += f"""
        <tr>
          <td class="rank-num">{i:02d}</td>
          <td>{name_html}</td>
          <td>{bar}</td>
          <td>{signals_html}</td>
          <td>{sub_html}</td>
          <td>{badge}</td>
          <td>{fb_html}</td>
        </tr>"""

    st.markdown(
        f'<div class="radar-panel">'
        f'<table class="lead-table">'
        f'<thead><tr>'
        f'  <th>#</th><th>Company</th><th>Score</th><th>Signals</th>'
        f'  <th>Submarket</th><th>Status</th><th>Outreach</th>'
        f'</tr></thead>'
        f'<tbody>{rows_html}</tbody></table></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Score distribution (sidebar panel)
# ---------------------------------------------------------------------------

def render_score_chart(df_dist: pd.DataFrame) -> None:
    if df_dist.empty:
        return
    tier_order  = ["Hot (80+)", "Strong (60-79)", "Medium (40-59)", "Watchlist (20-39)", "Below Threshold"]
    tier_colors = {"Hot (80+)": "#ef4444", "Strong (60-79)": "#f59e0b", "Medium (40-59)": "#06b6d4",
                   "Watchlist (20-39)": "#64748b", "Below Threshold": "#334155"}

    df_dist = df_dist[df_dist["count"] > 0]
    max_count = max(df_dist["count"].max(), 1)

    bars_html = ""
    for _, r in df_dist.iterrows():
        color = tier_colors.get(r["tier"], "#334155")
        pct   = round(r["count"] / max_count * 100)
        label = r["tier"].split(" (")[0] if " (" in r["tier"] else r["tier"]
        bars_html += (
            f'<div class="submarket-row">'
            f'  <span class="submarket-label">{label}</span>'
            f'  <div class="submarket-bar-bg"><div class="submarket-bar-fill" style="width:{pct}%;'
            f'  background:{color};"></div></div>'
            f'  <span class="submarket-count" style="color:{color};">{int(r["count"])}</span>'
            f'</div>'
        )
    st.markdown(bars_html, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Signal feed (signals view)
# ---------------------------------------------------------------------------

SIGNAL_ICONS = {
    "HIRING_SPIKE":              "hiring",
    "HIRING_SURGE":              "hiring",
    "DISTRIBUTION_EXPANSION":    "news",
    "NEW_MARKET_ENTRY":          "news",
    "CURRENT_LOCATION_CONSTRAINTS": "news",
    "PE_BACKED_EXPANSION":       "funding",
    "MANUFACTURING_CAPACITY_INCREASE": "news",
    "FUNDING_ROUND":             "funding",
    "GROWTH_FUNDING":            "funding",
    "FUNDING_ANNOUNCED":         "funding",
    "LEASE_EXPIRY_KNOWN":        "lease",
    "LEASE_EXPIRY_SOON":         "lease",
    "LEASE_EXPIRY_APPROACHING":  "lease",
    "WORKFORCE_RESTRUCTURING":   "warn",
    "EXPANSION_PERMIT":          "permit",
    "CORPORATE_EXPANSION":       "news",
    "INDUSTRY_GROWTH":           "growth",
}


def _render_call_list() -> None:
    """Render Today's Calls — ops-center style call cards."""
    FEEDBACK_LABELS = {
        "contacted": "Contacted", "qualified": "Qualified",
        "not_a_fit": "Not a Fit", "deal_in_progress": "In Progress", "signed": "Signed",
    }

    df = get_todays_call_list(limit=10)
    if df.empty:
        st.info("No actionable leads today. Run the pipeline or lower the score threshold.")
        return

    st.markdown(
        '<div class="section-hdr">'
        '  <span class="section-hdr-title">Today\'s Calls</span>'
        '  <div class="section-hdr-line"></div>'
        f'  <span class="section-hdr-meta">{len(df)} leads</span>'
        '</div>',
        unsafe_allow_html=True,
    )

    for idx, row in df.iterrows():
        name = row["company_name"]
        score = row["score"]
        tier = tier_for_score(score)
        cfg = TIER_CONFIG.get(tier, {})
        color = cfg.get("color", "#64748b")
        card_cls = cfg.get("badge", "watch")
        submarket = row.get("target_submarket") or row.get("market_region") or ""
        industry = row.get("industry") or ""
        fb_status = row.get("feedback_status")

        # SF bucket
        sf = row.get("estimated_sf")
        sf_label = ""
        if sf and sf > 0:
            sf = int(sf)
            if sf < 50_000:    sf_label = "<50K SF"
            elif sf < 100_000: sf_label = "50-100K SF"
            elif sf < 250_000: sf_label = "100-250K SF"
            elif sf < 500_000: sf_label = "250-500K SF"
            else:              sf_label = "500K+ SF"

        # Feedback badge
        fb_badge = ""
        if fb_status:
            fb_badge = (
                f'<span style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
                f'color:#94a3b8;margin-left:10px;">{FEEDBACK_LABELS.get(fb_status, fb_status)}</span>'
            )

        # Talking points
        talking_points = row.get("talking_points") or ""
        first_point = ""
        if talking_points:
            lines = [l.strip() for l in talking_points.split("\n") if l.strip()]
            if lines:
                first_point = lines[0].lstrip("*-. ").strip()

        meta_parts = [x for x in [industry, submarket, sf_label] if x]
        meta_line = " &middot; ".join(meta_parts)

        st.markdown(
            f'<div class="call-card {card_cls}">'
            f'  <div style="display:flex;justify-content:space-between;align-items:center;">'
            f'    <div>'
            f'      <span style="font-size:15px;font-weight:600;color:#e2e8f0;">{name}</span>'
            f'      {fb_badge}'
            f'    </div>'
            f'    <div style="display:flex;align-items:center;gap:10px;">'
            f'      {status_badge_html(score)}'
            f'      <span style="font-family:\'IBM Plex Mono\',monospace;font-size:18px;'
            f'      font-weight:700;color:{color};">{score:.0f}</span>'
            f'    </div>'
            f'  </div>'
            f'  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            f'  color:#64748b;margin-top:4px;">{meta_line}</div>'
            f'  {"<div style=&quot;color:#94a3b8;font-size:12px;margin-top:6px;&quot;>" + first_point + "</div>" if first_point else ""}'
            f'</div>',
            unsafe_allow_html=True,
        )

        # Quick action buttons
        btn_cols = st.columns(4)
        with btn_cols[0]:
            if st.button("Contacted", key=f"call_{row['company_id']}", use_container_width=True):
                upsert_lead_feedback(name, "contacted")
                st.cache_data.clear()
                st.rerun()
        with btn_cols[1]:
            if st.button("Qualified", key=f"qual_{row['company_id']}", use_container_width=True):
                upsert_lead_feedback(name, "qualified")
                st.cache_data.clear()
                st.rerun()
        with btn_cols[2]:
            if st.button("Not a Fit", key=f"naf_{row['company_id']}", use_container_width=True):
                upsert_lead_feedback(name, "not_a_fit")
                st.cache_data.clear()
                st.rerun()
        with btn_cols[3]:
            if st.button("In Progress", key=f"dip_{row['company_id']}", use_container_width=True):
                upsert_lead_feedback(name, "deal_in_progress")
                st.cache_data.clear()
                st.rerun()


def _render_delta_view() -> None:
    """Render signal feed — ops-center style."""
    col_ctrl, _ = st.columns([1, 3])
    with col_ctrl:
        since_hours = st.select_slider(
            "Show changes from last",
            options=[6, 12, 24, 48, 72],
            value=24,
            format_func=lambda v: f"{v}h",
            key="delta_window",
        )

    df_signals = get_new_signals_since(since_hours=since_hours)
    df_movers  = get_score_movers(since_hours=since_hours)

    # Signal feed
    st.markdown(
        f'<div class="section-hdr">'
        f'  <span class="section-hdr-title">Signal Feed</span>'
        f'  <div class="section-hdr-line"></div>'
        f'  <span class="section-hdr-meta">last {since_hours}h</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if df_signals.empty:
        st.info(f"No new signals in the last {since_hours} hours.")
    else:
        feed_html = ""
        for _, row in df_signals.iterrows():
            dot_cls = SIGNAL_ICONS.get(row["signal_type"], "news")
            detail  = (row["detail"] or "")[:120]
            ts      = (row["created_at"] or "")[:16].replace("T", " ")
            feed_html += (
                f'<div class="signal-item">'
                f'  <div class="signal-dot {dot_cls}"></div>'
                f'  <div style="flex:1;">'
                f'    <span class="signal-company">{row["company_name"]}</span>'
                f'    {_signal_tag(row["signal_type"])}'
                f'    <div class="signal-desc">{detail}</div>'
                f'  </div>'
                f'  <div class="signal-time">{ts}</div>'
                f'</div>'
            )
        st.markdown(
            f'<div class="radar-panel"><div class="radar-panel-body">{feed_html}</div></div>',
            unsafe_allow_html=True,
        )

    st.write("")

    # Score movers
    st.markdown(
        f'<div class="section-hdr">'
        f'  <span class="section-hdr-title">Companies With Activity</span>'
        f'  <div class="section-hdr-line"></div>'
        f'  <span class="section-hdr-meta">last {since_hours}h</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if df_movers.empty:
        st.info("No companies had new signals in this window.")
    else:
        mover_html = ""
        for _, row in df_movers.iterrows():
            new_count = int(row.get("new_signal_count", 0))
            score     = float(row.get("score", 0))
            tier      = tier_for_score(score)
            color     = TIER_CONFIG.get(tier, {}).get("color", "#64748b")
            badge     = (
                f'<span class="sig-tag news" style="color:#10b981;border-color:#065f46;'
                f'background:rgba(16,185,129,0.08);">'
                f'+{new_count} signal{"s" if new_count != 1 else ""}</span>'
            )
            mover_html += (
                f'<div style="padding:8px 14px;border-bottom:1px solid #252d3a;'
                f'display:flex;justify-content:space-between;align-items:center;">'
                f'  <span class="company-name">{row["company_name"]}</span>'
                f'  <div style="display:flex;gap:10px;align-items:center;">'
                f'    {badge}'
                f'    <span style="font-family:\'IBM Plex Mono\',monospace;color:{color};'
                f'    font-weight:700;font-size:14px;">{score:.0f}</span>'
                f'  </div>'
                f'</div>'
            )
        st.markdown(
            f'<div class="radar-panel">{mover_html}</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _render_home_screen(df_all: pd.DataFrame) -> None:
    """Render the ops-center home screen — command center at a glance."""
    from datetime import datetime

    ts = get_last_run_timestamp()
    freshness = _fmt_timestamp(ts["last_signal"] or ts["last_lead"])
    health = get_pipeline_health()

    # --- Hero header ---
    health_dot = "green" if not health["is_stale"] else "red"
    health_label = "SYSTEMS ONLINE" if not health["is_stale"] else "DATA STALE"
    st.markdown(
        f'<div class="hero-container">'
        f'  <div class="hero-title">DOUG\'S ILLINOIS WAREHOUSE WORLD</div>'
        f'  <div class="hero-subtitle">'
        f'    <span class="pulse-live"></span> {health_label}'
        f'    &nbsp;&nbsp;&middot;&nbsp;&nbsp;'
        f'    Data as of <span style="color:#f59e0b;">{freshness}</span>'
        f'    &nbsp;&nbsp;&middot;&nbsp;&nbsp;'
        f'    {datetime.now().strftime("%A, %B %d, %Y").upper()}'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # Pipeline health warning
    if health["is_stale"] and not health["last_success"]:
        st.error("Pipeline has never run successfully. Click **Run Pipeline** in the sidebar.")
    elif health["is_stale"]:
        days = int(health["hours_ago"] // 24)
        st.warning(f"Pipeline last ran **{days} day{'s' if days != 1 else ''} ago** — data may be stale.")

    # --- Big stat cards ---
    total_leads = len(df_all)
    hot_count = len(df_all[df_all["score"] >= 80]) if not df_all.empty else 0
    strong_count = len(df_all[(df_all["score"] >= 60) & (df_all["score"] < 80)]) if not df_all.empty else 0
    medium_count = len(df_all[(df_all["score"] >= 40) & (df_all["score"] < 60)]) if not df_all.empty else 0
    avg_score = round(df_all["score"].mean(), 1) if not df_all.empty else 0

    # Get signal count from recent signals
    df_signals = get_new_signals_since(since_hours=168)  # 7 days
    signal_count = len(df_signals) if not df_signals.empty else 0

    stats_html = (
        '<div class="hero-grid">'
        f'  <div class="hero-stat amber">'
        f'    <div class="hero-stat-label">Active Leads</div>'
        f'    <div class="hero-stat-value amber">{total_leads}</div>'
        f'    <div class="hero-stat-delta">tracked companies</div>'
        f'  </div>'
        f'  <div class="hero-stat red">'
        f'    <div class="hero-stat-label">Hot Leads</div>'
        f'    <div class="hero-stat-value red">{hot_count}</div>'
        f'    <div class="hero-stat-delta">score 80+</div>'
        f'  </div>'
        f'  <div class="hero-stat green">'
        f'    <div class="hero-stat-label">Strong Leads</div>'
        f'    <div class="hero-stat-value green">{strong_count}</div>'
        f'    <div class="hero-stat-delta">score 60-79</div>'
        f'  </div>'
        f'  <div class="hero-stat cyan">'
        f'    <div class="hero-stat-label">Signals (7d)</div>'
        f'    <div class="hero-stat-value cyan">{signal_count}</div>'
        f'    <div class="hero-stat-delta">new this week</div>'
        f'  </div>'
        f'  <div class="hero-stat blue">'
        f'    <div class="hero-stat-label">Avg Score</div>'
        f'    <div class="hero-stat-value blue">{avg_score}</div>'
        f'    <div class="hero-stat-delta">across all leads</div>'
        f'  </div>'
        '</div>'
    )
    st.markdown(stats_html, unsafe_allow_html=True)

    # --- Two-column: Top Leads + Signal Feed ---
    col_leads, col_feed = st.columns([3, 2])

    with col_leads:
        # Top 8 leads mini-table
        st.markdown(
            '<div class="section-hdr">'
            '  <span class="section-hdr-title">Top Leads</span>'
            '  <div class="section-hdr-line"></div>'
            '  <span class="section-hdr-meta">highest scored</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        if not df_all.empty:
            top = df_all.head(8)
            table_html = (
                '<div class="home-signal-feed">'
                '<table class="top-leads-table"><thead><tr>'
                '<th>#</th><th>Company</th><th>Score</th><th>Signals</th><th>Status</th>'
                '</tr></thead><tbody>'
            )
            for i, (_, row) in enumerate(top.iterrows(), 1):
                score = row["score"]
                tier = tier_for_score(score)
                cfg = TIER_CONFIG.get(tier, {})
                badge = status_badge_html(score)
                bar = score_bar_html(score)

                # Signal tags
                sig_tags = ""
                sig_types = str(row.get("signal_types", "") or "")
                if sig_types:
                    for st_type in sig_types.split(",")[:3]:
                        st_type = st_type.strip()
                        if st_type:
                            sig_tags += _signal_tag(st_type)

                name = row["company_name"]
                industry = row.get("industry", "") or ""
                sub = f'<span class="company-sub">{industry[:30]}</span>' if industry else ""

                table_html += (
                    f'<tr>'
                    f'<td class="rank-num">{i:02d}</td>'
                    f'<td><span class="company-name">{name}</span><br>{sub}</td>'
                    f'<td>{bar}</td>'
                    f'<td><div style="display:flex;flex-wrap:wrap;gap:3px;">{sig_tags}</div></td>'
                    f'<td>{badge}</td>'
                    f'</tr>'
                )
            table_html += '</tbody></table></div>'
            st.markdown(table_html, unsafe_allow_html=True)
        else:
            st.info("No leads yet. Run the pipeline to start collecting signals.")

    with col_feed:
        # Live signal feed
        st.markdown(
            '<div class="section-hdr">'
            '  <span class="section-hdr-title">Signal Feed</span>'
            '  <div class="section-hdr-line"></div>'
            '  <span class="section-hdr-meta"><span class="pulse-live"></span> live</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        df_recent_signals = get_new_signals_since(since_hours=168)
        if not df_recent_signals.empty:
            feed_html = '<div class="home-signal-feed"><div class="home-feed-body">'
            for _, sig in df_recent_signals.head(8).iterrows():
                sig_type = sig.get("signal_type", "") or ""
                dot_class = _signal_dot_class(sig_type)
                company = sig.get("company_name", "Unknown")
                desc = sig.get("description", "") or sig_type.replace("_", " ").title()
                created = sig.get("created_at", "") or ""
                time_str = _fmt_timestamp(created) if created else ""
                feed_html += (
                    f'<div class="home-feed-item">'
                    f'  <div class="feed-dot {dot_class}"></div>'
                    f'  <div class="feed-text">'
                    f'    <div class="feed-company">{company}</div>'
                    f'    <div class="feed-desc">{desc[:80]}</div>'
                    f'  </div>'
                    f'  <div class="feed-time">{time_str}</div>'
                    f'</div>'
                )
            feed_html += '</div></div>'
            st.markdown(feed_html, unsafe_allow_html=True)
        else:
            st.markdown(
                '<div class="home-signal-feed"><div class="home-feed-body">'
                '<div style="text-align:center;padding:30px;color:#64748b;">'
                'No signals in the last 7 days. Run the pipeline to collect new data.'
                '</div></div></div>',
                unsafe_allow_html=True,
            )

    st.write("")

    # --- Quick navigation cards ---
    st.markdown(
        '<div class="section-hdr">'
        '  <span class="section-hdr-title">Command Center</span>'
        '  <div class="section-hdr-line"></div>'
        '  <span class="section-hdr-meta">navigate</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    nav_cards = [
        ("&#128222;", "Today's Calls", "Top leads ready for outreach — scored, ranked, and prioritized for today.", "TODAY'S CALLS"),
        ("&#128200;", "Company Intel", "Deep-dive on any company — signal timeline, score breakdown, contacts.", "/Company_Intelligence"),
        ("&#127919;", "Lead Board", "Full ranked lead table with filters, sorting, and export capabilities.", "ALL LEADS"),
        ("&#128506;", "Market Intelligence", "Submarket rents, vacancy rates, and supply pipeline across Illinois.", "/Market_Intelligence"),
        ("&#128203;", "Lease Radar", "Track lease expirations — know who needs space before they do.", "/Lease_Radar"),
        ("&#9889;", "Hiring Surge", "Companies ramping up logistics hiring — leading indicator of space needs.", "/Hiring_Surge"),
    ]
    cards_html = '<div class="action-grid">'
    for icon, title, desc, target in nav_cards:
        esc_title = title.replace("'", "\\'")
        if target.startswith("/"):
            # Sidebar page — direct link
            cards_html += (
                f'<a class="action-card-link" href="{target}" target="_self">'
                f'  <div class="action-card">'
                f'    <div class="action-card-icon">{icon}</div>'
                f'    <div class="action-card-title">{title}</div>'
                f'    <div class="action-card-desc">{desc}</div>'
                f'  </div>'
                f'</a>'
            )
        else:
            # Tab on this page — use JS to click the matching tab button
            cards_html += (
                f'<a class="action-card-link" href="javascript:void(0)" '
                f'onclick="(function(){{ var tabs=parent.document.querySelectorAll(\'[data-baseweb=tab] [data-testid=stMarkdownContainer] p\'); '
                f'for(var i=0;i<tabs.length;i++){{ if(tabs[i].textContent===\'{target}\'){{ tabs[i].closest(\'[data-baseweb=tab]\').click(); break; }} }} }})()">'
                f'  <div class="action-card">'
                f'    <div class="action-card-icon">{icon}</div>'
                f'    <div class="action-card-title">{title}</div>'
                f'    <div class="action-card-desc">{desc}</div>'
                f'  </div>'
                f'</a>'
            )
    cards_html += '</div>'
    st.markdown(cards_html, unsafe_allow_html=True)


def main():
    init_db()

    df_all = get_ranked_leads(min_score=0.0)

    sel_region, sel_tiers, sel_statuses, min_score, sel_industries, sort_by = render_sidebar(df_all)

    # Apply region filter
    if sel_region and sel_region != "All Illinois":
        from radar.config import ILLINOIS_MARKETS, SUBMARKET_TO_REGION
        region_subs = set(ILLINOIS_MARKETS.get(sel_region, []))
        if "market_region" in df_all.columns:
            mask = df_all["market_region"] == sel_region
        else:
            mask = pd.Series([False] * len(df_all), index=df_all.index)
        if "target_submarket" in df_all.columns:
            mask = mask | df_all["target_submarket"].isin(region_subs)
        df_all = df_all[mask].copy()

    # ---- TABBED LAYOUT: HOME + LEAD BOARD ----
    tab_home, tab_calls, tab_all, tab_hot, tab_workflow, tab_delta = st.tabs(
        ["HOME", "TODAY'S CALLS", "ALL LEADS", "HOT & STRONG", "WORKFLOW", "SIGNAL FEED"]
    )

    with tab_home:
        _render_home_screen(df_all)

    with tab_calls:
        _render_call_list()

    with tab_all:
        df_filtered = apply_sort(
            apply_filters(df_all, sel_tiers, sel_statuses, min_score, sel_industries),
            sort_by,
        )
        st.markdown(
            f'<div class="section-hdr">'
            f'  <span class="section-hdr-title">Ranked Leads</span>'
            f'  <div class="section-hdr-line"></div>'
            f'  <span class="section-hdr-meta">scored &middot; decayed &middot; {len(df_filtered)} shown</span>'
            f'</div>',
            unsafe_allow_html=True,
        )
        dl_col1, dl_col2 = st.columns([4, 1])
        with dl_col2:
            export_cols = [c for c in ["company_name","industry","hq_city","score","signal_count","last_signal_date","status","notes"]
                           if c in df_filtered.columns]
            filtered_csv = df_filtered[export_cols].to_csv(index=False)
            st.download_button(
                "Export filtered",
                data=filtered_csv,
                file_name=f"leads_filtered_{__import__('datetime').datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        render_lead_table(df_filtered)

    with tab_hot:
        df_hot = df_all[df_all["score"] >= LEAD_TIERS["strong"]].copy()
        if df_hot.empty:
            st.info("No Hot or Strong leads yet. Run the pipeline with live data.")
        else:
            st.markdown(
                f'<div class="section-hdr">'
                f'  <span class="section-hdr-title">Hot & Strong Leads</span>'
                f'  <div class="section-hdr-line"></div>'
                f'  <span class="section-hdr-meta">{len(df_hot)} leads &middot; score 60+</span>'
                f'</div>',
                unsafe_allow_html=True,
            )
            render_lead_table(df_hot)

    with tab_workflow:
        st.markdown(
            '<div class="section-hdr">'
            '  <span class="section-hdr-title">Broker Workflow</span>'
            '  <div class="section-hdr-line"></div>'
            '  <span class="section-hdr-meta">track outreach &middot; log feedback</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        df_workflow = df_all[df_all["status"] != "disqualified"].copy()
        if df_workflow.empty:
            st.info("No active leads.")
        else:
            all_feedback = get_all_lead_feedback()
            FEEDBACK_LABELS = {
                "contacted": "Contacted", "qualified": "Qualified",
                "not_a_fit": "Not a Fit", "deal_in_progress": "In Progress", "signed": "Signed",
            }
            for _, row in df_workflow.iterrows():
                company_name = row["company_name"]
                fb = all_feedback.get(company_name)
                fb_label = FEEDBACK_LABELS.get(fb["status"], fb["status"]) if fb else "No feedback"
                with st.expander(
                    f"{company_name}  |  score {row['score']:.0f}  |  {fb_label}"
                ):
                    st.markdown("**Outreach Status**")
                    btn_cols = st.columns(5)
                    for col, status in zip(btn_cols, FEEDBACK_STATUSES):
                        with col:
                            is_current = fb and fb["status"] == status
                            btn_type = "primary" if is_current else "secondary"
                            if st.button(
                                FEEDBACK_LABELS.get(status, status),
                                key=f"fb_{row['company_id']}_{status}",
                                use_container_width=True,
                                type=btn_type,
                            ):
                                upsert_lead_feedback(company_name, status)
                                st.cache_data.clear()
                                st.rerun()

                    notes_val = st.text_area(
                        "Notes",
                        value=(fb["notes"] if fb and fb["notes"] else ""),
                        key=f"wf_notes_{row['company_id']}",
                        height=60,
                        placeholder="Call notes, deal stage, next steps...",
                    )
                    if st.button("Save Notes", key=f"wf_save_{row['company_id']}", use_container_width=False):
                        current_status = fb["status"] if fb else "contacted"
                        upsert_lead_feedback(company_name, current_status, notes_val or None)
                        st.cache_data.clear()
                        st.rerun()

    with tab_delta:
        _render_delta_view()


if __name__ == "__main__":
    main()
