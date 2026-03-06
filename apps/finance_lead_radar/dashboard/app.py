"""
apps/finance_lead_radar/dashboard/app.py -- Lead Board (home page)

Ops-center dark theme. Multi-page app: this is the home/lead board.

Run with:
    streamlit run apps/finance_lead_radar/dashboard/Home.py
"""

import importlib
import io
import csv
import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import streamlit as st
from config import DB_PATH, LEAD_TIERS, MIN_DISPLAY_SCORE
from radar_core.db.database import get_connection, init_db as core_init_db

# Schema paths
_CORE_SCHEMA = _REPO_ROOT / "radar_core" / "db" / "schema_core.sql"
_APP_SCHEMA  = _APP_DIR / "db" / "schema_app.sql"


def init_db():
    core_init_db(DB_PATH, [_CORE_SCHEMA, _APP_SCHEMA])


# ---------------------------------------------------------------------------
# Style constants (shared across pages via import)
# ---------------------------------------------------------------------------

TIER_CONFIG = {
    "hot":       {"color": "#ef4444", "border": "#7f1d1d", "badge": "hot",   "label": "HOT"},
    "strong":    {"color": "#f59e0b", "border": "#78350f", "badge": "warm",  "label": "STRONG"},
    "medium":    {"color": "#06b6d4", "border": "#164e63", "badge": "watch", "label": "MEDIUM"},
    "watchlist": {"color": "#64748b", "border": "#334155", "badge": "watch", "label": "WATCH"},
}

SIGNAL_TAG_CLASS = {
    "cfo_change":           "hiring",
    "controller_change":    "hiring",
    "vp_finance_change":    "hiring",
    "cfo_departure":        "hiring",
    "m_and_a":              "funding",
    "restatement":          "warn",
    "auditor_change":       "warn",
    "late_filing":          "warn",
    "material_weakness":    "warn",
    "sec_investigation":    "warn",
    "debt_offering":        "funding",
    "growth_funding":       "funding",
    "ipo_filing":           "funding",
    "leadership_change":    "hiring",
    "linkedin_activity":    "news",
    "job_posting":          "news",
    "headcount_growth":     "news",
}

SIG_DOT_COLORS = {"hiring": "#fb923c", "funding": "#fbbf24", "warn": "#ef4444", "news": "#34d399"}


def tier_label(score: float) -> str:
    for name, threshold in sorted(LEAD_TIERS.items(), key=lambda x: x[1], reverse=True):
        if score >= threshold:
            return name
    return "watchlist"


def tier_color(score: float) -> str:
    return TIER_CONFIG.get(tier_label(score), {}).get("color", "#64748b")


def score_bar_html(score: float, max_score: float = 100.0) -> str:
    color = tier_color(score)
    pct = min(100, round(score / max_score * 100))
    return (
        f'<div class="score-cell">'
        f'  <span class="score-num" style="color:{color};">{score:.0f}</span>'
        f'  <div class="score-bar-bg">'
        f'    <div class="score-bar-fill" style="width:{pct}%;background:linear-gradient(90deg,{color}88,{color});"></div>'
        f'  </div>'
        f'</div>'
    )


def status_badge_html(score: float) -> str:
    cfg = TIER_CONFIG.get(tier_label(score), {})
    return f'<span class="status-badge {cfg.get("badge","watch")}">{cfg.get("label","WATCH")}</span>'


def _signal_tag(signal_type: str) -> str:
    cls = SIGNAL_TAG_CLASS.get(signal_type, "news")
    label = signal_type.replace("_", " ").title()[:20]
    return f'<span class="sig-tag {cls}">{label}</span>'


def _days_ago(dt_str):
    if not dt_str:
        return "-"
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(str(dt_str)[:19])
        delta = (datetime.now() - dt).days
        if delta == 0:  return "Today"
        if delta == 1:  return "Yesterday"
        return f"{delta}d ago"
    except Exception:
        return str(dt_str)[:10]


# ---------------------------------------------------------------------------
# Global CSS -- ops-center dark theme
# ---------------------------------------------------------------------------

