"""
scoring/lead_qualification.py -- Manual outbound pilot qualification layer.

For each lead, computes four sub-scores (0-100) and a deterministic review
status (send_now / review_needed / discard), plus concrete review flags.

Runs AFTER data_cleanup_scoring in the pipeline. Stores results in
leads.notes JSON under the "qa" key.

Also provides generate_pilot_report() for top-50 CSV/dict export.
"""

import json
import logging
from datetime import date, datetime
from pathlib import Path

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import (
    DB_PATH, CLEANUP_SIGNAL_TYPES, CLEANUP_PAIN_WEIGHTS,
    SIGNAL_DECAY_DAYS, LEAD_TIERS,
)
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)

# Titles that count as "senior finance contact"
_SENIOR_FINANCE_TITLES = [
    "cfo", "chief financial officer", "controller", "comptroller",
    "vp finance", "vice president finance", "vp of finance",
    "director of finance", "finance director", "head of finance",
    "vp accounting", "director of accounting", "treasurer",
]

# Titles that are acceptable but not ideal
_ACCEPTABLE_TITLES = [
    "coo", "chief operating officer", "ceo", "chief executive officer",
    "owner", "partner", "principal", "cto", "chief technology officer",
    "vp data", "director of data", "director of it", "vp it",
]

# Signal types backed by SEC filings (hard evidence)
_SEC_BACKED_SIGNALS = {
    "RESTATEMENT", "AUDIT_CHANGE", "IPO_FILING", "LATE_FILING",
    "MATERIAL_WEAKNESS",
}

# Signal types backed by news (softer evidence)
_NEWS_BACKED_SIGNALS = {
    "ERP_MIGRATION", "M_AND_A_ACTIVITY", "PE_ACQUISITION",
    "HEADCOUNT_GROWTH", "EXPANSION_ANNOUNCED", "COMPETITOR_FRUSTRATION",
    "CFO_DEPARTURE", "ACCOUNTING_FIRM_CHANGE",
}

# ICP industries where our service fits well
_STRONG_ICP_INDUSTRIES = {
    "construction", "general contractor", "subcontractor",
    "specialty contractor", "manufacturing", "professional services",
    "real estate", "healthcare", "transportation",
}


def _days_since(date_str: str | None) -> int | None:
    """Return days between date_str and today, or None if unparseable."""
    if not date_str:
        return None
    try:
        dt = datetime.fromisoformat(str(date_str)[:10])
        return (datetime.now() - dt).days
    except (ValueError, TypeError):
        return None


def _is_senior_finance(title: str | None) -> bool:
    if not title:
        return False
    t = title.lower()
    return any(kw in t for kw in _SENIOR_FINANCE_TITLES)


def _is_acceptable_title(title: str | None) -> bool:
    if not title:
        return False
    t = title.lower()
    return any(kw in t for kw in _ACCEPTABLE_TITLES)


# ── Sub-score calculators ─────────────────────────────────────────────────

def score_signal_credibility(signals: list[dict], triggers: list[dict]) -> int:
    """0-100: How trustworthy is the evidence behind the signals?

    SEC filings = high credibility. News headlines = medium. CSV stubs = low.
    Multiple independent sources = bonus.
    """
    if not signals:
        return 0

    pts = 0.0
    sig_types = {s["signal_type"] for s in signals}
    sources = {t["source"] for t in triggers} if triggers else set()

    # Base: SEC-backed signals are most credible
    sec_count = len(sig_types & _SEC_BACKED_SIGNALS)
    news_count = len(sig_types & _NEWS_BACKED_SIGNALS)
    other_count = len(sig_types) - sec_count - news_count

    pts += sec_count * 25       # up to ~125 for 5 SEC signals
    pts += news_count * 15      # up to ~120 for 8 news signals
    pts += other_count * 8

    # Source diversity bonus
    if len(sources) >= 3:
        pts += 15
    elif len(sources) >= 2:
        pts += 8

    # Penalize if ALL signals are from a single CSV stub source
    if sources == {"job_csv"} or sources == {"manual"}:
        pts *= 0.5

    return min(100, max(0, round(pts)))


