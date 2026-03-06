"""
pages/5_Pilot_Results.py -- Pilot results analysis dashboard.

Shows:
  - Funnel visualization (sent -> delivered -> replied -> positive -> meeting)
  - Signal conversion chart
  - Persona conversion chart
  - Template performance chart
  - Pain score vs conversion
  - Top converting leads
  - Recommended signal weight adjustments
  - Recommended threshold changes
  - Signal discovery findings
"""

import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import streamlit as st
from config import DB_PATH
from dashboard.app import OPS_CENTER_CSS, init_db
from analytics.pilot_analysis import (
    compute_funnel,
    conversion_by_signal,
    conversion_by_signal_combo,
    outreach_template_performance,
    persona_performance,
    conversion_by_industry,
    conversion_by_pain_bucket,
    classify_signals,
    top_converting_leads,
)
from scoring.signal_optimizer import generate_recommendations
from analytics.signal_discovery import generate_discovery_report


def _funnel_bar(label: str, count: int, max_count: int, color: str) -> str:
    pct = round(count / max_count * 100) if max_count > 0 else 0
    return (
        f'<div style="margin-bottom:8px;">'
        f'  <div style="display:flex;justify-content:space-between;margin-bottom:4px;">'
        f'    <span style="font-size:12px;color:#94a3b8;">{label}</span>'
        f'    <span style="font-family:\'IBM Plex Mono\',monospace;font-size:13px;font-weight:700;color:{color};">{count}</span>'
        f'  </div>'
        f'  <div style="height:24px;background:#1e293b;border-radius:4px;overflow:hidden;">'
        f'    <div style="width:{pct}%;height:100%;background:{color};border-radius:4px;'
        f'    transition:width 0.5s;"></div>'
        f'  </div>'
        f'</div>'
    )


def _rate_pill(rate: float, label: str = "") -> str:
    if rate >= 30:
        color = "#10b981"
    elif rate >= 15:
        color = "#f59e0b"
    elif rate > 0:
        color = "#06b6d4"
    else:
        color = "#475569"
    text = f"{rate:.0f}%" if not label else f"{label}: {rate:.0f}%"
    return (
        f'<span style="display:inline-block;padding:2px 8px;border-radius:10px;'
        f'font-size:10px;font-weight:600;font-family:\'IBM Plex Mono\',monospace;'
        f'color:{color};background:{color}18;border:1px solid {color}44;">{text}</span>'
    )


def _conversion_row(label: str, sent: int, replied: int, reply_rate: float,
                     meetings: int, meeting_rate: float, color: str = "#e2e8f0") -> str:
    return (
        f'<tr style="border-bottom:1px solid #252d3a;">'
        f'  <td style="padding:8px 12px;font-size:13px;color:{color};font-weight:600;">{label}</td>'
        f'  <td style="padding:8px 12px;font-size:12px;text-align:center;color:#94a3b8;">{sent}</td>'
        f'  <td style="padding:8px 12px;font-size:12px;text-align:center;color:#94a3b8;">{replied}</td>'
        f'  <td style="padding:8px 12px;text-align:center;">{_rate_pill(reply_rate)}</td>'
        f'  <td style="padding:8px 12px;font-size:12px;text-align:center;'
        f'    color:{"#10b981" if meetings > 0 else "#475569"};font-weight:700;">{meetings}</td>'
        f'  <td style="padding:8px 12px;text-align:center;">{_rate_pill(meeting_rate)}</td>'
        f'</tr>'
    )


def _table_header(*cols) -> str:
    ths = ""
    for col in cols:
        ths += (
            f'<th style="padding:8px 12px;font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'letter-spacing:1.5px;color:#64748b;text-align:center;text-transform:uppercase;">{col}</th>'
        )
    return f'<thead><tr style="background:#141920;">{ths}</tr></thead>'