OPS_CENTER_CSS = """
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

  .stApp { font-family: 'DM Sans', sans-serif; }
  section[data-testid="stSidebar"] {
    background: var(--bg2) !important;
    border-right: 1px solid var(--border) !important;
  }
  #MainMenu, footer, header[data-testid="stHeader"] { visibility: hidden; height: 0; }

  .stTabs [data-baseweb="tab-list"] { gap: 0; border-bottom: 1px solid var(--border); }
  .stTabs [data-baseweb="tab"] {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px; letter-spacing: 1px; text-transform: uppercase;
    color: var(--text3); border-bottom: 2px solid transparent; padding: 10px 18px;
  }
  .stTabs [data-baseweb="tab"]:hover { color: var(--text2); }
  .stTabs [aria-selected="true"] { color: var(--amber) !important; border-bottom-color: var(--amber) !important; }

  ::-webkit-scrollbar { width: 5px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: var(--border2); border-radius: 3px; }

  .stat-card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 8px;
    padding: 14px 16px; position: relative; overflow: hidden; transition: all 0.2s;
  }
  .stat-card:hover { border-color: var(--border2); }
  .stat-card::before {
    content: ''; position: absolute; top: 0; left: 0; right: 0;
    height: 2px; opacity: 0; transition: opacity 0.2s;
  }
  .stat-card:hover::before { opacity: 1; }
  .stat-card.amber::before { background: var(--amber); }
  .stat-card.red::before { background: var(--red); }
  .stat-card.green::before { background: var(--green); }
  .stat-card.cyan::before { background: var(--cyan); }
  .stat-card.blue::before { background: var(--blue); }
  .stat-label {
    font-family: 'IBM Plex Mono', monospace; font-size: 9px; color: var(--text3);
    letter-spacing: 1.5px; text-transform: uppercase; margin-bottom: 8px;
  }
  .stat-value { font-size: 28px; font-weight: 800; line-height: 1; color: var(--text); }
  .stat-value.amber { color: var(--amber); }
  .stat-value.green { color: var(--green); }
  .stat-value.red { color: var(--red); }
  .stat-value.cyan { color: var(--cyan); }
  .stat-value.blue { color: var(--blue); }
  .stat-delta { font-family: 'IBM Plex Mono', monospace; font-size: 10px; margin-top: 6px; color: var(--text3); }

  .section-hdr { display: flex; align-items: center; gap: 12px; margin: 16px 0 12px 0; }
  .section-hdr-title {
    font-family: 'IBM Plex Mono', monospace; font-size: 13px; font-weight: 600;
    letter-spacing: 1.5px; color: var(--text2); text-transform: uppercase; white-space: nowrap;
  }
  .section-hdr-line { flex: 1; height: 1px; background: var(--border); }

  .score-cell { display: flex; align-items: center; gap: 10px; min-width: 120px; }
  .score-num { font-family: 'IBM Plex Mono', monospace; font-size: 13px; font-weight: 600; width: 32px; text-align: right; }
  .score-bar-bg { flex: 1; height: 4px; background: var(--border); border-radius: 2px; overflow: hidden; }
  .score-bar-fill { height: 100%; border-radius: 2px; transition: width 0.6s cubic-bezier(0.4,0,0.2,1); }

  .sig-tag {
    font-family: 'IBM Plex Mono', monospace; font-size: 9px; padding: 3px 7px;
    border-radius: 3px; border: 1px solid; white-space: nowrap; display: inline-block; margin: 1px 2px;
  }
  .sig-tag.hiring { color: #fb923c; border-color: #7c2d12; background: rgba(251,146,60,0.08); }
  .sig-tag.funding { color: #fbbf24; border-color: #78350f; background: rgba(251,191,36,0.08); }
  .sig-tag.warn { color: var(--red); border-color: var(--red-dim); background: rgba(239,68,68,0.08); }
  .sig-tag.news { color: #34d399; border-color: #064e3b; background: rgba(52,211,153,0.08); }

  .status-badge {
    font-family: 'IBM Plex Mono', monospace; font-size: 9px; letter-spacing: 1px;
    padding: 3px 8px; border-radius: 3px; text-transform: uppercase; border: 1px solid; display: inline-block;
  }
  .status-badge.hot { color: var(--red); border-color: var(--red-dim); background: rgba(239,68,68,0.08); }
  .status-badge.warm { color: var(--amber); border-color: var(--amber-dim); background: var(--amber-glow); }
  .status-badge.watch { color: var(--text3); border-color: var(--border2); background: transparent; }

  .lead-table { width: 100%; border-collapse: collapse; }
  .lead-table thead th {
    font-family: 'IBM Plex Mono', monospace; font-size: 9px; letter-spacing: 1.5px;
    text-transform: uppercase; color: var(--text3); text-align: left;
    padding: 10px 14px; border-bottom: 1px solid var(--border); background: var(--bg3); white-space: nowrap;
  }
  .lead-table tbody tr { border-bottom: 1px solid var(--border); transition: background 0.12s; }
  .lead-table tbody tr:hover { background: rgba(245,158,11,0.04); }
  .lead-table tbody tr:last-child { border-bottom: none; }
  .lead-table td { padding: 10px 14px; vertical-align: middle; }
  .rank-num { font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text3); }
  .company-name { font-weight: 500; font-size: 13px; color: var(--text); }
  .company-sub { font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: var(--text3); }

  .radar-panel { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; margin-bottom: 12px; }
  .radar-panel-header {
    padding: 10px 16px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between;
  }
  .radar-panel-title {
    font-family: 'IBM Plex Mono', monospace; font-size: 11px; font-weight: 600;
    letter-spacing: 1.5px; color: var(--text2); text-transform: uppercase;
  }
  .radar-panel-body { padding: 14px 16px; }

  .home-signal-feed { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
  .home-feed-header {
    padding: 14px 20px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between;
  }
  .home-feed-title {
    font-family: 'IBM Plex Mono', monospace; font-size: 12px; font-weight: 600;
    letter-spacing: 2px; color: var(--text2); text-transform: uppercase;
  }
  .home-feed-body { padding: 6px 20px; }
  .home-feed-item {
    display: flex; align-items: flex-start; gap: 12px; padding: 12px 0;
    border-bottom: 1px solid var(--border);
  }
  .home-feed-item:last-child { border-bottom: none; }
  .feed-dot {
    width: 10px; height: 10px; border-radius: 50%; margin-top: 3px;
    flex-shrink: 0; box-shadow: 0 0 6px currentColor;
  }
  .feed-dot.hiring { background: #fb923c; color: #fb923c; }
  .feed-dot.funding { background: #fbbf24; color: #fbbf24; }
  .feed-dot.warn { background: var(--red); color: var(--red); }
  .feed-dot.news { background: var(--green); color: var(--green); }
  .feed-text { flex: 1; }
  .feed-company { font-weight: 600; color: var(--text); font-size: 13px; }
  .feed-desc { color: var(--text3); font-size: 11px; margin-top: 2px; }
  .feed-time {
    font-family: 'IBM Plex Mono', monospace; font-size: 9px;
    color: var(--text3); white-space: nowrap; margin-left: auto;
  }

  @keyframes pulse-glow {
    0%, 100% { opacity: 1; box-shadow: 0 0 4px var(--green); }
    50% { opacity: 0.5; box-shadow: 0 0 8px var(--green); }
  }
  .pulse-live {
    display: inline-block; width: 6px; height: 6px; border-radius: 50%;
    background: var(--green); margin-right: 6px; animation: pulse-glow 2s ease-in-out infinite;
  }

  .streamlit-expanderHeader { font-family: 'DM Sans', sans-serif; }
</style>
"""


