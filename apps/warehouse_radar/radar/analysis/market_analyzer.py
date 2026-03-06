"""
radar/analysis/market_analyzer.py

Core analysis engine for the Market Update module.
Aggregates signals, events, market data, developments, and leases
into a structured MarketReport object for a given region and period.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime

from radar.config import (
    ILLINOIS_MARKETS,
    MARKET_REGIONS,
    SUBMARKET_TO_REGION,
    SUBMARKETS,
)
from radar.db.database import get_all_score_deltas, get_connection

logger = logging.getLogger(__name__)


@dataclass
class MarketSnapshot:
    vacancy_rate_pct: float | None = None
    asking_rent_psf: float | None = None
    net_absorption_msf: float | None = None
    under_construction_msf: float | None = None
    deliveries_msf: float | None = None
    total_inventory_msf: float | None = None
    rent_growth_yoy_pct: float | None = None
    # Deltas from prior period
    vacancy_delta: float | None = None
    rent_delta: float | None = None
    absorption_delta: float | None = None


@dataclass
class DemandSummary:
    total_job_postings: int = 0
    companies_with_hiring_spikes: int = 0
    expansion_announcements: int = 0
    funding_rounds: int = 0
    total_funding_amount_m: float = 0.0
    new_market_entrants: int = 0
    pe_backed_deals: int = 0
    signals_by_submarket: dict[str, int] = field(default_factory=dict)


@dataclass
class SupplySummary:
    under_construction_sf: int = 0
    under_construction_count: int = 0
    delivered_sf: int = 0
    delivered_count: int = 0
    approved_sf: int = 0
    approved_count: int = 0
    spec_sf: int = 0
    bts_sf: int = 0
    pipeline_by_submarket: dict[str, int] = field(default_factory=dict)


@dataclass
class LeaseSummary:
    expiring_6mo_count: int = 0
    expiring_6mo_sf: int = 0
    expiring_12mo_count: int = 0
    expiring_12mo_sf: int = 0
    expiring_24mo_count: int = 0
    expiring_24mo_sf: int = 0


@dataclass
class TopMover:
    company_name: str = ""
    company_id: int = 0
    score: float = 0.0
    score_delta: float = 0.0
    reason: str = ""
    market_region: str | None = None


@dataclass
class SubmarketRanking:
    submarket: str = ""
    region: str = ""
    activity_score: float = 0.0
    vacancy_rate_pct: float | None = None
    asking_rent_psf: float | None = None
    signal_count: int = 0
    pipeline_sf: int = 0
    lease_expiry_count: int = 0


@dataclass
class MarketReport:
    """Complete market report for a region and period."""
    region: str = "All Illinois"
    quarter: str = ""
    generated_at: str = ""
    snapshot: MarketSnapshot = field(default_factory=MarketSnapshot)
    demand: DemandSummary = field(default_factory=DemandSummary)
    supply: SupplySummary = field(default_factory=SupplySummary)
    leases: LeaseSummary = field(default_factory=LeaseSummary)
    top_movers: list[TopMover] = field(default_factory=list)
    submarket_rankings: list[SubmarketRanking] = field(default_factory=list)
    active_lead_count: int = 0


def _get_submarkets_for_region(region: str | None) -> list[str] | None:
    """Return submarket list for a region, or None for 'All Illinois'."""
    if not region or region == "All Illinois":
        return None
    return ILLINOIS_MARKETS.get(region, [])


def _build_snapshot(quarter: str | None, region_subs: list[str] | None) -> MarketSnapshot:
    """Build market snapshot from the latest (or specified) market report."""
    snap = MarketSnapshot()

    with get_connection() as conn:
        # Find the latest 2 reports
        if quarter:
            reports = conn.execute(
                "SELECT id, quarter FROM market_reports WHERE quarter <= ? ORDER BY quarter DESC LIMIT 2",
                (quarter,),
            ).fetchall()
        else:
            reports = conn.execute(
                "SELECT id, quarter FROM market_reports ORDER BY quarter DESC LIMIT 2"
            ).fetchall()

        if not reports:
            return snap

        current_id = reports[0]["id"]
        prior_id = reports[1]["id"] if len(reports) > 1 else None

        # Determine which submarkets to aggregate for the snapshot
        # If region_subs matches all SUBMARKETS or is None, use OVERALL row
        # Otherwise, average the region's specific submarket rows
        use_overall = (region_subs is None or set(region_subs) == set(SUBMARKETS))

        if use_overall:
            row = conn.execute(
                "SELECT * FROM submarket_metrics WHERE report_id = ? AND submarket = 'OVERALL'",
                (current_id,),
            ).fetchone()
            if row:
                snap.vacancy_rate_pct = row["vacancy_rate_pct"]
                snap.asking_rent_psf = row["asking_rent_psf"]
                snap.net_absorption_msf = row["net_absorption_msf"]
                snap.under_construction_msf = row["under_construction_msf"]
                snap.deliveries_msf = row["deliveries_msf"]
                snap.total_inventory_msf = row["total_inventory_msf"]
                snap.rent_growth_yoy_pct = row["rent_growth_yoy_pct"]
        else:
            # Aggregate region-specific submarket data
            placeholders = ",".join(["?"] * len(region_subs))
            row = conn.execute(
                f"""
                SELECT
                    AVG(vacancy_rate_pct) AS vacancy_rate_pct,
                    AVG(asking_rent_psf) AS asking_rent_psf,
                    SUM(net_absorption_msf) AS net_absorption_msf,
                    SUM(under_construction_msf) AS under_construction_msf,
                    SUM(deliveries_msf) AS deliveries_msf,
                    SUM(total_inventory_msf) AS total_inventory_msf,
                    AVG(rent_growth_yoy_pct) AS rent_growth_yoy_pct
                FROM submarket_metrics
                WHERE report_id = ? AND submarket IN ({placeholders})
                """,
                (current_id, *region_subs),
            ).fetchone()
            if row and row["vacancy_rate_pct"] is not None:
                snap.vacancy_rate_pct = round(row["vacancy_rate_pct"], 1)
                snap.asking_rent_psf = round(row["asking_rent_psf"], 2) if row["asking_rent_psf"] else None
                snap.net_absorption_msf = round(row["net_absorption_msf"], 1) if row["net_absorption_msf"] else None
                snap.under_construction_msf = round(row["under_construction_msf"], 1) if row["under_construction_msf"] else None
                snap.deliveries_msf = round(row["deliveries_msf"], 1) if row["deliveries_msf"] else None
                snap.total_inventory_msf = round(row["total_inventory_msf"], 1) if row["total_inventory_msf"] else None
                snap.rent_growth_yoy_pct = round(row["rent_growth_yoy_pct"], 1) if row["rent_growth_yoy_pct"] else None

        # Compute deltas from prior period
        if prior_id:
            if use_overall:
                prior = conn.execute(
                    "SELECT * FROM submarket_metrics WHERE report_id = ? AND submarket = 'OVERALL'",
                    (prior_id,),
                ).fetchone()
            else:
                prior = conn.execute(
                    f"""
                    SELECT
                        AVG(vacancy_rate_pct) AS vacancy_rate_pct,
                        AVG(asking_rent_psf) AS asking_rent_psf,
                        SUM(net_absorption_msf) AS net_absorption_msf
                    FROM submarket_metrics
                    WHERE report_id = ? AND submarket IN ({placeholders})
                    """,
                    (prior_id, *region_subs),
                ).fetchone()

            if prior and row:
                cur_vac = snap.vacancy_rate_pct
                pri_vac = prior["vacancy_rate_pct"]
                if cur_vac is not None and pri_vac is not None:
                    snap.vacancy_delta = round(cur_vac - pri_vac, 2)
                cur_rent = snap.asking_rent_psf
                pri_rent = prior["asking_rent_psf"]
                if cur_rent is not None and pri_rent is not None:
                    snap.rent_delta = round(cur_rent - pri_rent, 2)
                cur_abs = snap.net_absorption_msf
                pri_abs = prior["net_absorption_msf"]
                if cur_abs is not None and pri_abs is not None:
                    snap.absorption_delta = round(cur_abs - pri_abs, 2)

    return snap


def _build_demand(lookback_days: int, region_subs: list[str] | None) -> DemandSummary:
    """Aggregate demand signals from events and signals tables."""
    demand = DemandSummary()

    with get_connection() as conn:
        # Total job postings
        row = conn.execute(
            "SELECT COUNT(*) FROM job_listings WHERE collected_at >= DATE('now', ? || ' days')",
            (f"-{lookback_days}",),
        ).fetchone()
        demand.total_job_postings = row[0] if row else 0

        # Companies with HIRING_SPIKE signals
        row = conn.execute(
            "SELECT COUNT(DISTINCT company_id) FROM signals "
            "WHERE signal_type = 'HIRING_SPIKE' AND created_at >= DATE('now', ? || ' days')",
            (f"-{lookback_days}",),
        ).fetchone()
        demand.companies_with_hiring_spikes = row[0] if row else 0

        # Expansion announcements
        row = conn.execute(
            "SELECT COUNT(*) FROM company_events "
            "WHERE event_type = 'expansion_announced' AND occurred_at >= DATE('now', ? || ' days')",
            (f"-{lookback_days}",),
        ).fetchone()
        demand.expansion_announcements = row[0] if row else 0

        # Funding rounds
        rows = conn.execute(
            "SELECT event_type, detail FROM company_events "
            "WHERE event_type IN ('funding_raised', 'growth_funding_raised', 'funding_announced') "
            "AND occurred_at >= DATE('now', ? || ' days')",
            (f"-{lookback_days}",),
        ).fetchall()
        demand.funding_rounds = len(rows)
        for r in rows:
            detail = r["detail"] or ""
            # Try to parse dollar amount from detail
            import re
            m = re.search(r"\$(\d+(?:\.\d+)?)M", detail)
            if m:
                demand.total_funding_amount_m += float(m.group(1))

        # New market entrants
        row = conn.execute(
            "SELECT COUNT(DISTINCT company_id) FROM signals "
            "WHERE signal_type = 'NEW_MARKET_ENTRY' AND created_at >= DATE('now', ? || ' days')",
            (f"-{lookback_days}",),
        ).fetchone()
        demand.new_market_entrants = row[0] if row else 0

        # PE-backed deals
        row = conn.execute(
            "SELECT COUNT(DISTINCT company_id) FROM signals "
            "WHERE signal_type = 'PE_BACKED_EXPANSION' AND created_at >= DATE('now', ? || ' days')",
            (f"-{lookback_days}",),
        ).fetchone()
        demand.pe_backed_deals = row[0] if row else 0

        # Signals by submarket (from leads table)
        subs = conn.execute(
            "SELECT target_submarket, COUNT(*) AS cnt FROM leads "
            "WHERE target_submarket IS NOT NULL AND score >= 20 "
            "GROUP BY target_submarket ORDER BY cnt DESC"
        ).fetchall()
        for r in subs:
            sub = r["target_submarket"]
            if region_subs is None or sub in region_subs:
                demand.signals_by_submarket[sub] = r["cnt"]

    return demand


def _build_supply(region_subs: list[str] | None) -> SupplySummary:
    """Aggregate supply pipeline from developments table."""
    supply = SupplySummary()

    with get_connection() as conn:
        # Under construction
        rows = conn.execute(
            "SELECT square_feet, building_type, submarket FROM developments "
            "WHERE status = 'under_construction'"
        ).fetchall()
        for r in rows:
            sf = r["square_feet"] or 0
            sub = r["submarket"]
            if region_subs and sub not in (region_subs or []):
                continue
            supply.under_construction_sf += sf
            supply.under_construction_count += 1
            if r["building_type"] == "spec":
                supply.spec_sf += sf
            elif r["building_type"] == "build_to_suit":
                supply.bts_sf += sf

        # Delivered (last 12 months)
        rows = conn.execute(
            "SELECT square_feet, submarket FROM developments "
            "WHERE status = 'delivered' AND actual_delivery >= DATE('now', '-365 days')"
        ).fetchall()
        for r in rows:
            sf = r["square_feet"] or 0
            sub = r["submarket"]
            if region_subs and sub not in (region_subs or []):
                continue
            supply.delivered_sf += sf
            supply.delivered_count += 1

        # Approved
        rows = conn.execute(
            "SELECT square_feet, submarket FROM developments "
            "WHERE status = 'approved'"
        ).fetchall()
        for r in rows:
            sf = r["square_feet"] or 0
            sub = r["submarket"]
            if region_subs and sub not in (region_subs or []):
                continue
            supply.approved_sf += sf
            supply.approved_count += 1

        # Pipeline by submarket
        rows = conn.execute(
            "SELECT submarket, SUM(square_feet) AS total_sf FROM developments "
            "WHERE status NOT IN ('delivered', 'cancelled') AND submarket IS NOT NULL "
            "GROUP BY submarket ORDER BY total_sf DESC"
        ).fetchall()
        for r in rows:
            sub = r["submarket"]
            if region_subs and sub not in (region_subs or []):
                continue
            supply.pipeline_by_submarket[sub] = r["total_sf"] or 0

    return supply


def _build_leases(region_subs: list[str] | None) -> LeaseSummary:
    """Aggregate lease expiration data."""
    leases = LeaseSummary()

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT square_feet, submarket, "
            "CAST(julianday(lease_end) - julianday('now') AS INTEGER) AS days_left "
            "FROM lease_expirations "
            "WHERE julianday(lease_end) > julianday('now')"
        ).fetchall()

        for r in rows:
            sub = r["submarket"]
            if region_subs and sub not in (region_subs or []):
                continue
            sf = r["square_feet"] or 0
            days = r["days_left"]
            if days <= 183:  # 6 months
                leases.expiring_6mo_count += 1
                leases.expiring_6mo_sf += sf
            if days <= 365:  # 12 months
                leases.expiring_12mo_count += 1
                leases.expiring_12mo_sf += sf
            if days <= 730:  # 24 months
                leases.expiring_24mo_count += 1
                leases.expiring_24mo_sf += sf

    return leases


def _build_top_movers(limit: int = 10, region_subs: list[str] | None = None) -> list[TopMover]:
    """Find leads with highest scores or biggest recent score changes."""
    movers = []

    # Get score deltas from history
    deltas = get_all_score_deltas(days_back=7)

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT l.company_id, c.name, l.score, l.market_region,
                   l.intelligence_summary, l.signal_count
            FROM leads l
            JOIN companies c ON c.id = l.company_id
            WHERE l.score >= 20
            ORDER BY l.score DESC
            LIMIT ?
            """,
            (limit * 2,),  # fetch extra, filter by region after
        ).fetchall()

        for r in rows:
            if region_subs is not None:
                # Filter by region — check if target_submarket is in the region
                sub_row = conn.execute(
                    "SELECT target_submarket FROM leads WHERE company_id = ?",
                    (r["company_id"],),
                ).fetchone()
                if sub_row and sub_row["target_submarket"] not in (region_subs or []):
                    continue

            summary = r["intelligence_summary"] or ""
            reason = summary.split(".")[0] + "." if "." in summary else summary[:80]

            movers.append(TopMover(
                company_name=r["name"],
                company_id=r["company_id"],
                score=r["score"],
                score_delta=deltas.get(r["company_id"], 0.0),
                reason=reason,
                market_region=r["market_region"],
            ))

            if len(movers) >= limit:
                break

    return movers