def main():
    st.set_page_config(page_title="Pilot Results", page_icon="📊", layout="wide")
    st.markdown(OPS_CENTER_CSS, unsafe_allow_html=True)
    init_db()

    st.markdown(
        '<div style="padding:20px 0 10px 0;">'
        '<div style="font-family:\'DM Sans\',sans-serif;font-size:28px;font-weight:800;'
        'color:#f59e0b;letter-spacing:2px;">PILOT RESULTS</div>'
        '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;'
        'color:#64748b;letter-spacing:3px;text-transform:uppercase;">'
        'Learning & Signal Optimization</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    if not DB_PATH.exists():
        st.info("No database found. Run the pipeline first.")
        return

    # Load all analysis data
    funnel = compute_funnel()
    if funnel["sent"] == 0:
        st.info("No pilot log entries yet. Log outreach results on the Pilot Review page first.")
        return

    by_signal = conversion_by_signal()
    by_combo = conversion_by_signal_combo()
    by_template = outreach_template_performance()
    by_persona = persona_performance()
    by_industry = conversion_by_industry()
    by_pain = conversion_by_pain_bucket()
    signal_class = classify_signals()
    top_leads = top_converting_leads()
    recommendations = generate_recommendations()
    discovery = generate_discovery_report()

    # ── Funnel ───────────────────────────────────────────────────────────

    st.markdown(
        '<div class="section-hdr">'
        '<div class="section-hdr-title">Conversion Funnel</div>'
        '<div class="section-hdr-line"></div></div>',
        unsafe_allow_html=True,
    )

    # Stats strip
    cols = st.columns(5)
    funnel_stats = [
        ("Sent", funnel["sent"], "#3b82f6"),
        ("Delivered", funnel["delivered"], "#06b6d4"),
        ("Replied", funnel["replied"], "#f59e0b"),
        ("Positive", funnel["positive"], "#10b981"),
        ("Meetings", funnel["meetings"], "#ef4444"),
    ]
    for col, (label, val, color) in zip(cols, funnel_stats):
        col.markdown(
            f'<div class="stat-card">'
            f'<div class="stat-value" style="color:{color};">{val}</div>'
            f'<div class="stat-label">{label}</div></div>',
            unsafe_allow_html=True,
        )

    # Funnel bars
    max_count = max(funnel["sent"], 1)
    funnel_html = (
        _funnel_bar("Sent", funnel["sent"], max_count, "#3b82f6")
        + _funnel_bar(f"Delivered ({funnel['delivery_rate']}%)", funnel["delivered"], max_count, "#06b6d4")
        + _funnel_bar(f"Replied ({funnel['reply_rate']}%)", funnel["replied"], max_count, "#f59e0b")
        + _funnel_bar(f"Positive ({funnel['positive_rate']}%)", funnel["positive"], max_count, "#10b981")
        + _funnel_bar(f"Meetings ({funnel['meeting_rate']}%)", funnel["meetings"], max_count, "#ef4444")
    )
    st.markdown(
        f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;padding:16px;margin:8px 0 20px 0;">'
        f'{funnel_html}</div>',
        unsafe_allow_html=True,
    )

    # ── Signal Conversion ────────────────────────────────────────────────

    col_sig, col_persona = st.columns(2)

    with col_sig:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Signal Conversion</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        if by_signal:
            header = _table_header("Signal", "Sent", "Replied", "Reply Rate", "Meetings", "Meeting Rate")
            rows_html = ""
            for s in by_signal[:15]:
                label = s["signal_type"].replace("_", " ").title()
                rows_html += _conversion_row(
                    label, s["sent"], s["replied"], s["reply_rate"],
                    s["meetings"], s["meeting_rate"],
                )
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'{header}<tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No signal conversion data yet.")

    with col_persona:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Persona Conversion</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        if by_persona:
            header = _table_header("Persona", "Sent", "Replied", "Reply Rate", "Meetings", "Meeting Rate")
            rows_html = ""
            for p in by_persona[:10]:
                rows_html += _conversion_row(
                    p["persona"], p["sent"], p["replied"], p["reply_rate"],
                    p["meetings"], p["meeting_rate"],
                )
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'{header}<tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No persona data yet.")

    st.write("")

    # ── Template Performance ─────────────────────────────────────────────

    col_tmpl, col_pain = st.columns(2)

    with col_tmpl:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Template Performance</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        if by_template:
            header = _table_header("Template", "Sent", "Replied", "Reply Rate", "Meetings", "Meeting Rate")
            rows_html = ""
            for t in by_template:
                label = t["template"].replace("_", " ").title()
                rows_html += _conversion_row(
                    label, t["sent"], t["replied"], t["reply_rate"],
                    t["meetings"], t["meeting_rate"],
                )
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'{header}<tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No template data yet.")

    with col_pain:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Pain Score vs Conversion</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        if by_pain:
            header = _table_header("Pain Bucket", "Sent", "Replied", "Reply Rate", "Meetings", "Meeting Rate")
            rows_html = ""
            for b in by_pain:
                if b["sent"] == 0:
                    continue
                rows_html += _conversion_row(
                    b["pain_bucket"], b["sent"], b["replied"], b["reply_rate"],
                    b["meetings"], b["meeting_rate"],
                )
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'{header}<tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No pain score data yet.")

    st.write("")

    # ── Signal Combinations ──────────────────────────────────────────────

    col_combos, col_industry = st.columns(2)

    with col_combos:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Signal Combinations</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        if by_combo:
            header = _table_header("Combo", "Sent", "Replied", "Reply Rate", "Meetings", "Meeting Rate")
            rows_html = ""
            for c in by_combo[:10]:
                rows_html += _conversion_row(
                    c["combo"], c["sent"], c["replied"], c["reply_rate"],
                    c["meetings"], c["meeting_rate"],
                )
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'{header}<tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("Need leads with multiple signals to analyze combos.")

    with col_industry:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Industry Conversion</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        if by_industry:
            header = _table_header("Industry", "Sent", "Replied", "Reply Rate", "Meetings", "Meeting Rate")
            rows_html = ""
            for ind in by_industry[:10]:
                rows_html += _conversion_row(
                    ind["industry"], ind["sent"], ind["replied"], ind["reply_rate"],
                    ind["meetings"], ind["meeting_rate"],
                )
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;overflow:hidden;">'
                f'<table style="width:100%;border-collapse:collapse;">'
                f'{header}<tbody>{rows_html}</tbody></table></div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No industry data yet.")

    st.write("")

    # ── Signal Classification ────────────────────────────────────────────

    st.markdown(
        '<div class="section-hdr">'
        '<div class="section-hdr-title">Signal Performance Tiers</div>'
        '<div class="section-hdr-line"></div></div>',
        unsafe_allow_html=True,
    )

    tier_cols = st.columns(4)
    tier_data = [
        ("Top Performers", signal_class["top_performers"], "#10b981",
         lambda s: f'{s["signal_type"].replace("_"," ").title()} ({s["meetings"]} mtg)'),
        ("Reply Only", signal_class["reply_only"], "#f59e0b",
         lambda s: f'{s["signal_type"].replace("_"," ").title()} ({s["replied"]} replies)'),
        ("No Response", signal_class["non_converters"], "#ef4444",
         lambda s: f'{s["signal_type"].replace("_"," ").title()} ({s["sent"]} sent)'),
        ("Not Tested", signal_class["never_tested"], "#475569",
         lambda s: s.replace("_", " ").title()),
    ]

    for col, (title, items, color, fmt) in zip(tier_cols, tier_data):
        items_html = ""
        for item in (items[:8] if isinstance(items, list) else []):
            label = fmt(item) if callable(fmt) else str(item)
            items_html += (
                f'<div style="padding:4px 8px;margin:3px 0;font-size:12px;color:#e2e8f0;'
                f'background:#1e293b;border-radius:4px;border-left:3px solid {color};">'
                f'{label}</div>'
            )
        if not items_html:
            items_html = '<div style="font-size:11px;color:#475569;padding:4px;">None yet</div>'

        col.markdown(
            f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:8px;padding:12px;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            f'letter-spacing:1.5px;color:{color};text-transform:uppercase;margin-bottom:8px;">'
            f'{title} ({len(items) if isinstance(items, list) else 0})</div>'
            f'{items_html}</div>',
            unsafe_allow_html=True,
        )

    st.write("")

    # ── Top Converting Leads ─────────────────────────────────────────────

    if top_leads:
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Top Converting Leads</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        for lead in top_leads:
            meeting_icon = "✅" if lead["meeting_booked"] else ""
            reply_color = {"positive": "#10b981", "neutral": "#f59e0b"}.get(lead["reply_type"], "#64748b")
            st.markdown(
                f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:6px;'
                f'padding:10px 14px;margin-bottom:6px;display:flex;justify-content:space-between;'
                f'align-items:center;">'
                f'<div>'
                f'  <span style="font-weight:700;color:#e2e8f0;font-size:14px;">{lead["company"]}</span>'
                f'  <span style="color:#64748b;font-size:12px;margin-left:8px;">{lead["industry"]}</span>'
                f'  <span style="color:#94a3b8;font-size:11px;margin-left:8px;">via {lead["channel"]}</span>'
                f'  <span style="color:#64748b;font-size:11px;margin-left:8px;">{lead["persona"]}</span>'
                f'</div>'
                f'<div style="display:flex;gap:12px;align-items:center;">'
                f'  <span style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;color:#06b6d4;">'
                f'    Score: {lead["lead_score"]:.0f}</span>'
                f'  <span style="font-family:\'IBM Plex Mono\',monospace;font-size:11px;color:#ef4444;">'
                f'    Pain: {lead["pain_score"]:.0f}</span>'
                f'  <span style="color:{reply_color};font-size:12px;font-weight:600;">'
                f'    {lead["reply_type"]}</span>'
                f'  <span>{meeting_icon}</span>'
                f'</div></div>',
                unsafe_allow_html=True,
            )

    st.markdown("---")

    # ── Recommendations ──────────────────────────────────────────────────

    st.markdown(
        '<div class="section-hdr">'
        '<div class="section-hdr-title">Optimization Recommendations</div>'
        '<div class="section-hdr-line"></div></div>',
        unsafe_allow_html=True,
    )

    # Confidence badge
    conf_color = {"high": "#10b981", "medium": "#f59e0b", "low": "#ef4444"}.get(
        recommendations["confidence"], "#64748b"
    )
    st.markdown(
        f'<div style="margin-bottom:12px;">'
        f'<span style="padding:4px 12px;border-radius:12px;font-size:11px;font-weight:600;'
        f'font-family:\'IBM Plex Mono\',monospace;color:{conf_color};background:{conf_color}18;'
        f'border:1px solid {conf_color}44;">Confidence: {recommendations["confidence"].upper()}'
        f' ({recommendations["sample_size"]} samples)</span>'
        f'<span style="color:#94a3b8;font-size:12px;margin-left:12px;">'
        f'{recommendations["summary"]}</span></div>',
        unsafe_allow_html=True,
    )

    rec_col1, rec_col2 = st.columns(2)

    with rec_col1:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px;">'
            'Signal Weight Adjustments</div>',
            unsafe_allow_html=True,
        )

        if recommendations["weight_changes"]:
            for w in recommendations["weight_changes"]:
                change_color = "#10b981" if w["change"] > 0 else "#ef4444"
                arrow = "+" if w["change"] > 0 else ""
                st.markdown(
                    f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:6px;'
                    f'padding:10px 14px;margin-bottom:6px;">'
                    f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                    f'  <span style="font-weight:600;color:#e2e8f0;font-size:13px;">'
                    f'    {w["signal"].replace("_"," ").title()}</span>'
                    f'  <span style="font-family:\'IBM Plex Mono\',monospace;font-size:13px;">'
                    f'    <span style="color:#64748b;">{w["current"]}</span>'
                    f'    <span style="color:#475569;margin:0 4px;">→</span>'
                    f'    <span style="color:{change_color};font-weight:700;">{w["recommended"]}</span>'
                    f'    <span style="color:{change_color};font-size:11px;margin-left:4px;">'
                    f'      ({arrow}{w["change"]})</span>'
                    f'  </span></div>'
                    f'<div style="color:#64748b;font-size:11px;margin-top:4px;">{w["reason"]}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.caption("No weight changes recommended yet. Need more pilot data.")

    with rec_col2:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
            'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px;">'
            'Threshold Adjustments</div>',
            unsafe_allow_html=True,
        )

        if recommendations["threshold_changes"]:
            for t in recommendations["threshold_changes"]:
                st.markdown(
                    f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:6px;'
                    f'padding:10px 14px;margin-bottom:6px;">'
                    f'<div style="font-weight:600;color:#e2e8f0;font-size:13px;">{t["parameter"]}</div>'
                    f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:12px;margin-top:4px;">'
                    f'  <span style="color:#64748b;">{t["current"]}</span>'
                    f'  <span style="color:#475569;margin:0 4px;">→</span>'
                    f'  <span style="color:#f59e0b;font-weight:700;">{t["recommended"]}</span>'
                    f'</div>'
                    f'<div style="color:#64748b;font-size:11px;margin-top:4px;">{t["reason"]}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.caption("No threshold changes recommended yet.")

        # Industry insights
        if recommendations["industry_insights"]:
            st.markdown(
                '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;'
                'margin:16px 0 8px 0;">Industry Insights</div>',
                unsafe_allow_html=True,
            )
            for ins in recommendations["industry_insights"]:
                rec_color = "#10b981" if ins["recommendation"] == "increase_icp" else "#ef4444"
                st.markdown(
                    f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:6px;'
                    f'padding:8px 12px;margin-bottom:4px;font-size:12px;">'
                    f'<span style="color:#e2e8f0;font-weight:600;">{ins["industry"]}</span>'
                    f'<span style="color:{rec_color};margin-left:8px;font-size:11px;">'
                    f'{ins["recommendation"].replace("_"," ")}</span>'
                    f'<span style="color:#64748b;margin-left:8px;font-size:11px;">'
                    f'{ins["reason"]}</span></div>',
                    unsafe_allow_html=True,
                )

    st.write("")

    # ── Signal Discovery ─────────────────────────────────────────────────

    if discovery.get("status") == "ready":
        st.markdown(
            '<div class="section-hdr">'
            '<div class="section-hdr-title">Signal Discovery</div>'
            '<div class="section-hdr-line"></div></div>',
            unsafe_allow_html=True,
        )

        disc_col1, disc_col2 = st.columns(2)

        with disc_col1:
            if discovery["trigger_patterns"]:
                st.markdown(
                    '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                    'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px;">'
                    'High-Lift Trigger Patterns</div>',
                    unsafe_allow_html=True,
                )
                for tp in discovery["trigger_patterns"][:8]:
                    badge = "NEW" if not tp["already_a_signal"] else "BOOST"
                    badge_color = "#10b981" if not tp["already_a_signal"] else "#f59e0b"
                    st.markdown(
                        f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:4px;'
                        f'padding:6px 10px;margin-bottom:4px;font-size:12px;">'
                        f'<span style="color:#e2e8f0;font-weight:600;">'
                        f'{tp["trigger_type"].replace("_"," ").title()}</span>'
                        f'<span style="margin-left:8px;padding:1px 6px;border-radius:8px;'
                        f'font-size:9px;font-weight:600;color:{badge_color};background:{badge_color}18;'
                        f'border:1px solid {badge_color}44;">{badge}</span>'
                        f'<span style="color:#64748b;font-size:11px;margin-left:8px;">'
                        f'Lift: {tp["lift"]}x | Conv: {tp["converting_count"]}</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

            if discovery["signal_cooccurrence"]:
                st.markdown(
                    '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                    'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin:16px 0 8px 0;">'
                    'Winning Signal Combos</div>',
                    unsafe_allow_html=True,
                )
                for sc in discovery["signal_cooccurrence"][:5]:
                    st.markdown(
                        f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:4px;'
                        f'padding:6px 10px;margin-bottom:4px;font-size:12px;">'
                        f'<span style="color:#e2e8f0;">{sc["signal_combo"]}</span>'
                        f'<span style="color:#10b981;font-size:11px;margin-left:8px;">'
                        f'Lift: {sc["lift"]}x</span></div>',
                        unsafe_allow_html=True,
                    )

        with disc_col2:
            if discovery["title_patterns"]:
                st.markdown(
                    '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                    'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px;">'
                    'Title Keywords on Converters</div>',
                    unsafe_allow_html=True,
                )
                for tp in discovery["title_patterns"][:10]:
                    st.markdown(
                        f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:4px;'
                        f'padding:4px 10px;margin-bottom:3px;font-size:12px;">'
                        f'<span style="color:#e2e8f0;font-weight:600;">{tp["title_keyword"]}</span>'
                        f'<span style="color:#64748b;font-size:11px;margin-left:8px;">'
                        f'Lift: {tp["lift"]}x | Conv: {tp["converting_count"]}</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

            if discovery["industry_concentration"]:
                st.markdown(
                    '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;'
                    'color:#94a3b8;letter-spacing:1.5px;text-transform:uppercase;margin:16px 0 8px 0;">'
                    'Industry Concentration</div>',
                    unsafe_allow_html=True,
                )
                for ic in discovery["industry_concentration"][:5]:
                    st.markdown(
                        f'<div style="background:#0d1117;border:1px solid #1e293b;border-radius:4px;'
                        f'padding:4px 10px;margin-bottom:3px;font-size:12px;">'
                        f'<span style="color:#e2e8f0;font-weight:600;">{ic["industry"]}</span>'
                        f'<span style="color:#10b981;font-size:11px;margin-left:8px;">'
                        f'Lift: {ic["lift"]}x | Conv: {ic["converting_count"]}</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
    else:
        st.caption("Signal discovery needs converting leads (positive replies or meetings) to find patterns.")


main()
