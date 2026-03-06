"""
scripts/weekly_digest.py

Sends a weekly HTML email digest of top warehouse tenant leads.

Sections:
  1. Hot & Strong leads (score >= 60)
  2. New to Radar this week (first seen <= 7 days ago)
  3. Score movers (biggest score gains since last week)

Configuration via environment variables (or .env file):
  DIGEST_SMTP_HOST      SMTP server hostname       (default: smtp.gmail.com)
  DIGEST_SMTP_PORT      SMTP port                  (default: 587)
  DIGEST_SMTP_USER      Login username / email
  DIGEST_SMTP_PASSWORD  App password or SMTP password
  DIGEST_FROM           From address               (default: DIGEST_SMTP_USER)
  DIGEST_TO             Comma-separated recipients (required)
  DIGEST_SUBJECT        Email subject line         (optional override)

Gmail quick-start:
  1. Enable 2FA on your Google account
  2. Go to myaccount.google.com/apppasswords -> create an app password
  3. Set DIGEST_SMTP_USER=you@gmail.com, DIGEST_SMTP_PASSWORD=<app-password>
  4. Set DIGEST_TO=recipient@example.com

Run manually:
  python scripts/weekly_digest.py

Run with a custom .env file:
  set DIGEST_SMTP_USER=... && python scripts/weekly_digest.py
"""

import os
import smtplib
import sqlite3
import sys
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from radar.config import DB_PATH, LEAD_TIERS, MIN_DISPLAY_SCORE


# ── Config from env ───────────────────────────────────────────────────────────