def score_pain_plausibility(pain_score: float, cleanup_signals: list[str],
                            industry: str | None) -> int:
    """0-100: How plausible is it that this company actually needs data cleanup?

    High pain + cleanup signals + matching industry = high plausibility.
    """
    if pain_score == 0 and not cleanup_signals:
        return 0

    pts = 0.0

    # Pain score contributes directly (0-100 -> 0-50)
    pts += pain_score * 0.5

    # Number of distinct cleanup signals (0-10 -> 0-30)
    pts += min(len(cleanup_signals), 5) * 6

    # Industry match bonus
    if industry and industry.lower().strip() in _STRONG_ICP_INDUSTRIES:
        pts += 15
    elif industry:
        pts += 5

    # Penalty if only 1 weak signal
    if len(cleanup_signals) == 1 and cleanup_signals[0] in ("LATE_FILING", "CFO_HIRE"):
        pts *= 0.7

    return min(100, max(0, round(pts)))


def score_contact_relevance(contacts: list[dict]) -> int:
    """0-100: Do we have the right person to reach out to?

    Senior finance title + verified email = perfect.
    No contact at all = zero.
    """
    if not contacts:
        return 0

    best = 0
    for c in contacts:
        pts = 0.0
        title = c.get("title")
        email = c.get("email")
        confidence = c.get("confidence", "low")

        # Title scoring
        if _is_senior_finance(title):
            pts += 50
        elif _is_acceptable_title(title):
            pts += 25
        elif title:
            pts += 10

        # Email scoring
        if email:
            if confidence == "high":
                pts += 40
            elif confidence == "medium":
                pts += 25
            else:
                pts += 10
        # LinkedIn as fallback channel
        elif c.get("linkedin_url"):
            pts += 15

        # Name quality (placeholder names score low)
        name = c.get("full_name", "")
        if name and "New CFO at" not in name and "Unknown" not in name:
            pts += 10

        best = max(best, pts)

    return min(100, max(0, round(best)))


def score_outreach_sendability(outreach_notes: dict | None,
                               contact_email: str | None,
                               contact_confidence: str | None,
                               pain_score: float) -> int:
    """0-100: Is the drafted outreach actually ready to send?

    Needs: specific subject, non-default body, deliverable email, pain linkage.
    """
    if not outreach_notes:
        return 0

    pts = 0.0
    subject = outreach_notes.get("subject", "")
    body = outreach_notes.get("body", "")
    signal_type = outreach_notes.get("signal_type", "none")

    # Has a specific subject (not the generic default)
    if subject and "Quick question" not in subject:
        pts += 25
    elif subject:
        pts += 10

    # Body exists and is signal-specific
    if body and len(body) > 100:
        pts += 15
    if signal_type != "none" and signal_type != "_DEFAULT":
        pts += 15

    # Email deliverability
    if contact_email:
        if contact_confidence == "high":
            pts += 30
        elif contact_confidence == "medium":
            pts += 20
        elif contact_confidence == "low":
            pts += 8
    # No email = big penalty
    else:
        pts = max(pts * 0.3, pts - 30)

    # Pain linkage
    if pain_score >= 40:
        pts += 15
    elif pain_score > 0:
        pts += 5

    return min(100, max(0, round(pts)))


# ── Review flags ──────────────────────────────────────────────────────────

