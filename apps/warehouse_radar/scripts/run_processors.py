"""
scripts/run_processors.py — Run all data processors.

Reads:  job_listings, news_mentions (WHERE processed=FALSE)
Writes: company_events
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from radar.db.database import init_db
from radar.processors.job_processor import run as run_job_processor
from radar.processors.news_processor import run as run_news_processor

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger(__name__)


def main() -> None:
    init_db()
    logger.info("=== Processors ===")

    n = run_job_processor()
    logger.info("Job processor: %d events created", n)

    n = run_news_processor()
    logger.info("News processor: %d events created", n)

    logger.info("Processors complete.")


if __name__ == "__main__":
    main()
