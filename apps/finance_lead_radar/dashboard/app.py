"""
apps/finance_lead_radar/dashboard/app.py -- Streamlit dashboard for Finance Lead Radar.

Run with:
    streamlit run apps/finance_lead_radar/dashboard/app.py
"""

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
from radar_core.dashboard.components import tier_label, score_bar_html

# Schema paths
_CORE_SCHEMA = _REPO_ROOT / "radar_core" / "db" / "schema_core.sql"
_APP_SCHEMA  = _APP_DIR / "db" / "schema_app.sql"


def init_db():
    core_init_db(DB_PATH, [_CORE_SCHEMA, _APP_SCHEMA])


def main():
    st.set_page_config(page_title="Finance Lead Radar", layout="wide")

    init_db()

    st.title("Finance Lead Radar")
    st.caption("Signal-based lead scoring for CFO & finance services")

    if not DB_PATH.exists():
        st.warning("No database found. Run the pipeline first.")
        return

    with get_connection(DB_PATH) as conn:
        leads = conn.execute("""
            SELECT a.name, l.score, l.signal_count, l.status, l.last_signal_date
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.score >= ?
            ORDER BY l.score DESC
        """, (MIN_DISPLAY_SCORE,)).fetchall()

        account_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        signal_count = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]

    # Stats
    col1, col2, col3 = st.columns(3)
    col1.metric("Accounts", account_count)
    col2.metric("Signals", signal_count)
    col3.metric("Scored Leads", len(leads))

    st.divider()

    if not leads:
        st.info("No scored leads yet. Drop CSV files into `data/inbox/` and run the pipeline.")
        st.code("python apps/finance_lead_radar/main.py --full-run", language="bash")
        return

    # Lead table
    st.subheader("Ranked Leads")
    for lead in leads:
        tier = tier_label(lead["score"], LEAD_TIERS)
        with st.container():
            c1, c2, c3, c4 = st.columns([3, 1, 1, 2])
            c1.write(f"**{lead['name']}**")
            c2.write(f"Score: {lead['score']:.1f}")
            c3.write(f"{lead['signal_count']} signals")
            c4.write(f"Tier: {tier} | Status: {lead['status']}")


if __name__ == "__main__":
    main()
else:
    main()
