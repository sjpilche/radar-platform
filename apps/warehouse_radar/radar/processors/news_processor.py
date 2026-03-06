"""
radar/processors/news_processor.py

Processes raw news_mentions into normalized company_events.

For each unprocessed news mention:
  1. Classify the headline → event_type
  2. Resolve company name → companies.id (creating company if needed)
  3. Insert a company_event
  4. Mark the news mention as processed

Skips articles where:
  - company_name is UNKNOWN and we can't resolve it from the headline
  - headline doesn't match any expansion/funding/market-entry keywords
  - no Chicago/Midwest geographic relevance (for broad geo searches)

Writes to:  company_events, companies
Reads from: news_mentions (WHERE processed=FALSE)
"""

import logging
import re
from datetime import date
from typing import Optional

from radar.config import (
    ILLINOIS_GEO_KEYWORDS,
    EXPANSION_KEYWORDS,
    FUNDING_KEYWORDS,
    FUNDING_THRESHOLD_M,
    GROWTH_FUNDING_THRESHOLD_M,
    LOCATION_CONSTRAINT_KEYWORDS,
    PE_KEYWORDS,
    SERIES_ROUND_KEYWORDS,
)
from radar.db.database import (
    get_unprocessed_news_mentions,
    get_or_create_company,
    insert_company_event,
    mark_news_mention_processed,
)
from radar.utils.noise_filter import is_noise_company

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Classification helpers
# ---------------------------------------------------------------------------

def _is_illinois_relevant(headline: str) -> bool:
    """Return True if the headline mentions any Illinois geography keyword."""
    lower = headline.lower()
    return any(kw in lower for kw in ILLINOIS_GEO_KEYWORDS)


def _classify_headline(headline: str) -> Optional[str]:
    """
    Map a headline to an event_type.

    Returns one of:
        market_entry, location_constraints, pe_backed,
        funding_raised, funding_announced,
        expansion_announced, manufacturing_expansion
    Or None if the headline isn't relevant.

    Priority: market_entry > location_constraints > PE > funding > expansion > manufacturing
    """
    lower = headline.lower()

    # Market entry — most specific, highest signal value
    market_entry_phrases = [
        "enters", "entering", "new market", "expand into", "expanding into",
        "move into", "moving into", "launch in", "launching in",
        "opens in chicago", "opening in chicago", "comes to chicago",
        "opens in illinois", "opening in illinois", "comes to illinois",
        "opens in rockford", "opens in springfield", "opens in peoria",
        "expanding to illinois", "entering illinois market",
    ]
    if any(p in lower for p in market_entry_phrases):
        return "market_entry"

    # Location constraints — company outgrowing current space
    if any(kw in lower for kw in LOCATION_CONSTRAINT_KEYWORDS):
        return "location_constraints"

    # PE-backed — private equity involvement signals expansion capital
    if any(kw in lower for kw in PE_KEYWORDS):
        # Only if also mentions logistics/warehouse/distribution context
        context_words = ["warehouse", "logistics", "distribution", "supply chain",
                         "fulfillment", "industrial", "freight", "shipping"]
        if any(cw in lower for cw in context_words):
            return "pe_backed"

    # Funding — check for dollar amounts + funding keywords
    if any(kw in lower for kw in FUNDING_KEYWORDS):
        return "funding_raised"

    # Series round without dollar amount (e.g. "Company raises Series B")
    if any(kw in lower for kw in SERIES_ROUND_KEYWORDS):
        return "funding_announced"

    # Expansion — distribution center, warehouse, logistics hub
    if any(kw in lower for kw in EXPANSION_KEYWORDS):
        return "expansion_announced"

    # Manufacturing capacity growth
    manufacturing_phrases = [
        "manufacturing", "production capacity", "plant expansion",
        "new plant", "factory", "production facility",
    ]
    if any(p in lower for p in manufacturing_phrases):
        return "manufacturing_expansion"

    return None


def _extract_funding_amount(headline: str) -> Optional[float]:
    """
    Try to parse a dollar amount in millions from a headline.

    Patterns: "$18M", "$1.2B", "$50 million", "18 million"
    Returns the amount in millions, or None.
    """
    patterns = [
        (r"\$(\d+(?:\.\d+)?)\s*B(?:illion)?",  1_000.0),   # $1.2B → 1200M
        (r"\$(\d+(?:\.\d+)?)\s*M(?:illion)?",  1.0),        # $18M
        (r"(\d+(?:\.\d+)?)\s*billion",          1_000.0),
        (r"(\d+(?:\.\d+)?)\s*million",          1.0),
    ]
    for pattern, multiplier in patterns:
        m = re.search(pattern, headline, re.IGNORECASE)
        if m:
            return float(m.group(1)) * multiplier
    return None