def _build_submarket_rankings(region_subs: list[str] | None) -> list[SubmarketRanking]:
    """Score and rank submarkets by overall activity level."""
    rankings: dict[str, SubmarketRanking] = {}

    # Initialize all relevant submarkets
    subs_to_rank = region_subs if region_subs else SUBMARKETS
    for sub in subs_to_rank:
        region = SUBMARKET_TO_REGION.get(sub, "Unknown")
        rankings[sub] = SubmarketRanking(submarket=sub, region=region)

    with get_connection() as conn:
        # Signal counts by submarket (from leads)
        rows = conn.execute(
            "SELECT target_submarket, COUNT(*) AS cnt, SUM(signal_count) AS total_sigs "
            "FROM leads WHERE target_submarket IS NOT NULL AND score >= 20 "
            "GROUP BY target_submarket"
        ).fetchall()
        for r in rows:
            sub = r["target_submarket"]
            if sub in rankings:
                rankings[sub].signal_count = r["total_sigs"] or 0

        # Pipeline SF by submarket
        rows = conn.execute(
            "SELECT submarket, SUM(square_feet) AS total_sf "
            "FROM developments WHERE status NOT IN ('delivered', 'cancelled') "
            "AND submarket IS NOT NULL GROUP BY submarket"
        ).fetchall()
        for r in rows:
            sub = r["submarket"]
            if sub in rankings:
                rankings[sub].pipeline_sf = r["total_sf"] or 0

        # Lease expirations by submarket
        rows = conn.execute(
            "SELECT submarket, COUNT(*) AS cnt FROM lease_expirations "
            "WHERE julianday(lease_end) - julianday('now') BETWEEN 0 AND 730 "
            "AND submarket IS NOT NULL GROUP BY submarket"
        ).fetchall()
        for r in rows:
            sub = r["submarket"]
            if sub in rankings:
                rankings[sub].lease_expiry_count = r["cnt"] or 0

        # Market metrics (latest report)
        report = conn.execute(
            "SELECT id FROM market_reports ORDER BY quarter DESC LIMIT 1"
        ).fetchone()
        if report:
            rows = conn.execute(
                "SELECT submarket, vacancy_rate_pct, asking_rent_psf "
                "FROM submarket_metrics WHERE report_id = ? AND submarket != 'OVERALL'",
                (report["id"],),
            ).fetchall()
            for r in rows:
                sub = r["submarket"]
                if sub in rankings:
                    rankings[sub].vacancy_rate_pct = r["vacancy_rate_pct"]
                    rankings[sub].asking_rent_psf = r["asking_rent_psf"]

    # Compute activity score: weighted combo of signals + pipeline + leases
    for r in rankings.values():
        r.activity_score = (
            r.signal_count * 3.0
            + (r.pipeline_sf / 100_000) * 2.0
            + r.lease_expiry_count * 5.0
        )

    # Sort by activity score descending
    result = sorted(rankings.values(), key=lambda x: x.activity_score, reverse=True)
    return result


