"""
radar/analysis/market_narrative.py

Generates written market update narratives from MarketReport data.
Produces broker-ready prose suitable for market reports, emails, and presentations.
"""

from radar.analysis.market_analyzer import MarketReport


def generate_market_narrative(report: MarketReport) -> str:
    """Generate a 3-4 paragraph market update narrative from a MarketReport.

    Returns a broker-ready text summary covering:
    1. Market conditions overview (vacancy, rent, absorption)
    2. Demand signals (hiring, expansion, funding)
    3. Supply pipeline
    4. Outlook
    """
    paragraphs = []

    # Paragraph 1: Market Conditions
    paragraphs.append(_conditions_paragraph(report))

    # Paragraph 2: Demand Activity
    paragraphs.append(_demand_paragraph(report))

    # Paragraph 3: Supply Pipeline
    paragraphs.append(_supply_paragraph(report))

    # Paragraph 4: Lease Activity & Outlook
    paragraphs.append(_outlook_paragraph(report))

    return "\n\n".join(p for p in paragraphs if p)


def _conditions_paragraph(report: MarketReport) -> str:
    snap = report.snapshot
    region = report.region

    if snap.vacancy_rate_pct is None:
        return (
            f"The {region} industrial market is being actively monitored. "
            f"Upload market reports to enable conditions analysis."
        )

    parts = [f"The {region} industrial market"]

    # Vacancy direction
    if snap.vacancy_delta is not None:
        if snap.vacancy_delta < -0.2:
            parts.append(f"tightened to {snap.vacancy_rate_pct:.1f}% vacancy")
        elif snap.vacancy_delta > 0.2:
            parts.append(f"softened to {snap.vacancy_rate_pct:.1f}% vacancy")
        else:
            parts.append(f"held steady at {snap.vacancy_rate_pct:.1f}% vacancy")
    else:
        parts.append(f"sits at {snap.vacancy_rate_pct:.1f}% vacancy")

    # Rent
    if snap.asking_rent_psf is not None:
        if snap.rent_delta is not None and snap.rent_delta > 0:
            parts.append(
                f"with asking rents climbing to ${snap.asking_rent_psf:.2f}/SF "
                f"(+${snap.rent_delta:.2f} QoQ)"
            )
        elif snap.asking_rent_psf:
            parts.append(f"with asking rents at ${snap.asking_rent_psf:.2f}/SF")

    sentence1 = " ".join(parts) + "."

    # Absorption
    absorption_note = ""
    if snap.net_absorption_msf is not None:
        if snap.net_absorption_msf > 0:
            absorption_note = (
                f" Net absorption was positive at {snap.net_absorption_msf:.1f}M SF, "
                f"reflecting continued tenant demand."
            )
        elif snap.net_absorption_msf < 0:
            absorption_note = (
                f" Net absorption was negative at {snap.net_absorption_msf:.1f}M SF, "
                f"indicating softening demand."
            )
        else:
            absorption_note = " Net absorption was flat this period."

    # Rent growth
    growth_note = ""
    if snap.rent_growth_yoy_pct is not None and snap.rent_growth_yoy_pct > 0:
        growth_note = f" Year-over-year rent growth stands at {snap.rent_growth_yoy_pct:.1f}%."

    return sentence1 + absorption_note + growth_note


def _demand_paragraph(report: MarketReport) -> str:
    d = report.demand

    if d.total_job_postings == 0 and d.expansion_announcements == 0:
        return (
            f"Demand signals are still building. Run the pipeline to collect "
            f"the latest hiring and expansion data."
        )

    parts = [f"On the demand side, the radar detected {d.total_job_postings} warehouse-related "
             f"job postings in the monitoring period"]

    if d.companies_with_hiring_spikes > 0:
        parts.append(
            f"with {d.companies_with_hiring_spikes} "
            f"{'companies' if d.companies_with_hiring_spikes > 1 else 'company'} "
            f"showing hiring spike activity"
        )

    sentence1 = ", ".join(parts) + "."

    detail_parts = []
    if d.expansion_announcements > 0:
        detail_parts.append(f"{d.expansion_announcements} expansion announcement{'s' if d.expansion_announcements != 1 else ''}")
    if d.funding_rounds > 0:
        funding_str = f"{d.funding_rounds} funding round{'s' if d.funding_rounds != 1 else ''}"
        if d.total_funding_amount_m > 0:
            funding_str += f" totaling ${d.total_funding_amount_m:.0f}M"
        detail_parts.append(funding_str)
    if d.new_market_entrants > 0:
        detail_parts.append(f"{d.new_market_entrants} new market entrant{'s' if d.new_market_entrants != 1 else ''}")
    if d.pe_backed_deals > 0:
        detail_parts.append(f"{d.pe_backed_deals} PE-backed deal{'s' if d.pe_backed_deals != 1 else ''}")

    if detail_parts:
        sentence2 = " Notable activity includes " + ", ".join(detail_parts) + "."
    else:
        sentence2 = ""

    return sentence1 + sentence2


