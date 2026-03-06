"""
digest/weekly_digest.py -- Weekly lead digest email generator.

Generates an HTML email summarizing the top leads from the past week,
including signal narratives for each lead.

Can be run standalone:
    python apps/finance_lead_radar/digest/weekly_digest.py

Or wired into the pipeline as a post-scoring stage.

Email sending uses SMTP (works with any provider) or Resend API if
RESEND_API_KEY is set. Falls back to writing the HTML to a local file
if no email config is present.
"""

import json
import logging
import os
import smtplib
from datetime import date, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.request import Request, urlopen

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, LEAD_TIERS, DATA_DIR
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)

TOP_LEADS_COUNT = 15
NEW_LEADS_DAYS = 7

# Signal type -> human-readable description for narratives
SIGNAL_NARRATIVES: dict[str, str] = {
    "CFO_HIRE":               "posted a CFO position",
    "CONTROLLER_HIRE":        "is hiring a controller",
    "FINANCE_EXEC_HIRE":      "is hiring a finance executive",
    "FUNDING_ROUND":          "raised a funding round",
    "GROWTH_FUNDING":         "closed a major growth round",
    "IPO_FILING":             "filed for IPO (S-1)",
    "AUDIT_CHANGE":           "changed auditors",
    "ERP_MIGRATION":          "is migrating ERP systems",
    "RESTATEMENT":            "filed a financial restatement",
    "HEADCOUNT_GROWTH":       "announced rapid headcount growth",
    "EXPANSION_ANNOUNCED":    "announced expansion plans",
    "PE_ACQUISITION":         "was acquired by private equity",
    "CONSTRUCTION_COMPANY":   "is in the construction industry (Jake CFO fit)",
    "DATA_QUALITY_PAIN":      "is hiring data quality/analytics roles",
    "COMPLIANCE_PRESSURE":    "is hiring compliance/audit roles",
    "M_AND_A_ACTIVITY":       "is involved in M&A activity",
    "CFO_DEPARTURE":          "lost their CFO (leadership void)",
    "ACCOUNTING_FIRM_CHANGE": "is changing accounting firms",
    "COMPETITOR_FRUSTRATION": "is frustrated with current finance tools",
    "WEBSITE_VISITOR":        "visited the Jake CFO website",
    "HIGH_INTENT_VISITOR":    "visited pricing/demo pages (high intent)",
    "LATE_FILING":            "filed a late SEC notification",
    "MATERIAL_WEAKNESS":      "disclosed a material weakness in controls",
    "COMPLIANCE_ISSUE":       "has compliance issues (tax liens, licenses)",
    "LEGACY_TECH":            "is running outdated finance tools",
    "TECH_TRANSITION":        "is actively switching finance technology",
    "FRAGMENTED_STACK":       "has a fragmented finance tech stack",
}


def _get_tier(score: float) -> str:
    """Determine lead tier from score."""
    for tier, threshold in sorted(LEAD_TIERS.items(), key=lambda x: -x[1]):
        if score >= threshold:
            return tier
    return "watchlist"


def _tier_color(tier: str) -> str:
    """Return a hex color for each tier."""
    return {
        "hot": "#ef4444",
        "strong": "#f97316",
        "medium": "#f59e0b",
        "watchlist": "#6b7280",
    }.get(tier, "#6b7280")


def _build_lead_narrative(account_id: int) -> str:
    """Build a one-line narrative from recent signals for an account."""
    with get_connection(DB_PATH) as conn:
        signals = conn.execute("""
            SELECT signal_type, detail, created_at
            FROM signals
            WHERE account_id = ? AND created_at >= date('now', '-30 days')
            ORDER BY created_at DESC
            LIMIT 5
        """, (account_id,)).fetchall()

    if not signals:
        return "No recent signals."

    parts = []
    for sig in signals:
        narrative = SIGNAL_NARRATIVES.get(sig["signal_type"], sig["signal_type"].lower().replace("_", " "))
        parts.append(narrative)

    # Deduplicate while preserving order
    seen = set()
    unique = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            unique.append(p)

    return "; ".join(unique[:3])


