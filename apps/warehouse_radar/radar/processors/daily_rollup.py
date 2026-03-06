"""
radar/processors/daily_rollup.py -- Daily job posting rollup processor.

Aggregates company_events (warehouse_hire, warehouse_manager_hire,
logistics_exec_hire) into the job_posting_daily table for surge detection.

Runs after job_processor in the pipeline. Idempotent: safe to re-run.
"""

import logging
from radar.db.database import get_connection, upsert_daily_rollup

logger = logging.getLogger(__name__)


def run() -> int:
    """Rebuild job_posting_daily from company_events. Returns rows upserted."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                company_id,
                DATE(occurred_at) AS post_date,
                COUNT(*) AS count,
                SUM(CASE WHEN event_type = 'warehouse_hire' THEN 1 ELSE 0 END) AS wh_count,
                SUM(CASE WHEN event_type = 'warehouse_manager_hire' THEN 1 ELSE 0 END) AS mgr_count,
                SUM(CASE WHEN event_type = 'logistics_exec_hire' THEN 1 ELSE 0 END) AS exec_count
            FROM company_events
            WHERE event_type IN ('warehouse_hire', 'warehouse_manager_hire', 'logistics_exec_hire')
            GROUP BY company_id, DATE(occurred_at)
            """
        ).fetchall()

    upserted = 0
    for row in rows:
        upsert_daily_rollup(
            company_id=row["company_id"],
            post_date=row["post_date"],
            count=row["count"],
            wh_count=row["wh_count"],
            mgr_count=row["mgr_count"],
            exec_count=row["exec_count"],
        )
        upserted += 1

    logger.info("Daily rollup: %d company-day rows upserted", upserted)
    return upserted
