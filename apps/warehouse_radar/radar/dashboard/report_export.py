"""
radar/dashboard/report_export.py

PDF export for market reports using fpdf2.

Generates a clean, professional PDF market update report.
Falls back to text-only export if fpdf2 is not installed.
"""

import io
import logging
from datetime import datetime

logger = logging.getLogger(__name__)


def _safe_text(text: str) -> str:
    """Replace characters that fpdf can't handle."""
    replacements = {
        "\u2014": "--",   # em dash
        "\u2013": "-",    # en dash
        "\u2018": "'",    # left single quote
        "\u2019": "'",    # right single quote
        "\u201c": '"',    # left double quote
        "\u201d": '"',    # right double quote
        "\u2022": "*",    # bullet
        "\u2026": "...",  # ellipsis
        "\u25b2": "^",    # up arrow
        "\u25bc": "v",    # down arrow
        "\u2015": "--",   # horizontal bar
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def generate_pdf(
    report,
    narrative: str,
    executive_summary: str,
    rankings: list[dict],
) -> bytes | None:
    """Generate a PDF market report.

    Args:
        report: MarketReport dataclass instance
        narrative: Full market narrative text
        executive_summary: Short executive summary
        rankings: Submarket rankings from rank_submarkets()

    Returns:
        PDF bytes, or None if fpdf2 is not installed.
    """
    try:
        from fpdf import FPDF
    except ImportError:
        logger.warning("fpdf2 not installed. Install with: pip install fpdf2")
        return None

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()

    # Title
    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 12, _safe_text(f"Market Update & Analysis"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 11)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(0, 8, _safe_text(f"{report.region}  |  {report.quarter}  |  Generated {report.generated_at[:16]}"),
             new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(4)

    # Executive Summary
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Executive Summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 5, _safe_text(executive_summary))
    pdf.ln(4)

    # Market Snapshot
    snap = report.snapshot
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Market Snapshot", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)

    metrics = [
        ("Vacancy Rate", f"{snap.vacancy_rate_pct:.1f}%" if snap.vacancy_rate_pct is not None else "--"),
        ("Asking Rent", f"${snap.asking_rent_psf:.2f}/SF" if snap.asking_rent_psf is not None else "--"),
        ("Net Absorption", f"{snap.net_absorption_msf:.1f}M SF" if snap.net_absorption_msf is not None else "--"),
        ("Under Construction", f"{snap.under_construction_msf:.1f}M SF" if snap.under_construction_msf is not None else "--"),
        ("Active Leads", str(report.active_lead_count)),
    ]
    for label, value in metrics:
        pdf.cell(60, 6, f"  {label}:", new_x="RIGHT")
        pdf.cell(0, 6, value, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Demand Activity
    d = report.demand
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Demand Activity", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)

    demand_items = [
        ("Job Postings", str(d.total_job_postings)),
        ("Hiring Spikes", str(d.companies_with_hiring_spikes)),
        ("Expansion Announcements", str(d.expansion_announcements)),
        ("Funding Rounds", f"{d.funding_rounds} (${d.total_funding_amount_m:.0f}M)"),
        ("New Market Entrants", str(d.new_market_entrants)),
        ("PE-Backed Deals", str(d.pe_backed_deals)),
    ]
    for label, value in demand_items:
        pdf.cell(60, 6, f"  {label}:", new_x="RIGHT")
        pdf.cell(0, 6, value, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Supply Pipeline
    s = report.supply
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Supply Pipeline", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)

    supply_items = [
        ("Under Construction", f"{s.under_construction_sf / 1_000_000:.1f}M SF ({s.under_construction_count} projects)"),
        ("Approved", f"{s.approved_sf / 1_000_000:.1f}M SF ({s.approved_count} projects)"),
        ("Delivered (12mo)", f"{s.delivered_sf / 1_000_000:.1f}M SF ({s.delivered_count} projects)"),
    ]
    for label, value in supply_items:
        pdf.cell(60, 6, f"  {label}:", new_x="RIGHT")
        pdf.cell(0, 6, value, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Lease Activity
    l = report.leases
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Lease Activity", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(60, 6, "  Critical (< 6 mo):", new_x="RIGHT")
    pdf.cell(0, 6, f"{l.expiring_6mo_count} leases ({l.expiring_6mo_sf / 1000:,.0f}K SF)", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(60, 6, "  Active (< 12 mo):", new_x="RIGHT")
    pdf.cell(0, 6, f"{l.expiring_12mo_count} leases ({l.expiring_12mo_sf / 1000:,.0f}K SF)", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(60, 6, "  All (< 24 mo):", new_x="RIGHT")
    pdf.cell(0, 6, f"{l.expiring_24mo_count} leases ({l.expiring_24mo_sf / 1000:,.0f}K SF)", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Top Movers
    if report.top_movers:
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, "Top Movers", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        for i, m in enumerate(report.top_movers[:10], 1):
            pdf.multi_cell(0, 5, _safe_text(f"  {i}. {m.company_name} -- Score {m.score:.0f} -- {m.reason}"))
        pdf.ln(4)

    # Submarket Rankings
    if rankings:
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, "Submarket Rankings", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "B", 8)

        # Table header
        col_widths = [40, 30, 20, 20, 20, 18, 22, 18]
        headers = ["Submarket", "Region", "Activity", "Vacancy", "Rent", "Sigs", "Pipeline", "Leases"]
        for w, h in zip(col_widths, headers):
            pdf.cell(w, 6, h, border=1)
        pdf.ln()

        # Table rows
        pdf.set_font("Helvetica", "", 8)
        for r in rankings:
            vals = [
                r["submarket"][:18],
                r["region"][:14],
                str(r["activity_score"]),
                f'{r["vacancy_rate_pct"]:.1f}%' if r["vacancy_rate_pct"] is not None else "--",
                f'${r["asking_rent_psf"]:.2f}' if r["asking_rent_psf"] is not None else "--",
                str(r["signal_count"]),
                f'{r["pipeline_sf"] / 1000:.0f}K' if r["pipeline_sf"] > 0 else "--",
                str(r["lease_expiry_count"]),
            ]
            for w, v in zip(col_widths, vals):
                pdf.cell(w, 5, v, border=1)
            pdf.ln()
        pdf.ln(4)

    # Narrative
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Market Narrative", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 5, _safe_text(narrative))

    # Footer
    pdf.ln(10)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(150, 150, 150)
    pdf.cell(0, 5, f"Generated by Doug's Illinois Warehouse World | {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             new_x="LMARGIN", new_y="NEXT")

    return pdf.output()