def compute_review_flags(
    signals: list[dict],
    contacts: list[dict],
    outreach_notes: dict | None,
    pain_score: float,
    cleanup_signals: list[str],
    industry: str | None,
    last_signal_date: str | None,
) -> list[str]:
    """Return a list of concrete review flags for human QA."""
    flags = []

    # Stale signal
    days = _days_since(last_signal_date)
    if days is not None and days > 60:
        flags.append("stale_signal")

    # Weak evidence -- only low-weight or non-cleanup signals
    if not cleanup_signals:
        flags.append("weak_evidence")
    elif len(cleanup_signals) == 1 and cleanup_signals[0] in ("LATE_FILING",):
        flags.append("weak_evidence")

    # No senior finance contact
    has_senior = any(_is_senior_finance(c.get("title")) for c in contacts)
    if not has_senior:
        flags.append("no_senior_finance_contact")

    # Low-confidence email
    best_email_conf = "low"
    for c in contacts:
        if c.get("email"):
            conf = c.get("confidence", "low")
            if conf == "high":
                best_email_conf = "high"
                break
            elif conf == "medium" and best_email_conf != "high":
                best_email_conf = "medium"

    if not any(c.get("email") for c in contacts):
        flags.append("no_email")
    elif best_email_conf == "low":
        flags.append("low_confidence_email")

    # Outreach too generic
    if outreach_notes:
        subj = outreach_notes.get("subject", "")
        if "Quick question" in subj or outreach_notes.get("signal_type") in ("none", "_DEFAULT"):
            flags.append("outreach_too_generic")

    # Weak pain linkage
    if pain_score < 15:
        flags.append("weak_pain_linkage")

    # Likely wrong ICP
    if industry:
        ind = industry.lower().strip()
        bad_industries = {"government", "education", "social services", "entertainment"}
        if ind in bad_industries:
            flags.append("likely_wrong_icp")
    elif not industry:
        flags.append("unknown_industry")

    return flags


# ── Overall review status ─────────────────────────────────────────────────

def compute_review_status(
    credibility: int,
    plausibility: int,
    contact_rel: int,
    sendability: int,
    flags: list[str],
) -> str:
    """Deterministic review status from sub-scores and flags.

    send_now:       All scores >= 40, sendability >= 50, no disqualifying flags.
    discard:        Any score == 0, or disqualifying flags present.
    review_needed:  Everything else.
    """
    disqualifying = {"likely_wrong_icp", "no_email"}

    if disqualifying & set(flags):
        return "discard"

    if credibility == 0 or plausibility == 0:
        return "discard"

    if (credibility >= 40 and plausibility >= 40
            and contact_rel >= 40 and sendability >= 50
            and "stale_signal" not in flags
            and "outreach_too_generic" not in flags):
        return "send_now"

    return "review_needed"


# ── Pipeline stage ────────────────────────────────────────────────────────

