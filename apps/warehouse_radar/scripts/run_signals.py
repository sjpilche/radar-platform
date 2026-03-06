"""
scripts/run_signals.py — Run the signal detection engine.

Reads:  company_events
Writes: signals
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from radar.db.database import init_db
from radar.signals.hiring_signals import run as run_hiring
from radar.signals.expansion_signals import run as run_expansion

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger(__name__)


def main() -> None:
    init_db()
    logger.info("=== Signal Detection ===")

    n = run_hiring()
    logger.info("Hiring signals: %d new signals", n)

    n = run_expansion()
    logger.info("Expansion signals: %d new signals", n)

    logger.info("Signal detection complete.")


if __name__ == "__main__":
    main()