# ---------------------------------------------------------------------------
# Pipeline runner (from sidebar)
# ---------------------------------------------------------------------------

PIPELINE_STAGES = [
    ("job_classifier",      "collectors.job_classifier",       "run", "Classifying job CSVs..."),
    ("linkedin_collector",  "collectors.linkedin_stub",        "run", "Importing LinkedIn CSVs..."),
    ("job_posts_collector", "collectors.job_posts_stub",       "run", "Importing job postings..."),
    ("sec_edgar_collector", "collectors.sec_edgar",            "run", "Collecting SEC EDGAR filings..."),
    ("news_pr_collector",   "collectors.news_pr",              "run", "Collecting news/PR..."),
    ("funding_collector",   "collectors.funding",              "run", "Collecting funding data..."),
    ("competitive_intel",   "collectors.competitive_intel",    "run", "Collecting competitive intel..."),
    ("visitor_intent",      "collectors.visitor_intent",       "run", "Collecting visitor intent..."),
    ("filing_monitor",      "collectors.filing_monitor",       "run", "Monitoring filings..."),
    ("tech_stack",          "collectors.tech_stack",           "run", "Detecting tech stack..."),
    ("trigger_signals",     "signals.trigger_signals",         "run", "Detecting trigger signals..."),
    ("lead_scoring",        "scoring.lead_scoring",            "run", "Scoring leads..."),
    ("icp_scoring",         "scoring.icp_scoring",             "run", "Applying ICP scoring..."),
    ("data_cleanup_scoring","scoring.data_cleanup_scoring",    "run", "Scoring cleanup pain..."),
    ("lead_qualification", "scoring.lead_qualification",      "run", "Qualifying leads for pilot..."),
    ("linkedin_enrichment", "collectors.linkedin_enrichment",  "run", "Enriching from LinkedIn..."),
    ("apollo_enrichment",   "collectors.apollo_enrichment",    "run", "Enriching from Apollo..."),
    ("email_finder",        "collectors.email_finder",         "run", "Finding emails..."),
    ("weekly_digest",       "digest.weekly_digest",            "run", "Generating digest..."),
    ("outreach_engine",     "outreach.sequence_engine",        "run", "Planning outreach..."),
]