def _supply_paragraph(report: MarketReport) -> str:
    s = report.supply

    total_pipeline = s.under_construction_sf + s.approved_sf
    if total_pipeline == 0 and s.delivered_sf == 0:
        return (
            "The development pipeline data is still being populated. "
            "Add projects via the Development Pipeline tracker."
        )

    parts = []
    if s.under_construction_sf > 0:
        parts.append(
            f"{s.under_construction_sf / 1_000_000:.1f}M SF across "
            f"{s.under_construction_count} project{'s' if s.under_construction_count != 1 else ''} "
            f"under construction"
        )
    if s.approved_sf > 0:
        parts.append(
            f"{s.approved_sf / 1_000_000:.1f}M SF approved"
        )

    sentence1 = "The supply pipeline includes " + " and ".join(parts) + "." if parts else ""

    # Spec vs BTS
    spec_note = ""
    total_active = s.spec_sf + s.bts_sf
    if total_active > 0:
        spec_pct = round(s.spec_sf / total_active * 100)
        spec_note = f" Speculative development accounts for {spec_pct}% of active construction."

    # Deliveries
    delivery_note = ""
    if s.delivered_sf > 0:
        delivery_note = (
            f" Recent deliveries added {s.delivered_sf / 1_000_000:.1f}M SF to the market."
        )

    return sentence1 + spec_note + delivery_note


def _outlook_paragraph(report: MarketReport) -> str:
    l = report.leases
    movers = report.top_movers

    parts = []

    # Lease expirations
    if l.expiring_6mo_count > 0:
        parts.append(
            f"{l.expiring_6mo_count} lease{'s' if l.expiring_6mo_count != 1 else ''} "
            f"({l.expiring_6mo_sf / 1000:,.0f}K SF) expiring within 6 months"
        )
    if l.expiring_12mo_count > 0:
        parts.append(
            f"{l.expiring_12mo_count} within 12 months ({l.expiring_12mo_sf / 1000:,.0f}K SF)"
        )

    lease_sentence = ""
    if parts:
        lease_sentence = "The Lease Radar shows " + " and ".join(parts) + ". "

    # Top movers mention
    movers_sentence = ""
    if movers:
        top_names = [m.company_name for m in movers[:3]]
        if len(top_names) == 1:
            movers_sentence = f"Top lead: {top_names[0]}."
        elif len(top_names) == 2:
            movers_sentence = f"Top leads to watch: {top_names[0]} and {top_names[1]}."
        else:
            movers_sentence = (
                f"Top leads to watch: {top_names[0]}, {top_names[1]}, "
                f"and {top_names[2]}."
            )

    # Active leads
    leads_sentence = ""
    if report.active_lead_count > 0:
        leads_sentence = (
            f" The radar is currently tracking {report.active_lead_count} "
            f"active lead{'s' if report.active_lead_count != 1 else ''} across the market."
        )

    return lease_sentence + movers_sentence + leads_sentence


def generate_executive_summary(report: MarketReport) -> str:
    """Generate a short 2-3 sentence executive summary for the report header."""
    snap = report.snapshot
    region = report.region

    parts = []

    if snap.vacancy_rate_pct is not None:
        direction = "tightening" if (snap.vacancy_delta or 0) < 0 else "softening"
        parts.append(f"{region} industrial: {snap.vacancy_rate_pct:.1f}% vacancy ({direction})")

    if report.active_lead_count > 0:
        parts.append(f"{report.active_lead_count} active leads tracked")

    d = report.demand
    signals = d.companies_with_hiring_spikes + d.expansion_announcements + d.new_market_entrants
    if signals > 0:
        parts.append(f"{signals} demand signals detected")

    if not parts:
        return f"Market update for {region}. Run the pipeline and upload market data to populate."

    return ". ".join(parts) + "."
