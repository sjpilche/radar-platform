"""
radar/processors/job_processor.py

Processes raw job_listings into normalized company_events.

For each unprocessed job listing:
  1. Categorize the job title → event_type
  2. Resolve company name → companies.id (creating company if needed)
  3. Insert a company_event
  4. Mark the job listing as processed

Writes to:  company_events, companies
Reads from: job_listings (WHERE processed=FALSE)

Does NOT write signals. That is the signal engine's job.
"""

import logging
from datetime import date

from radar.config import (
    CITY_TO_SUBMARKET,
    LOGISTICS_EXEC_KEYWORDS,
    SUBMARKET_TO_REGION,
    WAREHOUSE_JOB_KEYWORDS,
    WAREHOUSE_MANAGER_KEYWORDS,
)
from radar.db.database import (
    get_unprocessed_job_listings,
    get_or_create_company,
    insert_company_event,
    mark_job_listing_processed,
)
from radar.utils.noise_filter import is_noise_company

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Title classification
# ---------------------------------------------------------------------------

def _classify_job_title(title: str) -> str | None:
    """Return an event_type for the given job title, or None if not relevant.

    Priority order: exec roles > manager roles > general warehouse roles.
    Returns None for jobs that are not warehouse/logistics relevant.
    """
    lower = title.lower()

    # Highest priority: executive / director roles
    if any(kw in lower for kw in LOGISTICS_EXEC_KEYWORDS):
        return "logistics_exec_hire"

    # Manager roles
    if any(kw in lower for kw in WAREHOUSE_MANAGER_KEYWORDS):
        return "warehouse_manager_hire"

    # General warehouse / operations roles
    if any(kw in lower for kw in WAREHOUSE_JOB_KEYWORDS):
        return "warehouse_hire"

    return None  # not relevant — skip


def _detect_submarket(location: str | None) -> str | None:
    """Try to match a job location string to a known submarket via city lookup."""
    if not location:
        return None
    # Location strings often look like "Joliet, IL" or "Elk Grove Village, Illinois"
    # Normalize and try to match the city portion
    lower = location.lower().strip()
    # Try direct match first
    if lower in CITY_TO_SUBMARKET:
        return CITY_TO_SUBMARKET[lower]
    # Try the part before the first comma (city name)
    city = lower.split(",")[0].strip()
    if city in CITY_TO_SUBMARKET:
        return CITY_TO_SUBMARKET[city]
    return None


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run() -> int:
    """Process all unprocessed job listings into company_events.

    Returns the number of events created.
    """
    listings = get_unprocessed_job_listings()
    if not listings:
        logger.info("Job processor: no unprocessed listings.")
        return 0

    logger.info("Job processor: %d unprocessed listings to classify.", len(listings))

    events_created  = 0
    skipped_irrel   = 0
    skipped_noise   = 0
    skipped_unknown = 0

    for listing in listings:
        listing_id    = listing["id"]
        company_name  = listing["company_name"]
        job_title     = listing["job_title"]
        date_posted   = listing["date_posted"]
        location      = listing["location"]

        # Classify the job title
        event_type = _classify_job_title(job_title)

        if event_type is None:
            logger.debug("  SKIP  [%d]  %r — not warehouse/logistics", listing_id, job_title)
            mark_job_listing_processed(listing_id)
            skipped_irrel += 1
            continue

        # Skip entries with unknown company (likely parse failures)
        if not company_name or company_name.strip().lower() in ("unknown", ""):
            logger.debug("  SKIP  [%d]  unknown company — %r", listing_id, job_title)
            mark_job_listing_processed(listing_id)
            skipped_unknown += 1
            continue

        # Belt-and-suspenders: filter noise companies that slipped past the collector
        noise, reason = is_noise_company(company_name)
        if noise:
            logger.debug("  NOISE  [%d]  %r — %s", listing_id, company_name, reason)
            mark_job_listing_processed(listing_id)
            skipped_noise += 1
            continue

        # Resolve company name to a companies.id
        company_id = get_or_create_company(company_name.strip())

        # Parse occurred_at date
        try:
            if isinstance(date_posted, str) and date_posted:
                occurred_at = date.fromisoformat(date_posted)
            elif isinstance(date_posted, date):
                occurred_at = date_posted
            else:
                occurred_at = date.today()
        except ValueError:
            occurred_at = date.today()

        # Auto-detect submarket from job location
        submarket = _detect_submarket(location)
        region = SUBMARKET_TO_REGION.get(submarket, "") if submarket else ""

        location_str = location or "Illinois"
        if submarket:
            location_str = f"{location} [{submarket}]"
        detail = f"{job_title} — {location_str}"

        insert_company_event(
            company_id=company_id,
            event_type=event_type,
            source_table="job_listings",
            source_id=listing_id,
            occurred_at=occurred_at,
            detail=detail,
        )

        mark_job_listing_processed(listing_id)
        events_created += 1
        logger.debug(
            "  EVENT  company_id=%d  type=%s  job=%r",
            company_id, event_type, job_title,
        )

    logger.info(
        "Job processor done. Events: %d  |  Irrelevant: %d  |  Noise: %d  |  Unknown company: %d",
        events_created, skipped_irrel, skipped_noise, skipped_unknown,
    )
    return events_created


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    from radar.db.database import init_db
    init_db()
    run()