def run_pipeline_ui(progress_bar):
    """Run all pipeline stages with a progress bar. Returns results dict."""
    results = {}
    errors = []
    for i, (key, module_path, func_name, label) in enumerate(PIPELINE_STAGES):
        progress_bar.progress(i / len(PIPELINE_STAGES), text=label)
        try:
            mod = importlib.import_module(module_path)
            n = getattr(mod, func_name)()
            results[key] = n if isinstance(n, int) else 0
        except Exception as exc:
            results[key] = 0
            errors.append(f"{key}: {exc}")

    done_text = "Complete!" if not errors else f"Done with {len(errors)} error(s)"
    progress_bar.progress(1.0, text=done_text)
    if errors:
        results["_errors"] = errors
    return results


# ---------------------------------------------------------------------------
# Data queries
# ---------------------------------------------------------------------------

def _get_stats(conn):
    account_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    signal_count = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
    trigger_count = conn.execute("SELECT COUNT(*) FROM triggers").fetchone()[0]
    contact_count = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
    outreach_count = conn.execute("SELECT COUNT(*) FROM outreach WHERE status = 'planned'").fetchone()[0]
    hot_count = conn.execute(
        "SELECT COUNT(*) FROM leads WHERE score >= ?",
        (LEAD_TIERS.get("hot", 80),)
    ).fetchone()[0]
    strong_count = conn.execute(
        "SELECT COUNT(*) FROM leads WHERE score >= ? AND score < ?",
        (LEAD_TIERS.get("strong", 60), LEAD_TIERS.get("hot", 80))
    ).fetchone()[0]
    return {
        "accounts": account_count, "signals": signal_count,
        "triggers": trigger_count, "contacts": contact_count,
        "outreach": outreach_count, "hot": hot_count, "strong": strong_count,
    }


def _get_leads(conn):
    return conn.execute("""
        SELECT l.id, l.account_id, a.name, a.industry, a.size_band,
               l.score, l.signal_count, l.status, l.last_signal_date,
               l.icp_multiplier
        FROM leads l
        JOIN accounts a ON a.id = l.account_id
        WHERE l.score >= ?
        ORDER BY l.score DESC
    """, (MIN_DISPLAY_SCORE,)).fetchall()


def _get_signal_dist(conn):
    return conn.execute("""
        SELECT signal_type, COUNT(*) as cnt
        FROM signals GROUP BY signal_type ORDER BY cnt DESC
    """).fetchall()


def _get_source_dist(conn):
    return conn.execute("""
        SELECT source, COUNT(*) as cnt
        FROM triggers GROUP BY source ORDER BY cnt DESC
    """).fetchall()


def _get_recent_signals(conn, limit=10):
    return conn.execute("""
        SELECT s.signal_type, s.weight, s.source, s.created_at, a.name
        FROM signals s
        JOIN accounts a ON a.id = s.account_id
        ORDER BY s.created_at DESC
        LIMIT ?
    """, (limit,)).fetchall()


def _get_lead_signals(conn, account_id):
    return conn.execute("""
        SELECT signal_type, weight, source, created_at
        FROM signals WHERE account_id = ?
        ORDER BY created_at DESC
    """, (account_id,)).fetchall()


def _get_lead_contacts(conn, account_id):
    return conn.execute("""
        SELECT full_name, title, email, linkedin_url, source, confidence
        FROM contacts WHERE account_id = ?
    """, (account_id,)).fetchall()


def _get_lead_outreach(conn, account_id):
    return conn.execute("""
        SELECT o.status, o.channel, o.notes, o.created_at
        FROM outreach o
        JOIN contacts c ON c.id = o.contact_id
        WHERE c.account_id = ?
        ORDER BY o.created_at DESC
    """, (account_id,)).fetchall()


def _get_company_names(conn):
    """Get all company names for search."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT a.name FROM accounts a "
        "JOIN leads l ON l.account_id = a.id "
        "WHERE l.score >= ? ORDER BY a.name",
        (MIN_DISPLAY_SCORE,)
    ).fetchall()]


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

def _build_leads_csv(leads):
    """Build a CSV string from leads data."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Rank", "Account", "Industry", "Score", "Signals", "Tier", "ICP", "Last Signal", "Status"])
    for i, lead in enumerate(leads, 1):
        writer.writerow([
            i, lead["name"], lead["industry"] or "",
            f"{lead['score']:.1f}", lead["signal_count"] or 0,
            tier_label(lead["score"]).upper(),
            f"{(lead['icp_multiplier'] or 1.0):.1f}x",
            lead["last_signal_date"] or "", lead["status"] or "",
        ])
    return output.getvalue()