def _resolve_company(company_name: str, headline: str) -> Optional[int]:
    """
    Return a company_id. Creates new company record if needed.
    Returns None only when company_name is unusable.
    """
    name = company_name.strip()

    if not name or name.upper() == "UNKNOWN":
        # Last-ditch attempt: try to parse company from headline
        # Look for capitalized phrase before action verb
        m = re.match(
            r"^([A-Z][A-Za-z0-9&',\.\-]+(?: [A-Z][A-Za-z0-9&',\.\-]+){0,4})\s+(?:announces?|plans?|opens?|expands?|acquires?|raises?|to open|to expand)",
            headline.strip(),
        )
        if m:
            name = m.group(1).strip().rstrip(".,")
        else:
            return None

    if len(name) < 3:
        return None

    return get_or_create_company(name)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run() -> int:
    """Process all unprocessed news mentions into company_events.

    Returns the number of events created.
    """
    mentions = get_unprocessed_news_mentions()
    if not mentions:
        logger.info("News processor: no unprocessed mentions.")
        return 0

    logger.info("News processor: %d unprocessed mentions to classify.", len(mentions))

    events_created     = 0
    skipped_irrelevant = 0
    skipped_no_company = 0
    skipped_no_geo     = 0
    skipped_noise      = 0

    for mention in mentions:
        mention_id   = mention["id"]
        company_name = mention["company_name"] or "UNKNOWN"
        headline     = mention["headline"] or ""
        date_str     = mention["published_date"]
        source       = mention["source"] or "news"

        # Special-source records bypass geo filter and get dedicated classification
        if source == "warn_act":
            event_type = "workforce_restructuring"
        elif source == "building_permit":
            event_type = "expansion_permit"
        elif source == "sec_filing":
            event_type = "corporate_expansion"
        else:
            # Require Illinois/Midwest relevance for UNKNOWN-company articles
            # (company-targeted articles skip geo filter since they're already targeted)
            if company_name.upper() == "UNKNOWN" and not _is_illinois_relevant(headline):
                logger.debug("  SKIP  [%d]  no geo relevance: %r", mention_id, headline[:60])
                mark_news_mention_processed(mention_id)
                skipped_no_geo += 1
                continue
            event_type = _classify_headline(headline)
        if event_type is None:
            logger.debug("  SKIP  [%d]  no signal keyword: %r", mention_id, headline[:60])
            mark_news_mention_processed(mention_id)
            skipped_irrelevant += 1
            continue

        # Resolve company
        company_id = _resolve_company(company_name, headline)
        if company_id is None:
            logger.debug("  SKIP  [%d]  can't resolve company from: %r", mention_id, headline[:60])
            mark_news_mention_processed(mention_id)
            skipped_no_company += 1
            continue

        # Filter noise companies (staffing agencies, gig platforms, etc.)
        resolved_name = company_name if company_name.upper() != "UNKNOWN" else headline[:50]
        noise, reason = is_noise_company(resolved_name)
        if noise:
            logger.debug("  NOISE  [%d]  %r — %s", mention_id, resolved_name, reason)
            mark_news_mention_processed(mention_id)
            skipped_noise += 1
            continue

        # Enrich funding events with amount detail
        detail = headline[:200]
        if event_type in ("funding_raised", "funding_announced"):
            amount = _extract_funding_amount(headline)
            if amount:
                # Upgrade based on amount
                if amount >= GROWTH_FUNDING_THRESHOLD_M:
                    event_type = "growth_funding_raised"
                else:
                    event_type = "funding_raised"
                detail = f"${amount:.0f}M raised — {headline[:150]}"
            elif event_type == "funding_raised":
                # Had funding keywords but no parseable amount — treat as announcement
                event_type = "funding_announced"

        # Parse date
        try:
            occurred_at = date.fromisoformat(date_str[:10]) if date_str else date.today()
        except ValueError:
            occurred_at = date.today()

        insert_company_event(
            company_id=company_id,
            event_type=event_type,
            source_table="news_mentions",
            source_id=mention_id,
            occurred_at=occurred_at,
            detail=detail,
        )

        mark_news_mention_processed(mention_id)
        events_created += 1

        logger.debug(
            "  EVENT  company_id=%d  type=%s  headline=%r",
            company_id, event_type, headline[:60],
        )

    logger.info(
        "News processor done. Events: %d  |  No keyword: %d  |  No company: %d  |  No geo: %d  |  Noise: %d",
        events_created, skipped_irrelevant, skipped_no_company, skipped_no_geo, skipped_noise,
    )
    return events_created


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    from radar.db.database import init_db
    init_db()
    run()
