"""
scripts/run_scoring.py — Run the lead scoring engine.

Reads:  signals, companies
Writes: leads
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from radar.db.database import init_db, get_ranked_leads
from radar.scoring.lead_scoring import run as run_scorer
from radar.config import MIN_DISPLAY_SCORE

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger(__name__)


def main() -> None:
    init_db()
    logger.info("=== Lead Scoring ===")

    n = run_scorer()
    logger.info("Scorer: %d leads upserted", n)

    leads = get_ranked_leads(min_score=MIN_DISPLAY_SCORE)
    if leads:
        print(f"\n{'#':<4} {'Company':<35} {'Score':>6}  {'Sigs':>4}  {'Status'}")
        print("-" * 65)
        for i, lead in enumerate(leads, 1):
            print(f"{i:<4} {lead['company_name']:<35} {lead['score']:>6.1f}  {lead['signal_count']:>4}  {lead['status']}")
    else:
        print("No leads above minimum score threshold.")


if __name__ == "__main__":
    main()
