"""
7_Market_Update.py — Full Market Update & Analysis dashboard page.

Synthesizes all system data into a comprehensive, broker-ready market report:
  - Market conditions snapshot (vacancy, rent, absorption)
  - Demand signals (hiring, expansion, funding)
  - Supply pipeline (construction, deliveries)
  - Lease activity
  - Top movers
  - Submarket heat map
  - Auto-generated market narrative
  - PDF/CSV export
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import streamlit as st

from radar.config import MARKET_REGIONS, ILLINOIS_MARKETS, SUBMARKETS
from radar.db.database import init_db
from radar.analysis.market_analyzer import generate_market_report, MarketReport
from radar.analysis.market_narrative import generate_market_narrative, generate_executive_summary
from radar.analysis.submarket_scorer import rank_submarkets

st.set_page_config(
    page_title="Market Update & Analysis",
    page_icon="📊",
    layout="wide",
)

init_db()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _delta_arrow(value: float | None, fmt: str = "{:+.1f}", invert: bool = False) -> str:
    """Format a delta value with color-coded arrow. invert=True for vacancy (down=good)."""
    if value is None:
        return ""
    color = "#a6e3a1" if (value < 0 if invert else value > 0) else "#ff4b4b"
    arrow = "▲" if value > 0 else "▼" if value < 0 else "―"
    return f'<span style="color:{color};font-size:13px;">{arrow} {fmt.format(value)}</span>'


def _metric_card(label: str, value: str, delta_html: str = "", sublabel: str = "") -> str:
    return (
        f'<div style="background:#1a1a2e;border:1px solid #333;border-radius:8px;'
        f'padding:16px;text-align:center;">'
        f'  <div style="color:#cdd6f4;font-size:28px;font-weight:800;line-height:1;">{value}</div>'
        f'  <div style="margin-top:4px;">{delta_html}</div>'
        f'  <div style="color:#888;font-size:12px;font-weight:600;margin-top:6px;">{label}</div>'
        f'  <div style="color:#555;font-size:10px;margin-top:2px;">{sublabel}</div>'
        f'</div>'
    )


def _fmt_sf(sf: int) -> str:
    if sf >= 1_000_000:
        return f"{sf / 1_000_000:.1f}M SF"
    elif sf >= 1_000:
        return f"{sf / 1_000:,.0f}K SF"
    return f"{sf:,} SF"


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.markdown("## 📊 Market Update")
    st.caption("Full market analysis")

    st.divider()

    region_options = ["All Illinois"] + MARKET_REGIONS
    selected_region = st.selectbox("Market Region", region_options, index=0)

    lookback = st.select_slider(
        "Lookback Period",
        options=[30, 60, 90, 180],
        value=90,
        format_func=lambda d: f"{d} days",
    )

    st.divider()

    generate_btn = st.button(
        "Generate Report",
        type="primary",
        use_container_width=True,
    )

    st.caption("Generates a comprehensive market update from all system data.")


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300)
def _cached_report(region: str, lookback_days: int) -> dict:
    """Generate and cache the report (return as dict for Streamlit caching)."""
    import dataclasses
    report = generate_market_report(
        region=region if region != "All Illinois" else None,
        lookback_days=lookback_days,
    )
    # Convert dataclass to dict for caching
    return dataclasses.asdict(report)


if generate_btn:
    st.cache_data.clear()

report_dict = _cached_report(selected_region, lookback)

# Reconstruct the MarketReport from dict
from radar.analysis.market_analyzer import (
    MarketReport, MarketSnapshot, DemandSummary, SupplySummary,
    LeaseSummary, TopMover, SubmarketRanking,
)

report = MarketReport(
    region=report_dict["region"],
    quarter=report_dict["quarter"],
    generated_at=report_dict["generated_at"],
    snapshot=MarketSnapshot(**report_dict["snapshot"]),
    demand=DemandSummary(**report_dict["demand"]),
    supply=SupplySummary(**report_dict["supply"]),
    leases=LeaseSummary(**report_dict["leases"]),
    top_movers=[TopMover(**m) for m in report_dict["top_movers"]],
    submarket_rankings=[SubmarketRanking(**r) for r in report_dict["submarket_rankings"]],
    active_lead_count=report_dict["active_lead_count"],
)


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.markdown(f"# 📊 Market Update & Analysis")
exec_summary = generate_executive_summary(report)
st.caption(f"**{report.region}**  ·  {report.quarter}  ·  Generated {report.generated_at[:16]}")
st.info(exec_summary)
st.write("")


# ---------------------------------------------------------------------------
# Market Snapshot
# ---------------------------------------------------------------------------

st.markdown("### Market Snapshot")
snap = report.snapshot

cols = st.columns(5)
with cols[0]:
    val = f"{snap.vacancy_rate_pct:.1f}%" if snap.vacancy_rate_pct is not None else "—"
    delta = _delta_arrow(snap.vacancy_delta, "{:+.1f}%", invert=True)
    st.markdown(_metric_card("Vacancy Rate", val, delta, "QoQ change"), unsafe_allow_html=True)
with cols[1]:
    val = f"${snap.asking_rent_psf:.2f}" if snap.asking_rent_psf is not None else "—"
    delta = _delta_arrow(snap.rent_delta, "${:+.2f}")
    st.markdown(_metric_card("Asking Rent / SF", val, delta, "QoQ change"), unsafe_allow_html=True)
with cols[2]:
    val = f"{snap.net_absorption_msf:.1f}M" if snap.net_absorption_msf is not None else "—"
    delta = _delta_arrow(snap.absorption_delta, "{:+.1f}M")
    st.markdown(_metric_card("Net Absorption", val, delta, "SF this quarter"), unsafe_allow_html=True)
with cols[3]:
    val = f"{snap.under_construction_msf:.1f}M" if snap.under_construction_msf is not None else "—"
    st.markdown(_metric_card("Under Construction", val, sublabel="SF in pipeline"), unsafe_allow_html=True)
with cols[4]:
    val = str(report.active_lead_count)
    st.markdown(_metric_card("Active Leads", val, sublabel="Score 20+"), unsafe_allow_html=True)

st.write("")


# ---------------------------------------------------------------------------
# Demand Activity
# ---------------------------------------------------------------------------

st.markdown("### Demand Activity")

d = report.demand
dcols = st.columns(6)
demand_items = [
    ("Job Postings", str(d.total_job_postings), "This period"),
    ("Hiring Spikes", str(d.companies_with_hiring_spikes), "Companies"),
    ("Expansions", str(d.expansion_announcements), "Announced"),
    ("Funding Rounds", str(d.funding_rounds), f"${d.total_funding_amount_m:.0f}M total" if d.total_funding_amount_m else ""),
    ("New Entrants", str(d.new_market_entrants), "To IL market"),
    ("PE-Backed", str(d.pe_backed_deals), "Deals detected"),
]
for col, (label, val, sub) in zip(dcols, demand_items):
    with col:
        st.markdown(
            f'<div style="background:#1a1a2e;border:1px solid #333;border-radius:8px;'
            f'padding:12px;text-align:center;">'
            f'<div style="color:#89b4fa;font-size:24px;font-weight:800;">{val}</div>'
            f'<div style="color:#888;font-size:11px;margin-top:4px;">{label}</div>'
            f'<div style="color:#555;font-size:10px;">{sub}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

# Demand by submarket bar chart
if d.signals_by_submarket:
    st.write("")
    st.markdown("**Demand Signals by Submarket**")
    df_demand = pd.DataFrame([
        {"Submarket": k, "Leads": v}
        for k, v in sorted(d.signals_by_submarket.items(), key=lambda x: -x[1])
    ])
    st.bar_chart(df_demand.set_index("Submarket"), height=250)

st.write("")


# ---------------------------------------------------------------------------
# Supply Pipeline
# ---------------------------------------------------------------------------

st.markdown("### Supply Pipeline")

s = report.supply
scols = st.columns(4)
with scols[0]:
    st.markdown(
        _metric_card("Under Construction", _fmt_sf(s.under_construction_sf),
                     sublabel=f"{s.under_construction_count} projects"),
        unsafe_allow_html=True,
    )
with scols[1]:
    st.markdown(
        _metric_card("Approved", _fmt_sf(s.approved_sf),
                     sublabel=f"{s.approved_count} projects"),
        unsafe_allow_html=True,
    )
with scols[2]:
    st.markdown(
        _metric_card("Delivered (12mo)", _fmt_sf(s.delivered_sf),
                     sublabel=f"{s.delivered_count} projects"),
        unsafe_allow_html=True,
    )
with scols[3]:
    total_active = s.spec_sf + s.bts_sf
    spec_pct = round(s.spec_sf / total_active * 100) if total_active > 0 else 0
    st.markdown(
        _metric_card("Spec vs BTS", f"{spec_pct}% / {100 - spec_pct}%",
                     sublabel="Spec / Build-to-Suit"),
        unsafe_allow_html=True,
    )

# Pipeline by submarket
if s.pipeline_by_submarket:
    st.write("")
    st.markdown("**Pipeline by Submarket**")
    df_supply = pd.DataFrame([
        {"Submarket": k, "Pipeline SF": v}
        for k, v in sorted(s.pipeline_by_submarket.items(), key=lambda x: -x[1])
    ])
    st.bar_chart(df_supply.set_index("Submarket"), height=250)

st.write("")


# ---------------------------------------------------------------------------
# Lease Activity
# ---------------------------------------------------------------------------

st.markdown("### Lease Activity")

l = report.leases
lcols = st.columns(3)
with lcols[0]:
    st.markdown(
        _metric_card(
            "Critical (< 6 mo)",
            str(l.expiring_6mo_count),
            sublabel=_fmt_sf(l.expiring_6mo_sf),
        ),
        unsafe_allow_html=True,
    )
with lcols[1]:
    st.markdown(
        _metric_card(
            "Active (< 12 mo)",
            str(l.expiring_12mo_count),
            sublabel=_fmt_sf(l.expiring_12mo_sf),
        ),
        unsafe_allow_html=True,
    )
with lcols[2]:
    st.markdown(
        _metric_card(
            "All (< 24 mo)",
            str(l.expiring_24mo_count),
            sublabel=_fmt_sf(l.expiring_24mo_sf),
        ),
        unsafe_allow_html=True,
    )

st.write("")


# ---------------------------------------------------------------------------
# Top Movers
# ---------------------------------------------------------------------------

st.markdown("### Top Movers")

if report.top_movers:
    for i, mover in enumerate(report.top_movers[:10], 1):
        score_color = "#ff4b4b" if mover.score >= 80 else "#ff8c00" if mover.score >= 60 else "#1f77b4" if mover.score >= 40 else "#888"
        region_badge = f' <span style="color:#555;font-size:10px;">({mover.market_region})</span>' if mover.market_region else ""

        # Score delta badge
        delta_html = ""
        if mover.score_delta != 0:
            delta_color = "#a6e3a1" if mover.score_delta > 0 else "#ff4b4b"
            delta_arrow = "\u25b2" if mover.score_delta > 0 else "\u25bc"
            delta_html = (
                f' <span style="color:{delta_color};font-size:11px;font-weight:600;">'
                f'{delta_arrow}{abs(mover.score_delta):.0f}</span>'
            )

        st.markdown(
            f'<div style="display:flex;align-items:center;gap:12px;padding:8px 0;'
            f'border-bottom:1px solid #222;">'
            f'  <span style="color:#555;font-size:14px;width:24px;">{i}.</span>'
            f'  <span style="color:{score_color};font-weight:800;font-size:18px;'
            f'width:50px;text-align:right;">{mover.score:.0f}{delta_html}</span>'
            f'  <div>'
            f'    <span style="color:#cdd6f4;font-weight:600;">{mover.company_name}</span>'
            f'    {region_badge}'
            f'    <br><span style="color:#666;font-size:11px;">{mover.reason}</span>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
else:
    st.info("No leads scored yet. Run the pipeline to detect signals.")

st.write("")


# ---------------------------------------------------------------------------
# Submarket Heat Map
# ---------------------------------------------------------------------------

st.markdown("### Submarket Heat Map")

rankings = rank_submarkets(report.submarket_rankings)

if rankings:
    # Build HTML table
    header_cells = "".join(
        f'<th style="padding:8px 12px;text-align:left;background:#0e0e1a;'
        f'color:#888;font-size:11px;text-transform:uppercase;border-bottom:2px solid #333;">{h}</th>'
        for h in ["Submarket", "Region", "Activity", "Vacancy", "Rent", "Signals", "Pipeline", "Leases"]
    )

    rows_html = ""
    for i, r in enumerate(rankings):
        bg = "#1a1a2e" if i % 2 == 0 else "#13131f"
        activity_badge = (
            f'<span style="background:{r["heat_color"]}33;color:{r["heat_color"]};'
            f'padding:2px 10px;border-radius:10px;font-size:11px;font-weight:700;">'
            f'{r["heat_label"]} ({r["activity_score"]})</span>'
        )
        vacancy = f'{r["vacancy_rate_pct"]:.1f}%' if r["vacancy_rate_pct"] is not None else "—"
        rent = f'${r["asking_rent_psf"]:.2f}' if r["asking_rent_psf"] is not None else "—"
        pipeline = _fmt_sf(r["pipeline_sf"]) if r["pipeline_sf"] > 0 else "—"

        rows_html += (
            f'<tr style="background:{bg};border-bottom:1px solid #222;">'
            f'<td style="padding:8px 12px;color:#cdd6f4;font-weight:600;">{r["submarket"]}</td>'
            f'<td style="padding:8px 12px;color:#666;font-size:12px;">{r["region"]}</td>'
            f'<td style="padding:8px 12px;">{activity_badge}</td>'
            f'<td style="padding:8px 12px;color:#999;">{vacancy}</td>'
            f'<td style="padding:8px 12px;color:#999;">{rent}</td>'
            f'<td style="padding:8px 12px;color:#a6e3a1;text-align:center;">{r["signal_count"]}</td>'
            f'<td style="padding:8px 12px;color:#89b4fa;">{pipeline}</td>'
            f'<td style="padding:8px 12px;color:#f9e2af;text-align:center;">{r["lease_expiry_count"]}</td>'
            f'</tr>'
        )

    st.markdown(
        f'<div style="overflow-x:auto;border-radius:8px;border:1px solid #222;">'
        f'<table style="width:100%;border-collapse:collapse;">'
        f'<thead><tr>{header_cells}</tr></thead>'
        f'<tbody>{rows_html}</tbody></table></div>',
        unsafe_allow_html=True,
    )
else:
    st.info("No submarket data available. Upload market reports and run the pipeline.")

st.write("")


# ---------------------------------------------------------------------------
# Market Narrative
# ---------------------------------------------------------------------------

st.markdown("### Market Narrative")

narrative = generate_market_narrative(report)

st.markdown(
    f'<div style="background:#1a1a2e;border:1px solid #333;border-radius:8px;'
    f'padding:20px;line-height:1.7;color:#cdd6f4;font-size:14px;">'
    f'{narrative.replace(chr(10) + chr(10), "<br><br>")}'
    f'</div>',
    unsafe_allow_html=True,
)

st.write("")


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

st.markdown("### Export")
export_cols = st.columns(4)

with export_cols[0]:
    # Copy narrative
    st.download_button(
        "📋 Download Narrative (.txt)",
        data=narrative,
        file_name=f"market_update_{report.region.replace(' ', '_')}_{report.quarter}.txt",
        mime="text/plain",
        use_container_width=True,
    )

with export_cols[1]:
    # CSV of submarket rankings
    if rankings:
        df_export = pd.DataFrame(rankings)
        csv_data = df_export.to_csv(index=False)
        st.download_button(
            "📊 Download Submarkets (.csv)",
            data=csv_data,
            file_name=f"submarket_rankings_{report.region.replace(' ', '_')}_{report.quarter}.csv",
            mime="text/csv",
            use_container_width=True,
        )

with export_cols[2]:
    # PDF export
    from radar.dashboard.report_export import generate_pdf
    pdf_bytes = generate_pdf(report, narrative, exec_summary, rankings)
    if pdf_bytes:
        st.download_button(
            "📑 Download PDF Report",
            data=pdf_bytes,
            file_name=f"market_report_{report.region.replace(' ', '_')}_{report.quarter}.pdf",
            mime="application/pdf",
            use_container_width=True,
        )
    else:
        st.button("📑 PDF (install fpdf2)", disabled=True, use_container_width=True,
                  help="Run: pip install fpdf2")

with export_cols[3]:
    # Full report as text
    full_report_lines = [
        f"MARKET UPDATE — {report.region} — {report.quarter}",
        f"Generated: {report.generated_at}",
        "=" * 60,
        "",
        "EXECUTIVE SUMMARY",
        exec_summary,
        "",
        "MARKET CONDITIONS",
        f"  Vacancy Rate:      {snap.vacancy_rate_pct or '—'}%",
        f"  Asking Rent:       ${snap.asking_rent_psf or '—'}/SF",
        f"  Net Absorption:    {snap.net_absorption_msf or '—'}M SF",
        f"  Under Construction:{snap.under_construction_msf or '—'}M SF",
        "",
        "DEMAND SIGNALS",
        f"  Job Postings:      {d.total_job_postings}",
        f"  Hiring Spikes:     {d.companies_with_hiring_spikes}",
        f"  Expansions:        {d.expansion_announcements}",
        f"  Funding Rounds:    {d.funding_rounds} (${d.total_funding_amount_m:.0f}M)",
        f"  New Entrants:      {d.new_market_entrants}",
        f"  PE-Backed:         {d.pe_backed_deals}",
        "",
        "SUPPLY PIPELINE",
        f"  Under Construction:{_fmt_sf(s.under_construction_sf)} ({s.under_construction_count} projects)",
        f"  Approved:          {_fmt_sf(s.approved_sf)} ({s.approved_count} projects)",
        f"  Delivered (12mo):  {_fmt_sf(s.delivered_sf)} ({s.delivered_count} projects)",
        "",
        "LEASE ACTIVITY",
        f"  Expiring < 6mo:    {l.expiring_6mo_count} ({_fmt_sf(l.expiring_6mo_sf)})",
        f"  Expiring < 12mo:   {l.expiring_12mo_count} ({_fmt_sf(l.expiring_12mo_sf)})",
        f"  Expiring < 24mo:   {l.expiring_24mo_count} ({_fmt_sf(l.expiring_24mo_sf)})",
        "",
        "TOP MOVERS",
    ]
    for i, m in enumerate(report.top_movers[:10], 1):
        full_report_lines.append(f"  {i}. {m.company_name} — Score {m.score:.0f} — {m.reason}")

    full_report_lines += ["", "NARRATIVE", "", narrative]
    full_text = "\n".join(full_report_lines)

    st.download_button(
        "📄 Download Full Report (.txt)",
        data=full_text,
        file_name=f"full_market_report_{report.region.replace(' ', '_')}_{report.quarter}.txt",
        mime="text/plain",
        use_container_width=True,
    )