SMTP_HOST     = os.environ.get("DIGEST_SMTP_HOST", "smtp.gmail.com")
SMTP_PORT     = int(os.environ.get("DIGEST_SMTP_PORT", "587"))
SMTP_USER     = os.environ.get("DIGEST_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("DIGEST_SMTP_PASSWORD", "")
FROM_ADDR     = os.environ.get("DIGEST_FROM", SMTP_USER)
TO_ADDRS_RAW  = os.environ.get("DIGEST_TO", "")
SUBJECT       = os.environ.get(
    "DIGEST_SUBJECT",
    f"Doug's Illinois Warehouse World — Weekly Digest {date.today().strftime('%b %d, %Y')}",
)


# ── Data queries ──────────────────────────────────────────────────────────────

def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _get_top_leads(min_score: float = 40.0, limit: int = 25) -> list[dict]:
    sql = """
        SELECT
            c.name           AS company,
            c.hq_city,
            l.score,
            l.signal_count   AS signals,
            l.timeline,
            l.estimated_sf,
            l.target_submarket AS submarket,
            l.confidence_tier,
            l.intelligence_summary,
            l.last_signal_date,
            l.first_seen_date,
            CAST(julianday('now') - julianday(l.first_seen_date) AS INTEGER) AS days_new,
            lf.status        AS feedback_status
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        LEFT JOIN lead_feedback lf ON lf.company_name = c.name
        WHERE l.score >= ?
        ORDER BY l.score DESC
        LIMIT ?
    """
    with _conn() as conn:
        return [dict(r) for r in conn.execute(sql, (min_score, limit)).fetchall()]


def _get_new_leads(days: int = 7) -> list[dict]:
    sql = """
        SELECT
            c.name AS company,
            l.score,
            l.signal_count AS signals,
            l.target_submarket AS submarket,
            l.first_seen_date
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        WHERE l.first_seen_date >= date('now', ?)
          AND l.score >= ?
        ORDER BY l.score DESC
        LIMIT 15
    """
    with _conn() as conn:
        return [dict(r) for r in conn.execute(sql, (f"-{days} days", MIN_DISPLAY_SCORE)).fetchall()]


def _get_score_movers(days: int = 7, limit: int = 10) -> list[dict]:
    """Companies whose score increased most in the last N days (via new signals)."""
    sql = """
        SELECT
            c.name AS company,
            l.score,
            l.signal_count AS signals,
            l.last_signal_date,
            l.target_submarket AS submarket
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        WHERE l.last_signal_date >= date('now', ?)
          AND l.score >= ?
        ORDER BY l.score DESC
        LIMIT ?
    """
    with _conn() as conn:
        return [dict(r) for r in conn.execute(
            sql, (f"-{days} days", MIN_DISPLAY_SCORE, limit)
        ).fetchall()]


def _get_submarket_summary() -> list[dict]:
    """Count of leads by submarket (for submarkets with hot/strong leads)."""
    sql = """
        SELECT
            COALESCE(l.target_submarket, 'Unknown') AS submarket,
            COUNT(*) AS total,
            SUM(CASE WHEN l.score >= ? THEN 1 ELSE 0 END) AS hot,
            SUM(CASE WHEN l.score >= ? AND l.score < ? THEN 1 ELSE 0 END) AS strong,
            ROUND(AVG(l.score), 0) AS avg_score
        FROM leads l
        WHERE l.score >= ?
        GROUP BY COALESCE(l.target_submarket, 'Unknown')
        HAVING hot + strong > 0
        ORDER BY hot DESC, strong DESC, avg_score DESC
    """
    with _conn() as conn:
        return [dict(r) for r in conn.execute(
            sql, (LEAD_TIERS["hot"], LEAD_TIERS["strong"], LEAD_TIERS["hot"], MIN_DISPLAY_SCORE)
        ).fetchall()]


def _get_going_cold(days: int = 30, limit: int = 10) -> list[dict]:
    """Leads that haven't had a signal in 30+ days and are losing score."""
    sql = """
        SELECT
            c.name AS company,
            l.score,
            l.signal_count AS signals,
            l.last_signal_date,
            l.target_submarket AS submarket,
            CAST(julianday('now') - julianday(l.last_signal_date) AS INTEGER) AS days_stale
        FROM leads l
        JOIN companies c ON c.id = l.company_id
        WHERE l.last_signal_date < date('now', ?)
          AND l.score >= ?
        ORDER BY days_stale DESC
        LIMIT ?
    """
    with _conn() as conn:
        return [dict(r) for r in conn.execute(
            sql, (f"-{days} days", MIN_DISPLAY_SCORE, limit)
        ).fetchall()]


# ── HTML generation ───────────────────────────────────────────────────────────

def _tier_color(score: float) -> str:
    if score >= LEAD_TIERS["hot"]:     return "#d32f2f"
    if score >= LEAD_TIERS["strong"]:  return "#e65100"
    if score >= LEAD_TIERS["medium"]:  return "#1565c0"
    return "#555555"


def _tier_label(score: float) -> str:
    if score >= LEAD_TIERS["hot"]:     return "HOT"
    if score >= LEAD_TIERS["strong"]:  return "STRONG"
    if score >= LEAD_TIERS["medium"]:  return "MEDIUM"
    return "WATCHLIST"


def _sf_display(sf: int | None) -> str:
    if not sf:
        return "Unknown"
    if sf < 50_000:    return "<50,000 SF"
    if sf < 100_000:   return "50-100k SF"
    if sf < 250_000:   return "100-250k SF"
    if sf < 500_000:   return "250-500k SF"
    return "500k+ SF"


def _lead_row(r: dict) -> str:
    score      = r["score"] or 0
    color      = _tier_color(score)
    tier       = _tier_label(score)
    company    = r["company"] or "Unknown"
    signals    = r.get("signals", 0)
    submarket  = r.get("submarket") or "—"
    sf         = _sf_display(r.get("estimated_sf"))
    timeline   = r.get("timeline") or "—"
    summary    = (r.get("intelligence_summary") or "")[:200]
    days_new   = r.get("days_new")
    new_badge  = " <span style='background:#2e7d32;color:white;padding:1px 5px;border-radius:3px;font-size:10px;'>NEW</span>" if days_new is not None and days_new <= 7 else ""
    fb         = r.get("feedback_status") or ""
    fb_badge   = f" <span style='color:#888;font-size:11px;'>({fb})</span>" if fb else ""

    return f"""
    <tr>
      <td style="padding:10px 8px;border-bottom:1px solid #eee;vertical-align:top;">
        <div style="font-weight:600;font-size:14px;">
          {company}{new_badge}{fb_badge}
        </div>
        <div style="color:#666;font-size:12px;margin-top:3px;">{submarket}</div>
        {f'<div style="color:#555;font-size:12px;margin-top:4px;font-style:italic;">{summary}</div>' if summary else ''}
      </td>
      <td style="padding:10px 8px;border-bottom:1px solid #eee;text-align:center;white-space:nowrap;">
        <span style="background:{color};color:white;padding:3px 8px;border-radius:4px;font-size:12px;font-weight:600;">{tier}</span>
        <div style="font-size:16px;font-weight:700;color:{color};margin-top:4px;">{score:.0f}</div>
      </td>
      <td style="padding:10px 8px;border-bottom:1px solid #eee;text-align:center;color:#444;font-size:12px;">
        {signals}
      </td>
      <td style="padding:10px 8px;border-bottom:1px solid #eee;text-align:center;color:#444;font-size:12px;">
        {sf}
      </td>
      <td style="padding:10px 8px;border-bottom:1px solid #eee;text-align:center;color:#444;font-size:12px;">
        {timeline}
      </td>
    </tr>"""


def _simple_row(r: dict) -> str:
    score     = r["score"] or 0
    color     = _tier_color(score)
    company   = r["company"] or "Unknown"
    submarket = r.get("submarket") or "—"
    signals   = r.get("signals", 0)
    since     = r.get("first_seen_date") or r.get("last_signal_date") or "—"

    return f"""
    <tr>
      <td style="padding:8px;border-bottom:1px solid #eee;font-weight:600;">{company}</td>
      <td style="padding:8px;border-bottom:1px solid #eee;color:#666;">{submarket}</td>
      <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;">
        <span style="color:{color};font-weight:700;">{score:.0f}</span>
      </td>
      <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;">{signals}</td>
      <td style="padding:8px;border-bottom:1px solid #eee;color:#888;font-size:12px;">{since}</td>
    </tr>"""


def _build_submarket_section(submarket_summary: list[dict] | None) -> str:
    if not submarket_summary:
        return ""
    rows = ""
    for s in submarket_summary:
        rows += f"""
        <tr>
          <td style="padding:8px;border-bottom:1px solid #eee;font-weight:600;">{s['submarket']}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;color:#d32f2f;font-weight:700;">{s['hot']}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;color:#e65100;font-weight:700;">{s['strong']}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;">{s['total']}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;">{int(s['avg_score'])}</td>
        </tr>"""
    return f"""
  <div style="padding:20px 0;">
    <h2 style="margin:0 0 12px 4px;font-size:16px;color:#1a237e;">Submarket Snapshot</h2>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <thead>
        <tr style="background:#f8f8f8;color:#555;font-size:11px;text-transform:uppercase;letter-spacing:.5px;">
          <th style="padding:8px;text-align:left;border-bottom:2px solid #ddd;">Submarket</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Hot</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Strong</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Total</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Avg Score</th>
        </tr>
      </thead>
      <tbody>{rows}</tbody>
    </table>
  </div>"""


def _build_going_cold_section(going_cold: list[dict] | None) -> str:
    if not going_cold:
        return ""
    rows = ""
    for r in going_cold:
        rows += f"""
        <tr>
          <td style="padding:8px;border-bottom:1px solid #eee;font-weight:600;">{r['company']}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;color:#666;">{r.get('submarket') or '—'}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;color:{_tier_color(r['score'])};font-weight:700;">{r['score']:.0f}</td>
          <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;color:#d32f2f;font-weight:600;">{r['days_stale']}d</td>
          <td style="padding:8px;border-bottom:1px solid #eee;color:#888;font-size:12px;">{r.get('last_signal_date') or '—'}</td>
        </tr>"""
    return f"""
  <div style="padding:20px 0;">
    <h2 style="margin:0 0 4px 4px;font-size:16px;color:#b71c1c;">Going Cold</h2>
    <p style="margin:0 0 12px 4px;font-size:12px;color:#888;">Leads with no new signals in 30+ days — reach out before they slip away.</p>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <thead>
        <tr style="background:#f8f8f8;color:#555;font-size:11px;text-transform:uppercase;letter-spacing:.5px;">
          <th style="padding:8px;text-align:left;border-bottom:2px solid #ddd;">Company</th>
          <th style="padding:8px;border-bottom:2px solid #ddd;">Submarket</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Score</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Stale</th>
          <th style="padding:8px;border-bottom:2px solid #ddd;">Last Signal</th>
        </tr>
      </thead>
      <tbody>{rows}</tbody>
    </table>
  </div>"""


def build_html(
    top_leads: list[dict],
    new_leads: list[dict],
    movers: list[dict],
    submarket_summary: list[dict] | None = None,
    going_cold: list[dict] | None = None,
) -> str:
    today_str  = date.today().strftime("%A, %B %d, %Y")
    hot        = [r for r in top_leads if r["score"] >= LEAD_TIERS["hot"]]
    strong     = [r for r in top_leads if LEAD_TIERS["strong"] <= r["score"] < LEAD_TIERS["hot"]]
    medium     = [r for r in top_leads if LEAD_TIERS["medium"] <= r["score"] < LEAD_TIERS["strong"]]

    def section_header(title: str) -> str:
        return f"""
        <tr>
          <td colspan="5" style="background:#f5f5f5;padding:10px 8px;font-weight:700;
              font-size:13px;color:#333;border-top:2px solid #ddd;letter-spacing:.5px;">
            {title}
          </td>
        </tr>"""

    rows = ""
    if hot:
        rows += section_header("FIRE  HOT LEADS (80+)")
        for r in hot:
            rows += _lead_row(r)
    if strong:
        rows += section_header("STRONG LEADS (60-79)")
        for r in strong:
            rows += _lead_row(r)
    if medium:
        rows += section_header("MEDIUM LEADS (40-59)")
        for r in medium:
            rows += _lead_row(r)

    new_rows = "".join(_simple_row(r) for r in new_leads) if new_leads else (
        "<tr><td colspan='5' style='padding:12px;color:#888;'>No new companies this week.</td></tr>"
    )

    mover_rows = "".join(_simple_row(r) for r in movers) if movers else (
        "<tr><td colspan='5' style='padding:12px;color:#888;'>No recent activity.</td></tr>"
    )

    total_leads = len(top_leads)

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;max-width:780px;margin:0 auto;color:#222;background:#fff;">

  <!-- Header -->
  <div style="background:#1a237e;color:white;padding:24px 28px;border-radius:6px 6px 0 0;">
    <div style="font-size:22px;font-weight:700;">Doug's Illinois Warehouse World</div>
    <div style="font-size:14px;opacity:.85;margin-top:4px;">Weekly Lead Digest &mdash; {today_str}</div>
  </div>

  <!-- Summary bar -->
  <div style="background:#e8eaf6;padding:14px 28px;display:flex;gap:32px;font-size:13px;">
    <span><strong>{len(hot)}</strong> Hot leads</span>
    <span><strong>{len(strong)}</strong> Strong leads</span>
    <span><strong>{len(new_leads)}</strong> New this week</span>
    <span><strong>{total_leads}</strong> Total tracked ({LEAD_TIERS['medium']}+ score)</span>
  </div>

  <!-- Main leads table -->
  <div style="padding:20px 0;">
    <h2 style="margin:0 0 12px 4px;font-size:16px;color:#1a237e;">Top Leads</h2>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <thead>
        <tr style="background:#f8f8f8;color:#555;font-size:11px;text-transform:uppercase;letter-spacing:.5px;">
          <th style="padding:8px;text-align:left;border-bottom:2px solid #ddd;">Company</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Score</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Signals</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Est. SF</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Timeline</th>
        </tr>
      </thead>
      <tbody>
        {rows if rows else '<tr><td colspan="5" style="padding:16px;color:#888;">No leads above threshold.</td></tr>'}
      </tbody>
    </table>
  </div>

  <!-- New to Radar -->
  <div style="padding:20px 0;">
    <h2 style="margin:0 0 12px 4px;font-size:16px;color:#1a237e;">New to Radar This Week</h2>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <thead>
        <tr style="background:#f8f8f8;color:#555;font-size:11px;text-transform:uppercase;letter-spacing:.5px;">
          <th style="padding:8px;text-align:left;border-bottom:2px solid #ddd;">Company</th>
          <th style="padding:8px;border-bottom:2px solid #ddd;">Submarket</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Score</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Signals</th>
          <th style="padding:8px;border-bottom:2px solid #ddd;">First Seen</th>
        </tr>
      </thead>
      <tbody>{new_rows}</tbody>
    </table>
  </div>

  <!-- Score movers -->
  <div style="padding:20px 0;">
    <h2 style="margin:0 0 12px 4px;font-size:16px;color:#1a237e;">Recent Activity (Last 7 Days)</h2>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <thead>
        <tr style="background:#f8f8f8;color:#555;font-size:11px;text-transform:uppercase;letter-spacing:.5px;">
          <th style="padding:8px;text-align:left;border-bottom:2px solid #ddd;">Company</th>
          <th style="padding:8px;border-bottom:2px solid #ddd;">Submarket</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Score</th>
          <th style="padding:8px;text-align:center;border-bottom:2px solid #ddd;">Signals</th>
          <th style="padding:8px;border-bottom:2px solid #ddd;">Last Signal</th>
        </tr>
      </thead>
      <tbody>{mover_rows}</tbody>
    </table>
  </div>

  {_build_submarket_section(submarket_summary)}

  {_build_going_cold_section(going_cold)}

  <!-- Footer -->
  <div style="border-top:1px solid #ddd;padding:16px;font-size:11px;color:#999;text-align:center;">
    Generated by Doug's Illinois Warehouse World &mdash; {datetime.now().strftime("%Y-%m-%d %H:%M")}
    &nbsp;|&nbsp; Scores decay automatically &mdash; act on fresh signals.
  </div>

</body>
</html>"""


# ── Send ──────────────────────────────────────────────────────────────────────

def send(html: str, to_addrs: list[str]) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = SUBJECT
    msg["From"]    = FROM_ADDR
    msg["To"]      = ", ".join(to_addrs)
    msg.attach(MIMEText(html, "html", "utf-8"))

    print(f"Connecting to {SMTP_HOST}:{SMTP_PORT}...")
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.ehlo()
        server.starttls()
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.sendmail(FROM_ADDR, to_addrs, msg.as_string())
    print(f"Digest sent to: {', '.join(to_addrs)}")


def preview(html: str) -> None:
    """Write to a temp HTML file and open in browser for preview."""
    import tempfile, webbrowser
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".html", delete=False, encoding="utf-8"
    ) as f:
        f.write(html)
        path = f.name
    print(f"Preview saved: {path}")
    webbrowser.open(f"file://{path}")


# ── Entry point ───────────────────────────────────────────────────────────────

def run(send_email: bool = True) -> None:
    if not DB_PATH.exists():
        print("ERROR: database not found. Run `python main.py` first.")
        sys.exit(1)

    print("Querying leads...")
    top_leads          = _get_top_leads(min_score=40.0, limit=25)
    new_leads          = _get_new_leads(days=7)
    movers             = _get_score_movers(days=7, limit=10)
    submarket_summary  = _get_submarket_summary()
    going_cold         = _get_going_cold(days=30, limit=10)

    print(f"  Top leads (40+): {len(top_leads)}")
    print(f"  New this week:   {len(new_leads)}")
    print(f"  Recent movers:   {len(movers)}")
    print(f"  Submarkets:      {len(submarket_summary)}")
    print(f"  Going cold:      {len(going_cold)}")

    html = build_html(top_leads, new_leads, movers, submarket_summary, going_cold)

    if not send_email:
        preview(html)
        return

    to_addrs = [a.strip() for a in TO_ADDRS_RAW.split(",") if a.strip()]
    if not to_addrs:
        print("ERROR: set DIGEST_TO env var to a comma-separated list of recipients.")
        print("       Running in preview mode instead.")
        preview(html)
        return

    if not SMTP_USER or not SMTP_PASSWORD:
        print("ERROR: set DIGEST_SMTP_USER and DIGEST_SMTP_PASSWORD env vars.")
        print("       Running in preview mode instead.")
        preview(html)
        return

    send(html, to_addrs)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Send (or preview) the weekly lead digest")
    parser.add_argument("--preview", action="store_true", help="Open in browser instead of sending")
    args = parser.parse_args()
    run(send_email=not args.preview)