# ---------------------------------------------------------------------------
# Render: sidebar
# ---------------------------------------------------------------------------

def render_sidebar():
    with st.sidebar:
        # Branding
        st.markdown(
            '<div style="font-size:22px;font-weight:800;color:#f59e0b;'
            'letter-spacing:2px;line-height:1.1;font-family:\'DM Sans\',sans-serif;">'
            'FINANCE<br>LEAD<br>RADAR'
            '</div>'
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            'color:#64748b;letter-spacing:3px;margin-top:6px;text-transform:uppercase;">'
            '<span class="pulse-live"></span>'
            'Signal-Based Lead Scoring</div>',
            unsafe_allow_html=True,
        )

        # Pipeline runner
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1px;text-transform:uppercase;margin:16px 0 8px 0;">'
            'Run Pipeline</div>',
            unsafe_allow_html=True,
        )
        if st.button("Run Pipeline", type="primary", use_container_width=True):
            bar = st.progress(0, text="Starting...")
            results = run_pipeline_ui(bar)
            from datetime import datetime as _dt
            st.session_state["last_run"] = _dt.now().strftime("%b %d %H:%M")
            st.session_state["last_results"] = results
            if "_errors" in results:
                st.warning(f"Pipeline finished with {len(results['_errors'])} error(s).")
                for e in results["_errors"][:5]:
                    st.caption(f"  {e}")
            else:
                st.success("Done!")
            st.rerun()

        if "last_run" in st.session_state:
            st.caption(f"Last run: {st.session_state['last_run']}")

        st.divider()

        # Company search
        if DB_PATH.exists():
            with get_connection(DB_PATH) as conn:
                company_names = _get_company_names(conn)
                industries = [r[0] for r in conn.execute(
                    "SELECT DISTINCT a.industry FROM accounts a "
                    "JOIN leads l ON l.account_id = a.id "
                    "WHERE a.industry IS NOT NULL ORDER BY a.industry"
                ).fetchall()]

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
                        '<a href="/Lead_Intelligence" target="_self" '
                        'style="color:#f59e0b;font-size:12px;font-family:\'IBM Plex Mono\',monospace;">'
                        'View Intel &rarr;</a>',
                        unsafe_allow_html=True,
                    )
        else:
            company_names = []
            industries = []

        st.divider()

        # Filters
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1px;text-transform:uppercase;margin-bottom:8px;">'
            'Filters</div>',
            unsafe_allow_html=True,
        )

        tier_filter = st.selectbox(
            "Tier",
            ["All", "hot", "strong", "medium", "watchlist"],
            format_func=lambda t: t.upper() if t != "All" else "All Tiers",
        )

        sel_industries = st.multiselect("Industry", industries, default=[], placeholder="All industries")

        min_score = st.slider("Min Score", 0, 100, int(MIN_DISPLAY_SCORE), step=5)

        st.divider()

        # Quick stats
        if DB_PATH.exists():
            with get_connection(DB_PATH) as conn:
                stats = _get_stats(conn)
            st.markdown(
                f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;color:#94a3b8;">'
                f'<span style="color:#ef4444;font-weight:700;">{stats["hot"]}</span> hot  &middot;  '
                f'<span style="color:#f59e0b;font-weight:700;">{stats["strong"]}</span> strong  &middot;  '
                f'<span style="color:#64748b;">{stats["accounts"]}</span> total'
                f'</div>',
                unsafe_allow_html=True,
            )

    return tier_filter, sel_industries, float(min_score)


# ---------------------------------------------------------------------------
# Render: stat strip
# ---------------------------------------------------------------------------