def generate_digest_data() -> dict:
    """Query the database and build the digest data structure."""
    week_ago = (date.today() - timedelta(days=NEW_LEADS_DAYS)).isoformat()

    with get_connection(DB_PATH) as conn:
        # Top leads overall
        top_leads = conn.execute("""
            SELECT l.id, l.account_id, a.name, l.score, l.signal_count,
                   l.last_signal_date, l.status, l.icp_multiplier, a.industry
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            ORDER BY l.score DESC
            LIMIT ?
        """, (TOP_LEADS_COUNT,)).fetchall()

        # New leads this week
        new_leads_count = conn.execute("""
            SELECT COUNT(*) FROM leads
            WHERE created_at >= ?
        """, (week_ago,)).fetchone()[0]

        # Total signals this week
        new_signals_count = conn.execute("""
            SELECT COUNT(*) FROM signals
            WHERE created_at >= ?
        """, (week_ago,)).fetchone()[0]

        # Total accounts
        total_accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]

        # Signal type distribution this week
        signal_dist = conn.execute("""
            SELECT signal_type, COUNT(*) as cnt
            FROM signals
            WHERE created_at >= ?
            GROUP BY signal_type
            ORDER BY cnt DESC
        """, (week_ago,)).fetchall()

    # Enrich leads with narratives
    enriched_leads = []
    for lead in top_leads:
        narrative = _build_lead_narrative(lead["account_id"])
        tier = _get_tier(lead["score"])
        enriched_leads.append({
            "name": lead["name"],
            "score": lead["score"],
            "signal_count": lead["signal_count"],
            "last_signal": lead["last_signal_date"] or "N/A",
            "status": lead["status"],
            "industry": lead["industry"] or "Unknown",
            "icp_mult": lead["icp_multiplier"] or 1.0,
            "tier": tier,
            "narrative": narrative,
        })

    return {
        "date": date.today().isoformat(),
        "week_start": week_ago,
        "top_leads": enriched_leads,
        "new_leads_count": new_leads_count,
        "new_signals_count": new_signals_count,
        "total_accounts": total_accounts,
        "signal_distribution": [{"type": r["signal_type"], "count": r["cnt"]} for r in signal_dist],
    }


