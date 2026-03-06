"""
radar/dashboard/pages/6_Deal_Analyzer.py

Lease Deal Analyzer:
  - Effective rent calculator (gross rent with escalations - free rent - TI)
  - Year-by-year rent schedule with escalation
  - Market comparison (submarket asking rents from latest report)
  - Tenant savings / premium quantification
  - Deal summary card for broker pitch
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import pandas as pd
import altair as alt
import streamlit as st

from radar.config import SUBMARKETS, MARKET_REGIONS, ILLINOIS_MARKETS
from radar.dashboard.queries import (
    get_market_rents_by_submarket,
    get_overall_market_rent,
)

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(page_title="Deal Analyzer | Radar", page_icon="$", layout="wide")

CARD_CSS = """
<style>
    .deal-card {
        background: #1e1e2e;
        border-radius: 12px;
        padding: 1.2rem;
        margin-bottom: 0.8rem;
        border-left: 4px solid #6366f1;
    }
    .deal-card h3 { color: #e2e8f0; margin: 0 0 0.3rem 0; font-size: 0.85rem; }
    .deal-card .value { color: #f8fafc; font-size: 1.6rem; font-weight: 700; }
    .deal-card .sub { color: #94a3b8; font-size: 0.75rem; }
    .savings-card { border-left-color: #22c55e; }
    .premium-card { border-left-color: #ef4444; }
    .neutral-card { border-left-color: #6366f1; }
    .schedule-header {
        background: #1e1e2e;
        padding: 0.6rem 1rem;
        border-radius: 8px 8px 0 0;
        font-weight: 600;
        color: #e2e8f0;
        font-size: 0.85rem;
    }
</style>
"""
st.markdown(CARD_CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Calculation engine
# ---------------------------------------------------------------------------

def calculate_deal(
    square_feet: int,
    base_rent_psf: float,
    annual_escalation_pct: float,
    lease_term_years: int,
    free_rent_months: int,
    ti_allowance_psf: float,
) -> dict:
    """Calculate effective rent and full deal economics.

    Returns dict with:
        yearly_schedule: list of {year, rent_psf, annual_rent, cumulative}
        total_gross_rent: gross over full term
        total_free_rent_value: value of free rent months
        total_ti_value: TI allowance total
        total_net_cost: what tenant actually pays
        effective_rent_psf: net cost / SF / years
        effective_rent_monthly_psf: effective rent per month per SF
    """
    yearly_schedule = []
    total_gross = 0.0

    for year in range(1, lease_term_years + 1):
        if year == 1:
            rent_psf = base_rent_psf
        else:
            rent_psf = base_rent_psf * (1 + annual_escalation_pct / 100) ** (year - 1)

        annual_rent = rent_psf * square_feet
        total_gross += annual_rent

        yearly_schedule.append({
            "Year": year,
            "Rent ($/SF)": round(rent_psf, 2),
            "Annual Rent": round(annual_rent, 2),
            "Cumulative": round(total_gross, 2),
        })

    # Free rent: applied to Year 1 base rent rate
    monthly_rent = (base_rent_psf * square_feet) / 12
    total_free_rent_value = monthly_rent * free_rent_months

    # TI allowance
    total_ti_value = ti_allowance_psf * square_feet

    # Net cost to tenant
    total_net_cost = total_gross - total_free_rent_value - total_ti_value

    # Effective rent: spread net cost evenly
    total_months = lease_term_years * 12
    effective_rent_psf = total_net_cost / square_feet / lease_term_years if square_feet and lease_term_years else 0
    effective_rent_monthly_psf = total_net_cost / square_feet / total_months if square_feet and total_months else 0

    return {
        "yearly_schedule": yearly_schedule,
        "total_gross_rent": round(total_gross, 2),
        "total_free_rent_value": round(total_free_rent_value, 2),
        "total_ti_value": round(total_ti_value, 2),
        "total_net_cost": round(total_net_cost, 2),
        "effective_rent_psf": round(effective_rent_psf, 2),
        "effective_rent_monthly_psf": round(effective_rent_monthly_psf, 4),
    }


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

st.markdown("## $ Deal Analyzer")
st.caption("Calculate effective rent, compare to market, and quantify tenant savings.")

# -- Sidebar inputs --------------------------------------------------------

st.sidebar.markdown("### Deal Inputs")

square_feet = st.sidebar.number_input(
    "Square Feet", min_value=1_000, max_value=5_000_000,
    value=150_000, step=5_000, format="%d",
)
base_rent = st.sidebar.number_input(
    "Base Rent ($/SF/Year)", min_value=0.50, max_value=50.0,
    value=7.50, step=0.25, format="%.2f",
)
escalation = st.sidebar.number_input(
    "Annual Escalation (%)", min_value=0.0, max_value=10.0,
    value=3.0, step=0.25, format="%.2f",
)
term_years = st.sidebar.number_input(
    "Lease Term (Years)", min_value=1, max_value=20,
    value=7, step=1,
)
max_free = term_years * 12
free_months = st.sidebar.number_input(
    "Free Rent (Months)", min_value=0, max_value=max_free,
    value=min(4, max_free), step=1,
    help=f"Max {max_free} months (lease term)",
)
ti_psf = st.sidebar.number_input(
    "TI Allowance ($/SF)", min_value=0.0, max_value=100.0,
    value=5.00, step=0.50, format="%.2f",
)

st.sidebar.markdown("---")
deal_region = st.sidebar.selectbox(
    "Region",
    ["All Illinois"] + MARKET_REGIONS,
    index=0,
    key="deal_region",
)

# Filter submarket options by region
if deal_region != "All Illinois":
    deal_subs = ILLINOIS_MARKETS.get(deal_region, [])
else:
    deal_subs = SUBMARKETS

submarket_choice = st.sidebar.selectbox(
    "Compare to Submarket",
    ["Overall Market"] + deal_subs,
    index=0,
)

# -- Run calculation -------------------------------------------------------

# Clamp free months if term was reduced after free months was set
free_months = min(free_months, term_years * 12)

deal = calculate_deal(
    square_feet=square_feet,
    base_rent_psf=base_rent,
    annual_escalation_pct=escalation,
    lease_term_years=term_years,
    free_rent_months=free_months,
    ti_allowance_psf=ti_psf,
)

# Guard: if concessions exceed gross rent, warn
if deal["total_net_cost"] < 0:
    st.warning(
        f"Concessions (${deal['total_free_rent_value'] + deal['total_ti_value']:,.0f}) "
        f"exceed gross rent (${deal['total_gross_rent']:,.0f}). "
        f"Reduce free rent months or TI allowance."
    )

# -- Market comparison -----------------------------------------------------

market_rent = None
market_label = "N/A"

if submarket_choice == "Overall Market":
    mkt = get_overall_market_rent()
    if mkt:
        market_rent = mkt["asking_rent_psf"]
        market_label = f"Market avg ({mkt['quarter']})"
else:
    mkt_df = get_market_rents_by_submarket()
    if not mkt_df.empty:
        row = mkt_df[mkt_df["submarket"] == submarket_choice]
        if not row.empty:
            market_rent = row.iloc[0]["asking_rent_psf"]
            market_label = f"{submarket_choice} avg ({row.iloc[0]['quarter']})"

# Compute savings vs market (over full term, effective basis)
savings_total = None
savings_class = "neutral-card"
savings_label = ""
if market_rent and market_rent > 0:
    market_effective_annual = market_rent  # asking rent is annual PSF
    deal_effective_annual = deal["effective_rent_psf"]
    delta_psf = market_effective_annual - deal_effective_annual
    savings_total = delta_psf * square_feet * term_years
    if savings_total > 0:
        savings_class = "savings-card"
        savings_label = "Tenant Savings"
    elif savings_total < 0:
        savings_class = "premium-card"
        savings_label = "Tenant Premium"
    else:
        savings_class = "neutral-card"
        savings_label = "At Market"


# ---------------------------------------------------------------------------
# Hero cards
# ---------------------------------------------------------------------------

col1, col2, col3, col4 = st.columns(4)

with col1:
    st.markdown(f"""
    <div class="deal-card neutral-card">
        <h3>Effective Rent</h3>
        <div class="value">${deal['effective_rent_psf']:.2f}/SF</div>
        <div class="sub">Annual | ${deal['effective_rent_monthly_psf']:.4f}/SF/mo</div>
    </div>
    """, unsafe_allow_html=True)

with col2:
    mkt_display = f"${market_rent:.2f}/SF" if market_rent else "No data"
    st.markdown(f"""
    <div class="deal-card neutral-card">
        <h3>{market_label}</h3>
        <div class="value">{mkt_display}</div>
        <div class="sub">Asking rent (annual PSF)</div>
    </div>
    """, unsafe_allow_html=True)

with col3:
    concessions = deal["total_free_rent_value"] + deal["total_ti_value"]
    st.markdown(f"""
    <div class="deal-card neutral-card">
        <h3>Total Concessions</h3>
        <div class="value">${concessions:,.0f}</div>
        <div class="sub">{free_months}mo free rent + ${ti_psf:.2f}/SF TI</div>
    </div>
    """, unsafe_allow_html=True)

with col4:
    if savings_total is not None:
        abs_savings = abs(savings_total)
        sign = "+" if savings_total < 0 else ""
        display_val = f"${abs_savings:,.0f}"
        st.markdown(f"""
        <div class="deal-card {savings_class}">
            <h3>{savings_label}</h3>
            <div class="value">{display_val}</div>
            <div class="sub">Over {term_years}-year term vs {market_label}</div>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown(f"""
        <div class="deal-card neutral-card">
            <h3>Market Comparison</h3>
            <div class="value">--</div>
            <div class="sub">No market data available</div>
        </div>
        """, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Deal economics breakdown
# ---------------------------------------------------------------------------

st.markdown("---")

left, right = st.columns([3, 2])

with left:
    st.markdown("#### Rent Schedule")
    schedule_df = pd.DataFrame(deal["yearly_schedule"])
    schedule_df["Rent ($/SF)"] = schedule_df["Rent ($/SF)"].apply(lambda x: f"${x:.2f}")
    schedule_df["Annual Rent"] = schedule_df["Annual Rent"].apply(lambda x: f"${x:,.0f}")
    schedule_df["Cumulative"] = schedule_df["Cumulative"].apply(lambda x: f"${x:,.0f}")
    st.dataframe(schedule_df, use_container_width=True, hide_index=True)

with right:
    st.markdown("#### Deal Economics")

    econ_data = [
        ("Gross Rent (full term)", f"${deal['total_gross_rent']:,.0f}"),
        (f"Less: Free Rent ({free_months} months)", f"-${deal['total_free_rent_value']:,.0f}"),
        (f"Less: TI Allowance (${ti_psf:.2f}/SF)", f"-${deal['total_ti_value']:,.0f}"),
        ("", ""),
        ("Net Cost to Tenant", f"${deal['total_net_cost']:,.0f}"),
        ("Effective Rent ($/SF/Year)", f"${deal['effective_rent_psf']:.2f}"),
    ]

    if market_rent and market_rent > 0:
        discount_pct = ((market_rent - deal["effective_rent_psf"]) / market_rent) * 100
        if discount_pct > 0:
            econ_data.append(("Discount to Market", f"{discount_pct:.1f}%"))
        elif discount_pct < 0:
            econ_data.append(("Premium to Market", f"{abs(discount_pct):.1f}%"))
        else:
            econ_data.append(("vs Market", "At market"))

    for label, val in econ_data:
        if not label:
            st.markdown("<hr style='margin: 0.3rem 0; border-color: #334155;'>", unsafe_allow_html=True)
        elif label == "Net Cost to Tenant":
            st.markdown(
                f"<div style='display:flex; justify-content:space-between; "
                f"padding:0.3rem 0; font-weight:700; color:#f8fafc; font-size:1rem;'>"
                f"<span>{label}</span><span>{val}</span></div>",
                unsafe_allow_html=True,
            )
        elif label in ("Effective Rent ($/SF/Year)", "Discount to Market", "Premium to Market", "vs Market"):
            color = "#22c55e" if "Discount" in label else "#ef4444" if "Premium" in label else "#6366f1"
            st.markdown(
                f"<div style='display:flex; justify-content:space-between; "
                f"padding:0.3rem 0; color:{color}; font-weight:600;'>"
                f"<span>{label}</span><span>{val}</span></div>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f"<div style='display:flex; justify-content:space-between; "
                f"padding:0.2rem 0; color:#94a3b8; font-size:0.9rem;'>"
                f"<span>{label}</span><span>{val}</span></div>",
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# Rent escalation chart
# ---------------------------------------------------------------------------

st.markdown("---")
st.markdown("#### Rent Escalation Over Term")

raw_schedule = pd.DataFrame(deal["yearly_schedule"])
# Re-read raw numeric values for chart
chart_data = []
for year in range(1, term_years + 1):
    rent_psf = base_rent * (1 + escalation / 100) ** (year - 1)
    chart_data.append({"Year": year, "Rent ($/SF)": round(rent_psf, 2)})

chart_df = pd.DataFrame(chart_data)

base_chart = alt.Chart(chart_df).mark_bar(
    color="#6366f1",
    cornerRadiusTopLeft=4,
    cornerRadiusTopRight=4,
    opacity=0.8,
).encode(
    x=alt.X("Year:O", title="Year"),
    y=alt.Y("Rent ($/SF):Q", title="Rent ($/SF/Year)", scale=alt.Scale(zero=True)),
    tooltip=[
        alt.Tooltip("Year:O"),
        alt.Tooltip("Rent ($/SF):Q", format="$.2f"),
    ],
)

layers = [base_chart]

# Market rent line overlay
if market_rent and market_rent > 0:
    market_line_df = pd.DataFrame([
        {"Year": 1, "Market": market_rent},
        {"Year": term_years, "Market": market_rent},
    ])
    market_line = alt.Chart(market_line_df).mark_rule(
        color="#f97316", strokeDash=[6, 3], strokeWidth=2,
    ).encode(
        y="Market:Q",
    )

    market_label_pt = alt.Chart(market_line_df.tail(1)).mark_text(
        align="right", dx=-5, dy=-8, color="#f97316", fontSize=11,
    ).encode(
        x=alt.X("Year:O"),
        y=alt.Y("Market:Q"),
        text=alt.value(f"Market: ${market_rent:.2f}"),
    )

    layers += [market_line, market_label_pt]

# Effective rent line
eff_line_df = pd.DataFrame([
    {"Year": 1, "Effective": deal["effective_rent_psf"]},
    {"Year": term_years, "Effective": deal["effective_rent_psf"]},
])
eff_line = alt.Chart(eff_line_df).mark_rule(
    color="#22c55e", strokeDash=[4, 2], strokeWidth=2,
).encode(
    y="Effective:Q",
)
eff_label = alt.Chart(eff_line_df.head(1)).mark_text(
    align="left", dx=5, dy=-8, color="#22c55e", fontSize=11,
).encode(
    x=alt.X("Year:O"),
    y=alt.Y("Effective:Q"),
    text=alt.value(f"Effective: ${deal['effective_rent_psf']:.2f}"),
)
layers += [eff_line, eff_label]

combined = alt.layer(*layers).properties(
    height=320,
).configure_view(
    strokeWidth=0,
).configure_axis(
    labelColor="#94a3b8",
    titleColor="#94a3b8",
    gridColor="#1e293b",
)

st.altair_chart(combined, use_container_width=True)


# ---------------------------------------------------------------------------
# Submarket comparison table
# ---------------------------------------------------------------------------

st.markdown("---")
st.markdown("#### Submarket Rent Comparison")

mkt_df = get_market_rents_by_submarket()
if not mkt_df.empty:
    # Filter to selected region's submarkets
    if deal_region != "All Illinois":
        mkt_df = mkt_df[mkt_df["submarket"].isin(deal_subs)]
    comp_df = mkt_df.copy()
    comp_df["eff_vs_asking"] = deal["effective_rent_psf"] - comp_df["asking_rent_psf"]
    comp_df["savings_over_term"] = -comp_df["eff_vs_asking"] * square_feet * term_years

    display_df = pd.DataFrame({
        "Submarket": comp_df["submarket"],
        "Asking Rent": comp_df["asking_rent_psf"].apply(lambda x: f"${x:.2f}/SF"),
        "Vacancy": comp_df["vacancy_rate_pct"].apply(lambda x: f"{x:.1f}%"),
        "Your Effective": f"${deal['effective_rent_psf']:.2f}/SF",
        "Delta": comp_df["eff_vs_asking"].apply(
            lambda x: f"${x:+.2f}" if x != 0 else "At market"
        ),
        "Savings Over Term": comp_df["savings_over_term"].apply(
            lambda x: f"${x:,.0f}" if x > 0 else f"-${abs(x):,.0f}" if x < 0 else "--"
        ),
    })

    st.dataframe(display_df, use_container_width=True, hide_index=True)
else:
    st.info("No market report data available. Upload a market report on the Market Intelligence page.")


# ---------------------------------------------------------------------------
# Broker pitch card
# ---------------------------------------------------------------------------

st.markdown("---")
st.markdown("#### Broker Pitch Summary")

pitch_parts = [
    f"**{square_feet:,} SF** | **{term_years}-year term** | "
    f"Base rent **${base_rent:.2f}/SF** with **{escalation:.1f}%** annual escalation",
    "",
    f"Tenant concessions: **{free_months} months** free rent "
    f"(${deal['total_free_rent_value']:,.0f}) + **${ti_psf:.2f}/SF** TI "
    f"(${deal['total_ti_value']:,.0f}) = **${deal['total_free_rent_value'] + deal['total_ti_value']:,.0f}** total",
    "",
    f"Effective rent: **${deal['effective_rent_psf']:.2f}/SF/year** "
    f"(net cost ${deal['total_net_cost']:,.0f} over {term_years} years)",
]

if market_rent and market_rent > 0:
    discount_pct = ((market_rent - deal["effective_rent_psf"]) / market_rent) * 100
    if discount_pct > 0:
        pitch_parts.append("")
        pitch_parts.append(
            f"Deal is **{discount_pct:.1f}% below** {market_label} "
            f"(${market_rent:.2f}/SF), saving tenant **${abs(savings_total):,.0f}** over the term."
        )
    elif discount_pct < 0:
        pitch_parts.append("")
        pitch_parts.append(
            f"Deal is **{abs(discount_pct):.1f}% above** {market_label} "
            f"(${market_rent:.2f}/SF) -- premium of **${abs(savings_total):,.0f}** over the term."
        )

st.markdown("\n".join(pitch_parts))