def generate_market_report(
    region: str | None = None,
    quarter: str | None = None,
    lookback_days: int = 90,
) -> MarketReport:
    """Generate a complete market report for a region and period.

    Args:
        region: Market region name (e.g., "Chicago Metro", "Rockford").
                None or "All Illinois" for statewide.
        quarter: Specific quarter (e.g., "2026-Q1"). None for latest.
        lookback_days: How far back to look for demand signals.

    Returns:
        MarketReport dataclass with all analysis components.
    """
    region_subs = _get_submarkets_for_region(region)

    report = MarketReport(
        region=region or "All Illinois",
        quarter=quarter or _current_quarter(),
        generated_at=datetime.now().isoformat()[:19],
    )

    report.snapshot = _build_snapshot(quarter, region_subs)
    report.demand = _build_demand(lookback_days, region_subs)
    report.supply = _build_supply(region_subs)
    report.leases = _build_leases(region_subs)
    report.top_movers = _build_top_movers(10, region_subs)
    report.submarket_rankings = _build_submarket_rankings(region_subs)

    # Active lead count (filtered by region if applicable)
    with get_connection() as conn:
        if region_subs is not None and set(region_subs) != set(SUBMARKETS):
            placeholders = ",".join(["?"] * len(region_subs))
            row = conn.execute(
                f"""SELECT COUNT(*) FROM leads
                WHERE score >= 20
                  AND (target_submarket IN ({placeholders}) OR market_region = ?)""",
                (*region_subs, region or ""),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) FROM leads WHERE score >= 20").fetchone()
        report.active_lead_count = row[0] if row else 0

    logger.info("Market report generated: region=%s quarter=%s leads=%d",
                report.region, report.quarter, report.active_lead_count)
    return report


def _current_quarter() -> str:
    """Return current quarter string like '2026-Q1'."""
    today = date.today()
    q = (today.month - 1) // 3 + 1
    return f"{today.year}-Q{q}"