def render_stat_strip(stats, lead_count):
    cards = [
        ("Accounts",     str(stats["accounts"]), "amber", f"{stats['hot']} hot, {stats['strong']} strong"),
        ("Hot Leads",    str(stats["hot"]),      "red",   "score 80+"),
        ("Signals",      str(stats["signals"]),  "green", f"{stats['triggers']} triggers"),
        ("Contacts",     str(stats["contacts"]), "cyan",  f"{stats['outreach']} outreach planned"),
        ("Scored Leads", str(lead_count),        "blue",  f"min score {MIN_DISPLAY_SCORE}"),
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
# Render: signal feed
# ---------------------------------------------------------------------------

def render_signal_feed(recent_signals):
    feed_items = ""
    for sig in recent_signals:
        dot_cls = SIGNAL_TAG_CLASS.get(sig["signal_type"], "news")
        label = sig["signal_type"].replace("_", " ").title()
        age = _days_ago(sig["created_at"])
        feed_items += (
            f'<div class="home-feed-item">'
            f'  <div class="feed-dot {dot_cls}"></div>'
            f'  <div class="feed-text">'
            f'    <div class="feed-company">{sig["name"]}</div>'
            f'    <div class="feed-desc">{label} (weight: {sig["weight"]})</div>'
            f'  </div>'
            f'  <div class="feed-time">{age}</div>'
            f'</div>'
        )

    body = feed_items or '<div style="color:#64748b;font-size:12px;padding:12px 0;">No signals yet.</div>'
    st.markdown(
        f'<div class="home-signal-feed">'
        f'  <div class="home-feed-header">'
        f'    <div class="home-feed-title">Recent Signals</div>'
        f'    <div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;color:#10b981;">'
        f'      <span class="pulse-live"></span>LIVE</div>'
        f'  </div>'
        f'  <div class="home-feed-body">{body}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Render: distributions
# ---------------------------------------------------------------------------

def render_distributions(signal_dist, source_dist):
    col_left, col_right = st.columns(2)

    with col_left:
        items_html = ""
        max_cnt = max((r["cnt"] for r in signal_dist), default=1)
        for row in signal_dist:
            pct = round(row["cnt"] / max_cnt * 100)
            cls = SIGNAL_TAG_CLASS.get(row["signal_type"], "news")
            dot_color = SIG_DOT_COLORS.get(cls, "#34d399")
            items_html += (
                f'<div style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">'
                f'  <div style="width:140px;font-size:12px;color:#94a3b8;white-space:nowrap;'
                f'  overflow:hidden;text-overflow:ellipsis;">'
                f'    {row["signal_type"].replace("_"," ").title()}</div>'
                f'  <div style="flex:1;height:6px;background:#252d3a;border-radius:3px;overflow:hidden;">'
                f'    <div style="height:100%;width:{pct}%;border-radius:3px;'
                f'    background:linear-gradient(90deg,{dot_color},{dot_color}88);"></div>'
                f'  </div>'
                f'  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                f'  color:#64748b;width:24px;text-align:right;">{row["cnt"]}</div>'
                f'</div>'
            )
        body = items_html or '<div style="color:#64748b;font-size:12px;">No signals yet.</div>'
        st.markdown(
            f'<div class="radar-panel">'
            f'  <div class="radar-panel-header"><div class="radar-panel-title">Signal Distribution</div></div>'
            f'  <div class="radar-panel-body">{body}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with col_right:
        items_html = ""
        max_cnt = max((r["cnt"] for r in source_dist), default=1)
        for row in source_dist:
            pct = round(row["cnt"] / max_cnt * 100)
            items_html += (
                f'<div style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">'
                f'  <div style="width:140px;font-size:12px;color:#94a3b8;white-space:nowrap;'
                f'  overflow:hidden;text-overflow:ellipsis;">{row["source"]}</div>'
                f'  <div style="flex:1;height:6px;background:#252d3a;border-radius:3px;overflow:hidden;">'
                f'    <div style="height:100%;width:{pct}%;border-radius:3px;'
                f'    background:linear-gradient(90deg,#06b6d4,#3b82f6);"></div>'
                f'  </div>'
                f'  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                f'  color:#64748b;width:24px;text-align:right;">{row["cnt"]}</div>'
                f'</div>'
            )
        body = items_html or '<div style="color:#64748b;font-size:12px;">No triggers yet.</div>'
        st.markdown(
            f'<div class="radar-panel">'
            f'  <div class="radar-panel-header"><div class="radar-panel-title">Data Sources</div></div>'
            f'  <div class="radar-panel-body">{body}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Render: lead table
# ---------------------------------------------------------------------------

def render_lead_table(leads, tier_filter, sel_industries, min_score):
    filtered = []
    for lead in leads:
        if lead["score"] < min_score:
            continue
        tier = tier_label(lead["score"])
        if tier_filter != "All" and tier != tier_filter:
            continue
        if sel_industries and lead["industry"] not in sel_industries:
            continue
        filtered.append(lead)

    if not filtered:
        st.info("No leads match your filters.")
        return

    # CSV download
    csv_data = _build_leads_csv(filtered)
    st.download_button(
        label="Export CSV",
        data=csv_data,
        file_name="finance_leads.csv",
        mime="text/csv",
    )

    max_score = max(lead["score"] for lead in filtered)

    rows_html = ""
    for i, lead in enumerate(filtered, 1):
        score = lead["score"]
        industry = lead["industry"] or ""
        icp = lead["icp_multiplier"] or 1.0
        icp_html = ""
        if icp > 1.0:
            icp_html = (
                f'<span style="font-family:\'IBM Plex Mono\',monospace;font-size:8px;'
                f'letter-spacing:1px;padding:2px 6px;border-radius:3px;'
                f'border:1px solid #f59e0b44;color:#f59e0b;background:#f59e0b11;">'
                f'ICP {icp:.1f}x</span>'
            )

        name_html = (
            f'<div>'
            f'  <span class="company-name">{lead["name"]}</span>'
            f'  <div class="company-sub">{industry}</div>'
            f'</div>'
        )

        bar = score_bar_html(score, max_score)
        sig_count = lead["signal_count"] or 0
        signals_html = f'<span class="company-sub">{sig_count} signal{"s" if sig_count != 1 else ""}</span>'
        badge = status_badge_html(score)
        freshness = _days_ago(lead["last_signal_date"])
        fresh_html = f'<span class="company-sub">{freshness}</span>'

        rows_html += (
            f'<tr>'
            f'  <td class="rank-num">{i:02d}</td>'
            f'  <td>{name_html}</td>'
            f'  <td>{bar}</td>'
            f'  <td>{signals_html}</td>'
            f'  <td>{fresh_html}</td>'
            f'  <td>{badge}</td>'
            f'  <td>{icp_html}</td>'
            f'</tr>'
        )

    st.markdown(
        f'<div class="section-hdr">'
        f'  <div class="section-hdr-title">Ranked Leads</div>'
        f'  <div class="section-hdr-line"></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    st.markdown(
        f'<div class="radar-panel">'
        f'<table class="lead-table">'
        f'<thead><tr>'
        f'  <th>#</th><th>Account</th><th>Score</th><th>Signals</th>'
        f'  <th>Last Signal</th><th>Tier</th><th>ICP</th>'
        f'</tr></thead>'
        f'<tbody>{rows_html}</tbody>'
        f'</table></div>',
        unsafe_allow_html=True,
    )

    # Lead details
    st.markdown(
        '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
        'color:#64748b;letter-spacing:1px;text-transform:uppercase;margin:16px 0 8px 0;">'
        'Lead Details</div>',
        unsafe_allow_html=True,
    )

    for lead in filtered:
        tier = tier_label(lead["score"])
        color = tier_color(lead["score"])
        icon = {"hot": "🔥", "strong": "⚡", "medium": "👀", "watchlist": "📋"}.get(tier, "📋")

        with st.expander(
            f"{icon} {lead['name']} -- {lead['score']:.1f} pts | "
            f"{lead['signal_count'] or 0} signals | {tier.upper()}"
        ):
            render_lead_detail(lead, color)


def render_lead_detail(lead, color):
    """Render detail view inside an expander."""
    # Header cards
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:{color};'
            f'font-size:28px;font-weight:700;line-height:1;">{lead["score"]:.1f}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">SCORE</div></div>',
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:#10b981;'
            f'font-size:28px;font-weight:700;line-height:1;">{lead["signal_count"] or 0}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">SIGNALS</div></div>',
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="color:#e2e8f0;font-size:14px;font-weight:600;">'
            f'{lead["industry"] or "Unknown"}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">INDUSTRY</div></div>',
            unsafe_allow_html=True,
        )
    with c4:
        icp = lead["icp_multiplier"] or 1.0
        icp_color = "#f59e0b" if icp > 1.0 else "#64748b"
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:{icp_color};'
            f'font-size:28px;font-weight:700;line-height:1;">{icp:.1f}x</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">ICP MULTIPLIER</div></div>',
            unsafe_allow_html=True,
        )

    st.markdown(
        f'<div style="height:2px;background:linear-gradient(90deg,{color},{color}44,transparent);'
        f'border-radius:1px;margin:12px 0;"></div>',
        unsafe_allow_html=True,
    )

    with get_connection(DB_PATH) as conn:
        signals = _get_lead_signals(conn, lead["account_id"])
        contacts = _get_lead_contacts(conn, lead["account_id"])
        outreach = _get_lead_outreach(conn, lead["account_id"])

    col_sigs, col_contacts = st.columns([2, 1])

    with col_sigs:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px;">'
            'Signals</div>',
            unsafe_allow_html=True,
        )
        if signals:
            for sig in signals:
                sig_cls = SIGNAL_TAG_CLASS.get(sig["signal_type"], "news")
                sig_color = SIG_DOT_COLORS.get(sig_cls, "#34d399")
                age = _days_ago(sig["created_at"])
                st.markdown(
                    f'<div style="background:#181e27;border-left:4px solid {sig_color};'
                    f'border-radius:6px;padding:10px 14px;margin-bottom:6px;">'
                    f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                    f'  <span style="font-weight:600;color:#e2e8f0;font-size:13px;">'
                    f'    {sig["signal_type"].replace("_"," ").title()}</span>'
                    f'  <span style="color:{sig_color};font-size:16px;font-weight:800;">'
                    f'    {sig["weight"]}<span style="color:#555;font-size:11px;"> pts</span></span>'
                    f'</div>'
                    f'<div style="color:#555;font-size:11px;margin-top:4px;">'
                    f'  {age} &middot; {sig["source"]}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.caption("No signals detected.")

    with col_contacts:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px;">'
            'Contacts</div>',
            unsafe_allow_html=True,
        )
        if contacts:
            for c in contacts:
                title_str = f' -- {c["title"]}' if c["title"] else ""
                email_html = f'<div style="color:#06b6d4;font-size:11px;">{c["email"]}</div>' if c["email"] else ""
                conf = c["confidence"] or "low"
                conf_color = {"high": "#10b981", "medium": "#f59e0b", "low": "#64748b"}.get(conf, "#64748b")
                st.markdown(
                    f'<div style="background:#181e27;border-radius:4px;'
                    f'padding:8px 10px;margin-bottom:4px;font-size:12px;">'
                    f'<span style="color:#e2e8f0;font-weight:600;">{c["full_name"]}</span>'
                    f'<span style="color:#888;">{title_str}</span> '
                    f'<span style="font-family:\'IBM Plex Mono\',monospace;font-size:8px;'
                    f'color:{conf_color};letter-spacing:1px;">{conf.upper()}</span>'
                    f'{email_html}'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.caption("No contacts found.")

        if outreach:
            st.markdown(
                '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;'
                'margin:12px 0 8px 0;">Outreach</div>',
                unsafe_allow_html=True,
            )
            for o in outreach:
                ch_icon = {"email": "📧", "linkedin": "💼", "phone": "📞"}.get(o["channel"], "📧")
                st.markdown(
                    f'<div style="background:#181e27;border-radius:4px;'
                    f'padding:6px 10px;margin-bottom:3px;font-size:12px;">'
                    f'{ch_icon} <span style="color:#e2e8f0;">{o["channel"]}</span>'
                    f' &middot; <span style="color:#64748b;">{o["status"]}</span>'
                    f'<br><span style="color:#555;font-size:10px;">{_days_ago(o["created_at"])}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    st.set_page_config(page_title="Finance Lead Radar", page_icon="💰", layout="wide", initial_sidebar_state="expanded")

    st.html(OPS_CENTER_CSS)
    init_db()

    tier_filter, sel_industries, min_score = render_sidebar()

    # Hero
    st.markdown(
        '<div style="padding:20px 0 10px 0;">'
        '  <div class="hero-title" style="font-family:\'DM Sans\',sans-serif;font-size:36px;'
        '  font-weight:800;letter-spacing:2px;color:#f59e0b;line-height:1;margin-bottom:4px;">'
        '  FINANCE LEAD RADAR</div>'
        '  <div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;'
        '  color:#64748b;letter-spacing:3px;text-transform:uppercase;">'
        '  Signal-Based Lead Scoring for CFO & Finance Services</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    if not DB_PATH.exists():
        st.warning("No database found. Run the pipeline first.")
        return

    with get_connection(DB_PATH) as conn:
        stats = _get_stats(conn)
        leads = _get_leads(conn)
        signal_dist = _get_signal_dist(conn)
        source_dist = _get_source_dist(conn)
        recent_signals = _get_recent_signals(conn)

    render_stat_strip(stats, len(leads))
    st.write("")

    if not leads:
        st.info("No scored leads yet. Drop CSV files into `data/inbox/` and run the pipeline.")
        return

    col_main, col_feed = st.columns([3, 1])

    with col_main:
        render_lead_table(leads, tier_filter, sel_industries, min_score)

    with col_feed:
        render_signal_feed(recent_signals)
        st.write("")
        render_distributions(signal_dist, source_dist)


# Do NOT auto-run here. Home.py calls main() as the multipage entry point.
