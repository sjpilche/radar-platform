"""
scripts/run_collectors.py — Run all data collectors.

Writes to: job_listings, news_mentions (raw tables only).
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from radar.db.database import init_db
from radar.collectors.jobs.jsearch_collector import run as run_jsearch
from radar.collectors.news.news_collector import run as run_news

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger(__name__)


def main() -> None:
    init_db()
    logger.info("=== Collectors ===")

    n = run_jsearch()
    logger.info("JSearch: %d new job listings", n)

    n = run_news()
    logger.info("News: %d new mentions", n)

    logger.info("Collectors complete.")


if __name__ == "__main__":
    main()