def qualify_lead(conn, lead_id: int, account_id: int) -> dict:
    """Compute all QA fields for a single lead. Returns the qa dict."""
    # Signals
    signals = [dict(r) for r in conn.execute(
        "SELECT signal_type, weight, source, created_at FROM signals WHERE account_id = ?",
        (account_id,),
    ).fetchall()]

    # Triggers
    triggers = [dict(r) for r in conn.execute(
        "SELECT trigger_type, source, trigger_date FROM triggers WHERE account_id = ?",
        (account_id,),
    ).fetchall()]

    # Account
    acct = conn.execute(
        "SELECT industry, domain FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()
    industry = acct["industry"] if acct else None

    # Lead
    lead = conn.execute(
        "SELECT score, last_signal_date, notes, intent_summary FROM leads WHERE id = ?",
        (lead_id,),
    ).fetchone()
    try:
        notes = json.loads(lead["notes"] or "{}") if lead["notes"] else {}
    except (json.JSONDecodeError, TypeError):
        notes = {}

    pain_score = notes.get("data_cleanup_pain_score", 0.0)
    cleanup_signals = notes.get("cleanup_signals", [])

    # Contacts
    contacts = [dict(r) for r in conn.execute(
        "SELECT full_name, title, email, linkedin_url, confidence FROM contacts WHERE account_id = ?",
        (account_id,),
    ).fetchall()]

    # Best contact's outreach
    outreach_notes = None
    best_contact_email = None
    best_contact_confidence = None
    for c in contacts:
        if c.get("email"):
            cid = conn.execute(
                "SELECT id FROM contacts WHERE account_id = ? AND email = ?",
                (account_id, c["email"]),
            ).fetchone()
            if cid:
                orow = conn.execute(
                    "SELECT notes FROM outreach WHERE contact_id = ? ORDER BY created_at DESC LIMIT 1",
                    (cid["id"],),
                ).fetchone()
                if orow:
                    try:
                        outreach_notes = json.loads(orow["notes"] or "{}")
                    except (json.JSONDecodeError, TypeError):
                        pass
                    best_contact_email = c["email"]
                    best_contact_confidence = c.get("confidence", "low")
                    break

    # If no outreach found via email, try any contact
    if not outreach_notes:
        for c in contacts:
            cid_row = conn.execute(
                "SELECT id FROM contacts WHERE account_id = ? AND full_name = ?",
                (account_id, c["full_name"]),
            ).fetchone()
            if cid_row:
                orow = conn.execute(
                    "SELECT notes FROM outreach WHERE contact_id = ? ORDER BY created_at DESC LIMIT 1",
                    (cid_row["id"],),
                ).fetchone()
                if orow:
                    try:
                        outreach_notes = json.loads(orow["notes"] or "{}")
                    except (json.JSONDecodeError, TypeError):
                        pass
                    best_contact_email = c.get("email")
                    best_contact_confidence = c.get("confidence", "low")
                    break

    # Compute sub-scores
    credibility = score_signal_credibility(signals, triggers)
    plausibility = score_pain_plausibility(pain_score, cleanup_signals, industry)
    contact_rel = score_contact_relevance(contacts)
    sendability = score_outreach_sendability(
        outreach_notes, best_contact_email, best_contact_confidence, pain_score,
    )

    # Flags
    flags = compute_review_flags(
        signals, contacts, outreach_notes, pain_score, cleanup_signals,
        industry, lead["last_signal_date"],
    )

    # Status
    status = compute_review_status(credibility, plausibility, contact_rel, sendability, flags)

    return {
        "signal_credibility_score": credibility,
        "pain_plausibility_score": plausibility,
        "contact_relevance_score": contact_rel,
        "outreach_sendability_score": sendability,
        "review_flags": flags,
        "manual_review_status": status,
    }


def run() -> int:
    """Qualify all leads for manual review. Returns count updated."""
    updated = 0

    with get_connection(DB_PATH) as conn:
        leads = conn.execute(
            "SELECT id, account_id FROM leads WHERE score > 0"
        ).fetchall()

    if not leads:
        logger.info("lead_qualification: no leads to qualify.")
        return 0

    logger.info("lead_qualification: qualifying %d leads.", len(leads))

    with get_connection(DB_PATH) as conn:
        for lead in leads:
            qa = qualify_lead(conn, lead["id"], lead["account_id"])

            # Merge into existing notes JSON
            existing = conn.execute(
                "SELECT notes FROM leads WHERE id = ?", (lead["id"],)
            ).fetchone()
            try:
                notes = json.loads(existing["notes"] or "{}") if existing["notes"] else {}
            except (json.JSONDecodeError, TypeError):
                notes = {}

            notes["qa"] = qa
            conn.execute(
                "UPDATE leads SET notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(notes), lead["id"]),
            )
            updated += 1

    logger.info("lead_qualification: qualified %d leads.", updated)
    return updated


# ── Pilot report generator ────────────────────────────────────────────────

def generate_pilot_report(limit: int = 50) -> list[dict]:
    """Generate the top-N pilot report as a list of dicts.

    Sorted: send_now first (by score desc), then review_needed (by score desc).
    Discards excluded.
    """
    rows = []

    with get_connection(DB_PATH) as conn:
        leads = conn.execute("""
            SELECT l.id, l.account_id, l.score, l.signal_count,
                   l.last_signal_date, l.intent_summary, l.notes,
                   l.confidence_tier,
                   a.name, a.industry, a.domain, a.hq_city, a.hq_state
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.score > 0
            ORDER BY l.score DESC
        """).fetchall()

        for lead in leads:
            try:
                notes = json.loads(lead["notes"] or "{}")
            except (json.JSONDecodeError, TypeError):
                notes = {}

            qa = notes.get("qa", {})
            status = qa.get("manual_review_status", "review_needed")
            if status == "discard":
                continue

            pain_score = notes.get("data_cleanup_pain_score", 0)
            cleanup_sigs = notes.get("cleanup_signals", [])

            # Strongest signal
            sigs = conn.execute("""
                SELECT signal_type, weight FROM signals
                WHERE account_id = ? ORDER BY weight DESC LIMIT 1
            """, (lead["account_id"],)).fetchone()
            strongest_signal = sigs["signal_type"] if sigs else ""

            # Evidence summary from triggers
            trigs = conn.execute("""
                SELECT trigger_type, payload_json FROM triggers
                WHERE account_id = ? ORDER BY trigger_date DESC LIMIT 3
            """, (lead["account_id"],)).fetchall()
            evidence_parts = []
            for t in trigs:
                try:
                    payload = json.loads(t["payload_json"] or "{}")
                except (json.JSONDecodeError, TypeError):
                    payload = {}
                headline = payload.get("headline", payload.get("title", ""))
                if headline:
                    evidence_parts.append(headline[:80])
                else:
                    evidence_parts.append(t["trigger_type"])
            evidence_summary = " | ".join(evidence_parts[:3])

            # Best contact
            contact = conn.execute("""
                SELECT c.full_name, c.title, c.email, c.confidence, c.linkedin_url,
                       o.notes as outreach_notes
                FROM contacts c
                LEFT JOIN outreach o ON o.contact_id = c.id
                WHERE c.account_id = ?
                ORDER BY
                    CASE WHEN c.email IS NOT NULL THEN 0 ELSE 1 END,
                    c.created_at ASC
                LIMIT 1
            """, (lead["account_id"],)).fetchone()

            contact_name = contact["full_name"] if contact else ""
            contact_title = contact["title"] if contact else ""
            contact_email = contact["email"] if contact else ""
            contact_confidence = contact["confidence"] if contact else ""
            draft_outreach = ""
            if contact and contact["outreach_notes"]:
                try:
                    odata = json.loads(contact["outreach_notes"])
                    subj = odata.get("subject", "")
                    body_preview = odata.get("body", "")[:150]
                    draft_outreach = f"Subject: {subj}\n{body_preview}..."
                except (json.JSONDecodeError, TypeError):
                    pass

            rows.append({
                "rank": 0,  # filled below
                "company": lead["name"],
                "industry": lead["industry"] or "",
                "domain": lead["domain"] or "",
                "pain_score": pain_score,
                "lead_score": lead["score"],
                "strongest_signal": strongest_signal,
                "evidence_summary": evidence_summary,
                "best_contact": contact_name,
                "contact_title": contact_title,
                "email": contact_email,
                "email_confidence": contact_confidence,
                "draft_outreach": draft_outreach,
                "review_flags": ", ".join(qa.get("review_flags", [])),
                "manual_review_status": status,
                "signal_credibility": qa.get("signal_credibility_score", 0),
                "pain_plausibility": qa.get("pain_plausibility_score", 0),
                "contact_relevance": qa.get("contact_relevance_score", 0),
                "outreach_sendability": qa.get("outreach_sendability_score", 0),
                "confidence_tier": lead["confidence_tier"] or "",
                "intent_summary": lead["intent_summary"] or "",
                "lead_id": lead["id"],
            })

    # Sort: send_now first, then review_needed, each by score desc
    status_order = {"send_now": 0, "review_needed": 1}
    rows.sort(key=lambda r: (status_order.get(r["manual_review_status"], 2), -r["lead_score"]))

    for i, row in enumerate(rows[:limit], 1):
        row["rank"] = i

    return rows[:limit]


def generate_pilot_csv(limit: int = 50) -> str:
    """Generate pilot report as CSV string."""
    import csv
    import io

    rows = generate_pilot_report(limit)
    if not rows:
        return ""

    buf = io.StringIO()
    fields = [
        "rank", "company", "industry", "pain_score", "lead_score",
        "strongest_signal", "evidence_summary", "best_contact",
        "contact_title", "email", "email_confidence", "draft_outreach",
        "review_flags", "manual_review_status",
        "signal_credibility", "pain_plausibility",
        "contact_relevance", "outreach_sendability",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()