def render_html(data: dict) -> str:
    """Render digest data into an HTML email."""
    leads_html = ""
    for i, lead in enumerate(data["top_leads"], 1):
        tier_col = _tier_color(lead["tier"])
        leads_html += f"""
        <tr style="border-bottom:1px solid #e2e8f0;">
            <td style="padding:12px 8px;color:#64748b;font-size:14px;text-align:center;">{i}</td>
            <td style="padding:12px 8px;">
                <div style="font-weight:700;color:#1e293b;font-size:15px;">{lead['name']}</div>
                <div style="color:#64748b;font-size:12px;margin-top:2px;">{lead['industry']}</div>
            </td>
            <td style="padding:12px 8px;text-align:center;">
                <span style="font-weight:800;font-size:18px;color:#1e293b;">{lead['score']:.0f}</span>
            </td>
            <td style="padding:12px 8px;text-align:center;">
                <span style="display:inline-block;padding:2px 10px;border-radius:20px;font-size:11px;font-weight:700;color:white;background:{tier_col};text-transform:uppercase;">{lead['tier']}</span>
            </td>
            <td style="padding:12px 8px;color:#475569;font-size:13px;">{lead['narrative']}</td>
            <td style="padding:12px 8px;text-align:center;color:#64748b;font-size:13px;">{lead['signal_count']}</td>
        </tr>"""

    signal_dist_html = ""
    for sig in data["signal_distribution"][:8]:
        signal_dist_html += f"""
            <div style="display:inline-block;margin:3px;padding:4px 12px;border-radius:16px;background:#f1f5f9;color:#475569;font-size:12px;font-weight:600;">
                {sig['type'].replace('_', ' ')} ({sig['count']})
            </div>"""

    html = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8"><meta name="viewport" content="width=device-width"></head>
    <body style="margin:0;padding:0;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
        <div style="max-width:700px;margin:0 auto;background:white;border-radius:12px;overflow:hidden;margin-top:20px;margin-bottom:20px;box-shadow:0 1px 3px rgba(0,0,0,0.1);">

            <!-- Header -->
            <div style="background:linear-gradient(135deg,#0f172a,#1e293b);padding:32px 28px;">
                <h1 style="margin:0;color:white;font-size:24px;font-weight:800;">Finance Lead Radar</h1>
                <p style="margin:4px 0 0;color:#94a3b8;font-size:14px;">Weekly Digest — {data['date']}</p>
            </div>

            <!-- Stats bar -->
            <div style="display:flex;border-bottom:1px solid #e2e8f0;">
                <div style="flex:1;padding:20px;text-align:center;border-right:1px solid #e2e8f0;">
                    <div style="font-size:28px;font-weight:800;color:#FF6200;">{data['new_leads_count']}</div>
                    <div style="font-size:12px;color:#64748b;margin-top:2px;">New Leads</div>
                </div>
                <div style="flex:1;padding:20px;text-align:center;border-right:1px solid #e2e8f0;">
                    <div style="font-size:28px;font-weight:800;color:#3b82f6;">{data['new_signals_count']}</div>
                    <div style="font-size:12px;color:#64748b;margin-top:2px;">Signals This Week</div>
                </div>
                <div style="flex:1;padding:20px;text-align:center;">
                    <div style="font-size:28px;font-weight:800;color:#10b981;">{data['total_accounts']}</div>
                    <div style="font-size:12px;color:#64748b;margin-top:2px;">Total Accounts</div>
                </div>
            </div>

            <!-- Top Leads -->
            <div style="padding:24px 20px 8px;">
                <h2 style="margin:0;font-size:18px;color:#0f172a;font-weight:700;">Top {TOP_LEADS_COUNT} Leads</h2>
                <p style="margin:4px 0 16px;color:#64748b;font-size:13px;">Ranked by signal score × ICP fit</p>
            </div>

            <table style="width:100%;border-collapse:collapse;padding:0 20px;">
                <thead>
                    <tr style="border-bottom:2px solid #e2e8f0;">
                        <th style="padding:8px;font-size:11px;color:#94a3b8;text-transform:uppercase;text-align:center;width:30px;">#</th>
                        <th style="padding:8px;font-size:11px;color:#94a3b8;text-transform:uppercase;text-align:left;">Company</th>
                        <th style="padding:8px;font-size:11px;color:#94a3b8;text-transform:uppercase;text-align:center;">Score</th>
                        <th style="padding:8px;font-size:11px;color:#94a3b8;text-transform:uppercase;text-align:center;">Tier</th>
                        <th style="padding:8px;font-size:11px;color:#94a3b8;text-transform:uppercase;text-align:left;">Why</th>
                        <th style="padding:8px;font-size:11px;color:#94a3b8;text-transform:uppercase;text-align:center;">Sigs</th>
                    </tr>
                </thead>
                <tbody>
                    {leads_html}
                </tbody>
            </table>

            <!-- Signal Distribution -->
            <div style="padding:20px 24px;border-top:1px solid #e2e8f0;margin-top:12px;">
                <h3 style="margin:0 0 8px;font-size:14px;color:#0f172a;">Signal Distribution (This Week)</h3>
                <div>{signal_dist_html}</div>
            </div>

            <!-- Footer -->
            <div style="padding:20px 24px;background:#f8fafc;border-top:1px solid #e2e8f0;">
                <p style="margin:0;color:#94a3b8;font-size:12px;">
                    Generated by Finance Lead Radar · {data['date']}
                    <br>Data range: {data['week_start']} to {data['date']}
                </p>
            </div>
        </div>
    </body>
    </html>
    """
    return html


def send_via_resend(html: str, to_emails: list[str], subject: str) -> bool:
    """Send email via Resend API."""
    api_key = os.environ.get("RESEND_API_KEY")
    if not api_key:
        return False

    payload = json.dumps({
        "from": "Finance Lead Radar <noreply@jakecfo.com>",
        "to": to_emails,
        "subject": subject,
        "html": html,
    }).encode("utf-8")

    req = Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urlopen(req, timeout=15) as resp:
            result = json.loads(resp.read())
            logger.info("Digest sent via Resend: %s", result.get("id", "ok"))
            return True
    except Exception as e:
        logger.error("Resend send failed: %s", e)
        return False


def send_via_smtp(html: str, to_emails: list[str], subject: str) -> bool:
    """Send email via SMTP."""
    host = os.environ.get("SMTP_HOST")
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    from_email = os.environ.get("SMTP_FROM", "radar@jakecfo.com")

    if not all([host, user, password]):
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = ", ".join(to_emails)
    msg.attach(MIMEText(html, "html"))

    try:
        with smtplib.SMTP(host, port) as server:
            server.starttls()
            server.login(user, password)
            server.send_message(msg)
        logger.info("Digest sent via SMTP to %s", to_emails)
        return True
    except Exception as e:
        logger.error("SMTP send failed: %s", e)
        return False


def run() -> int:
    """Generate and send the weekly digest. Returns 1 on success, 0 on failure."""
    if not DB_PATH.exists():
        logger.warning("No database found -- skipping digest.")
        return 0

    data = generate_digest_data()
    if not data["top_leads"]:
        logger.info("No leads to digest -- skipping.")
        return 0

    html = render_html(data)
    subject = f"Finance Lead Radar — Weekly Digest ({data['date']})"

    to_emails = os.environ.get("DIGEST_EMAILS", "steve.j.pilcher@gmail.com").split(",")
    to_emails = [e.strip() for e in to_emails if e.strip()]

    # Try Resend first, then SMTP, then write to file
    if send_via_resend(html, to_emails, subject):
        return 1

    if send_via_smtp(html, to_emails, subject):
        return 1

    # Fallback: write HTML to file
    output_path = DATA_DIR / f"digest_{data['date']}.html"
    output_path.write_text(html, encoding="utf-8")
    logger.info("No email config found -- digest saved to %s", output_path)
    return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(message)s")
    run()
