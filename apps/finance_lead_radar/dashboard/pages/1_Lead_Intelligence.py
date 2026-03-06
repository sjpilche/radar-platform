"""
dashboard/pages/1_Lead_Intelligence.py

Deep-dive view for a single lead/account:
  - Score + tier header with stat cards
  - Signal cards with weights and sources
  - Contacts with confidence levels
  - Outreach status
  - Status management (CRM-lite)
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent.parent))

import streamlit as st
from config import DB_PATH, LEAD_TIERS, MIN_DISPLAY_SCORE
from radar_core.db.database import get_connection, init_db as core_init_db
from dashboard.app import (
    OPS_CENTER_CSS, TIER_CONFIG, SIGNAL_TAG_CLASS, SIG_DOT_COLORS,
    tier_label, tier_color, _days_ago, init_db,
)

st.set_page_config(
    page_title="Lead Intelligence | Finance Lead Radar",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.html(OPS_CENTER_CSS)

# ---------------------------------------------------------------------------
# Sidebar: company selector
# ---------------------------------------------------------------------------

def render_selector():
    with st.sidebar:
        st.markdown(
            '<div style="font-family:\'IBM Plex Mono\',monospace;font-size:12px;'
            'color:#f59e0b;letter-spacing:1.5px;text-transform:uppercase;">'
            'Lead Intelligence</div>',
            unsafe_allow_html=True,
        )
        st.divider()

        if not DB_PATH.exists():
            st.warning("No database. Run the pipeline first.")
            return None

        with get_connection(DB_PATH) as conn:
            companies = conn.execute("""
                SELECT a.id, a.name, l.score
                FROM accounts a
                JOIN leads l ON l.account_id = a.id
                WHERE l.score >= ?
                ORDER BY l.score DESC
            """, (MIN_DISPLAY_SCORE,)).fetchall()

        if not companies:
            st.warning("No scored leads yet.")
            return None

        names = [c["name"] for c in companies]
        default_name = st.session_state.get("selected_company", None)
        default_idx = names.index(default_name) if default_name in names else 0

        selected_name = st.selectbox("Select Company", names, index=default_idx)
        st.session_state["selected_company"] = selected_name

        # Quick score card
        selected = [c for c in companies if c["name"] == selected_name][0]
        score = float(selected["score"])
        color = tier_color(score)
        tier = tier_label(score)
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;border-left:3px solid {color};'
            f'padding:12px;border-radius:6px;margin-top:8px;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:24px;'
            f'font-weight:700;color:{color};">{score:.1f}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;text-transform:uppercase;margin-top:4px;">'
            f'{tier.upper()} LEAD</div></div>',
            unsafe_allow_html=True,
        )

        st.divider()
        st.caption("< Back to Lead Board")

        return int(selected["id"])

    return None


# ---------------------------------------------------------------------------
# Main content
# ---------------------------------------------------------------------------

def main():
    init_db()

    company_id = render_selector()
    if company_id is None:
        st.info("Select a company from the sidebar.")
        return

    with get_connection(DB_PATH) as conn:
        detail = conn.execute("""
            SELECT a.id, a.name, a.industry, a.size_band, a.domain, a.hq_city, a.hq_state,
                   l.score, l.signal_count, l.status, l.last_signal_date, l.icp_multiplier
            FROM accounts a
            JOIN leads l ON l.account_id = a.id
            WHERE a.id = ?
        """, (company_id,)).fetchone()

        if not detail:
            st.error("Company not found.")
            return

        signals = conn.execute("""
            SELECT signal_type, weight, source, created_at
            FROM signals WHERE account_id = ?
            ORDER BY created_at DESC
        """, (company_id,)).fetchall()

        contacts = conn.execute("""
            SELECT id, full_name, title, email, linkedin_url, source, confidence
            FROM contacts WHERE account_id = ?
        """, (company_id,)).fetchall()

        outreach = conn.execute("""
            SELECT o.status, o.channel, o.notes, o.created_at, c.full_name
            FROM outreach o
            JOIN contacts c ON c.id = o.contact_id
            WHERE c.account_id = ?
            ORDER BY o.created_at DESC
        """, (company_id,)).fetchall()

        triggers = conn.execute("""
            SELECT source, event_type, payload, created_at
            FROM triggers WHERE account_id = ?
            ORDER BY created_at DESC LIMIT 20
        """, (company_id,)).fetchall()

    score = float(detail["score"] or 0)
    color = tier_color(score)
    tier = tier_label(score)

    # --- Header ---
    col_name, col_score, col_sigs, col_status = st.columns([3, 1, 1, 1])

    with col_name:
        st.markdown(f"## {detail['name']}")
        meta = []
        if detail["industry"]:  meta.append(f"🏢 {detail['industry']}")
        if detail["hq_city"]:   meta.append(f"📍 {detail['hq_city']}, {detail['hq_state'] or ''}")
        if detail["domain"]:    meta.append(f"🌐 {detail['domain']}")
        if detail["size_band"]: meta.append(f"📊 {detail['size_band']}")
        if meta:
            st.caption("  ·  ".join(meta))

    with col_score:
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:{color};'
            f'font-size:32px;font-weight:700;line-height:1;">{score:.1f}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">LEAD SCORE</div></div>',
            unsafe_allow_html=True,
        )

    with col_sigs:
        sig_count = detail["signal_count"] or 0
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:#10b981;'
            f'font-size:32px;font-weight:700;line-height:1;">{sig_count}</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">SIGNALS</div></div>',
            unsafe_allow_html=True,
        )

    with col_status:
        icp = detail["icp_multiplier"] or 1.0
        icp_color = "#f59e0b" if icp > 1.0 else "#64748b"
        st.markdown(
            f'<div style="background:#181e27;border:1px solid #252d3a;'
            f'border-radius:8px;padding:12px;text-align:center;">'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;color:{icp_color};'
            f'font-size:28px;font-weight:700;line-height:1;">{icp:.1f}x</div>'
            f'<div style="font-family:\'IBM Plex Mono\',monospace;font-size:9px;'
            f'color:#64748b;letter-spacing:1px;margin-top:4px;">ICP MULT</div></div>',
            unsafe_allow_html=True,
        )

    # Gradient divider
    st.markdown(
        f'<div style="height:2px;background:linear-gradient(90deg,{color},{color}44,transparent);'
        f'border-radius:1px;margin:12px 0;"></div>',
        unsafe_allow_html=True,
    )

    # Score breakdown
    if signals:
        parts = []
        for sig in signals:
            sig_cls = SIGNAL_TAG_CLASS.get(sig["signal_type"], "news")
            sig_color = SIG_DOT_COLORS.get(sig_cls, "#34d399")
            name = sig["signal_type"].replace("_", " ").title()
            parts.append(
                f'<span style="color:{sig_color};font-weight:600;">{name} ({sig["weight"]})</span>'
            )
        parts_html = " &nbsp;+&nbsp; ".join(parts)
        st.markdown(
            f'<div style="background:#181e27;border-radius:6px;padding:10px 14px;'
            f'margin-bottom:12px;font-size:13px;">'
            f'<span style="color:#888;">Score breakdown:</span> &nbsp; {parts_html}'
            f' &nbsp;=&nbsp; <span style="color:#e2e8f0;font-weight:800;">{score:.1f}</span>'
            f'</div>',
            unsafe_allow_html=True,
        )

    # --- Main layout: signals left, CRM right ---
    col_intel, col_crm = st.columns([2, 1])

    with col_intel:
        # Signal cards
        st.markdown(
            '<div class="section-hdr">'
            '  <div class="section-hdr-title">Active Signals</div>'
            '  <div class="section-hdr-line"></div>'
            '</div>',
            unsafe_allow_html=True,
        )

        if signals:
            for sig in signals:
                sig_cls = SIGNAL_TAG_CLASS.get(sig["signal_type"], "news")
                sig_color = SIG_DOT_COLORS.get(sig_cls, "#34d399")
                age = _days_ago(sig["created_at"])
                bar_pct = min(100, round(sig["weight"] / 40 * 100))

                st.markdown(
                    f'<div style="background:#181e27;border-left:4px solid {sig_color};'
                    f'border-radius:6px;padding:14px 16px;margin-bottom:10px;">'
                    f'  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">'
                    f'    <span style="font-weight:700;color:#e2e8f0;font-size:15px;">'
                    f'      {sig["signal_type"].replace("_"," ").title()}</span>'
                    f'    <div style="text-align:right;">'
                    f'      <span style="color:{sig_color};font-size:18px;font-weight:800;">'
                    f'        {sig["weight"]}</span>'
                    f'      <span style="color:#555;font-size:12px;"> pts</span>'
                    f'    </div>'
                    f'  </div>'
                    f'  <div style="display:flex;justify-content:space-between;align-items:center;">'
                    f'    <div style="flex:1;background:#252d3a;border-radius:3px;height:4px;margin-right:12px;">'
                    f'      <div style="width:{bar_pct}%;background:{sig_color};height:4px;border-radius:3px;"></div>'
                    f'    </div>'
                    f'    <span style="font-size:11px;color:#555;">{age} &middot; {sig["source"]}</span>'
                    f'  </div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.info("No signals detected yet.")

        # Triggers log
        with st.expander(f"Raw Triggers ({len(triggers)} events)"):
            if triggers:
                for t in triggers:
                    age = _days_ago(t["created_at"])
                    st.markdown(
                        f'`{t["created_at"][:16] if t["created_at"] else "-"}` &nbsp; '
                        f'**{t["event_type"]}** &nbsp;·&nbsp; '
                        f'<span style="color:#666;font-size:12px;">{t["source"]} &middot; {age}</span>',
                        unsafe_allow_html=True,
                    )
            else:
                st.caption("No triggers yet.")

    with col_crm:
        # Contacts
        st.markdown(
            '<div class="section-hdr">'
            '  <div class="section-hdr-title">Contacts</div>'
            '  <div class="section-hdr-line"></div>'
            '</div>',
            unsafe_allow_html=True,
        )

        if contacts:
            for c in contacts:
                title_str = f' -- {c["title"]}' if c["title"] else ""
                email_html = f'<div style="color:#06b6d4;font-size:11px;">📧 {c["email"]}</div>' if c["email"] else ""
                li_html = ""
                if c["linkedin_url"]:
                    li_html = f'<div style="font-size:10px;color:#0a66c2;">💼 LinkedIn</div>'
                conf = c["confidence"] or "low"
                conf_color = {"high": "#10b981", "medium": "#f59e0b", "low": "#64748b"}.get(conf, "#64748b")

                st.markdown(
                    f'<div style="background:#181e27;border-radius:4px;'
                    f'padding:10px 12px;margin-bottom:6px;font-size:12px;">'
                    f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                    f'  <span style="color:#e2e8f0;font-weight:600;">{c["full_name"]}</span>'
                    f'  <span style="font-family:\'IBM Plex Mono\',monospace;font-size:8px;'
                    f'  color:{conf_color};letter-spacing:1px;border:1px solid {conf_color}44;'
                    f'  padding:2px 6px;border-radius:3px;">{conf.upper()}</span>'
                    f'</div>'
                    f'<div style="color:#888;font-size:11px;margin-top:2px;">{title_str.lstrip(" -")}</div>'
                    f'{email_html}{li_html}'
                    f'<div style="color:#555;font-size:10px;margin-top:4px;">Source: {c["source"]}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.caption("No contacts found. Run enrichment pipeline.")

        # Outreach
        if outreach:
            st.markdown(
                '<div class="section-hdr">'
                '  <div class="section-hdr-title">Outreach</div>'
                '  <div class="section-hdr-line"></div>'
                '</div>',
                unsafe_allow_html=True,
            )

            for o in outreach:
                ch_icon = {"email": "📧", "linkedin": "💼", "phone": "📞"}.get(o["channel"], "📧")
                age = _days_ago(o["created_at"])
                note_preview = (o["notes"] or "")[:80]
                if len(o["notes"] or "") > 80:
                    note_preview += "..."

                st.markdown(
                    f'<div style="background:#181e27;border-radius:4px;'
                    f'padding:8px 10px;margin-bottom:4px;font-size:12px;">'
                    f'{ch_icon} <span style="color:#e2e8f0;font-weight:600;">{o["channel"]}</span>'
                    f' &middot; <span style="color:#64748b;">{o["status"]}</span>'
                    f'<br><span style="color:#888;font-size:11px;">To: {o["full_name"]}</span>'
                    f'<br><span style="color:#555;font-size:10px;">{note_preview}</span>'
                    f'<br><span style="color:#555;font-size:10px;">{age}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

        # Lead status
        st.markdown(
            '<div class="section-hdr">'
            '  <div class="section-hdr-title">Status</div>'
            '  <div class="section-hdr-line"></div>'
            '</div>',
            unsafe_allow_html=True,
        )

        current_status = detail["status"] or "new"
        status_opts = ["new", "contacted", "qualified", "disqualified"]
        STATUS_LABELS = {
            "new": "🆕 New", "contacted": "📞 Contacted",
            "qualified": "✅ Qualified", "disqualified": "❌ Disqualified",
        }

        # Pipeline visual
        pipeline_html = '<div style="display:flex;gap:0;margin-bottom:12px;">'
        for i, s in enumerate(status_opts):
            is_current = (s == current_status)
            bg = "#ff8c00" if is_current else "#1e1e2e"
            clr = "#fff" if is_current else "#555"
            br_l = "8px 0 0 8px" if i == 0 else ("0 8px 8px 0" if i == len(status_opts) - 1 else "0")
            fw = "700" if is_current else "400"
            pipeline_html += (
                f'<div style="flex:1;padding:8px 0;text-align:center;background:{bg};'
                f'border-radius:{br_l};color:{clr};font-size:11px;font-weight:{fw};">'
                f'{STATUS_LABELS.get(s, s)}</div>'
            )
        pipeline_html += '</div>'
        st.markdown(pipeline_html, unsafe_allow_html=True)

        new_status = st.selectbox(
            "Update Status",
            status_opts,
            index=status_opts.index(current_status),
            format_func=lambda s: STATUS_LABELS.get(s, s),
            key=f"li_status_{company_id}",
        )

        if st.button("Save Status", type="primary", use_container_width=True, key=f"li_save_{company_id}"):
            with get_connection(DB_PATH) as conn:
                conn.execute(
                    "UPDATE leads SET status = ? WHERE account_id = ?",
                    (new_status, company_id),
                )
            st.success("Saved!")
            st.rerun()


main()
