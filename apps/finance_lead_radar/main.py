"""
apps/finance_lead_radar/main.py -- Finance Lead Radar pipeline orchestrator.

Usage:
    python apps/finance_lead_radar/main.py --full-run    Run full pipeline
    python apps/finance_lead_radar/main.py               Print current leads
"""

import argparse
import logging
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
_APP_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _APP_DIR.parent.parent

for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, DATA_DIR, MIN_DISPLAY_SCORE
from radar_core.db.database import init_db as core_init_db, get_connection
from radar_core.pipeline.runner import run_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Schema files: core first, then app-specific
_CORE_SCHEMA = _REPO_ROOT / "radar_core" / "db" / "schema_core.sql"
_APP_SCHEMA  = _APP_DIR / "db" / "schema_app.sql"


def init_db() -> None:
    """Initialize the finance radar database."""
    core_init_db(DB_PATH, [_CORE_SCHEMA, _APP_SCHEMA])


def print_leads() -> None:
    if not DB_PATH.exists():
        print("\nNo database yet. Run: python apps/finance_lead_radar/main.py --full-run")
        return

    with get_connection(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT a.name, l.score, l.signal_count, l.status, l.last_signal_date
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.score >= ?
            ORDER BY l.score DESC
            LIMIT 20
        """, (MIN_DISPLAY_SCORE,)).fetchall()

    if not rows:
        print("\nNo leads scored yet. Run: python apps/finance_lead_radar/main.py --full-run")
        return

    print(f"\n{'#':<4} {'Account':<35} {'Score':>6}  {'Sigs':>4}  {'Status':<14}  Last Signal")
    print("-" * 82)
    for i, row in enumerate(rows, 1):
        print(
            f"{i:<4} {row['name']:<35} {row['score']:>6.1f}  "
            f"{row['signal_count']:>4}  {row['status']:<14}  "
            f"{row['last_signal_date'] or '-'}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Finance Lead Radar")
    parser.add_argument("--full-run", action="store_true", help="Run full pipeline")
    args = parser.parse_args()

    init_db()

    if args.full_run:
        logger.info("=== Finance Lead Radar pipeline ===")

        stages = [
            ("linkedin_collector",  "collectors.linkedin_stub",      "run"),
            ("job_posts_collector", "collectors.job_posts_stub",     "run"),
            ("trigger_signals",     "signals.trigger_signals",       "run"),
            ("lead_scoring",        "scoring.lead_scoring",          "run"),
        ]

        upstream = {
            "trigger_signals": {"linkedin_collector", "job_posts_collector"},
            "lead_scoring":    {"trigger_signals"},
        }

        results = run_pipeline(DB_PATH, stages, upstream)
        logger.info("=== Pipeline complete: %s ===", results)

    print_leads()


if __name__ == "__main__":
    main()
