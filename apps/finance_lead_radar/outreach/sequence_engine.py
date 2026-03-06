"""
outreach/sequence_engine.py -- Signal-driven outreach sequence generator.

For each scored lead with contacts, generates a personalized outreach plan:
  1. Picks the best contact (highest-title person at the account)
  2. Selects the right message template based on the lead's strongest signal
  3. Creates an outreach record with status='planned'

The outreach table tracks: planned -> sent -> replied -> meeting -> closed

Can be run standalone or as a pipeline stage.
"""

import json
import logging
from pathlib import Path

import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, LEAD_TIERS
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Title priority for contact selection (higher = better outreach target)
# ---------------------------------------------------------------------------

TITLE_PRIORITY: list[str] = [
    "cfo", "chief financial officer",
    "controller", "comptroller",
    "vp finance", "vice president finance", "vp of finance",
    "director of finance", "finance director",
    "head of finance",
    "vp accounting", "director of accounting",
    "vp data", "director of data", "head of data",
    "cto", "chief technology officer",
    "director of it", "vp it", "it director",
    "coo", "chief operating officer",
    "ceo", "chief executive officer",
    "treasurer",
    "owner", "partner", "principal",
]


def _contact_priority(title: str | None) -> int:
    """Score a contact title -- lower is better (higher priority)."""
    if not title:
        return 999
    t = title.lower()
    for i, kw in enumerate(TITLE_PRIORITY):
        if kw in t:
            return i
    return 500


# ---------------------------------------------------------------------------
# Signal-specific outreach templates
# ---------------------------------------------------------------------------

SIGNAL_TEMPLATES: dict[str, dict] = {
    "RESTATEMENT": {
        "subject": "Saw the 10-K/A — happy to help with the data side",
        "body": """Hi {first_name},

I saw {company} filed an amended 10-K. I know firsthand how much work goes into a restatement — and the real problem is usually upstream: reconciliation gaps, cost codes that don't tie out, or GL entries that nobody can trace back to source.

We run a free Data Diagnostic that maps exactly where your financial data breaks down. Takes about a week, no commitment. Most companies find $50k-$150k in reconciliation gaps they didn't know about.

Would that be worth a quick call to see if it fits?

Best,
Steve""",
        "variants": [
            {
                "subject": "After a restatement, the data cleanup window is short",
                "body": """Hi {first_name},

{company}'s recent amendment caught my eye. The restatement itself is done, but the underlying data problems that caused it are probably still there — and the next close cycle will expose them again.

We help mid-market companies clean up the root cause: messy GL data, broken reconciliation workflows, and cost code inconsistencies. Our diagnostic is free and takes about a week.

Open to a 20-minute call to see if it's relevant?

Best,
Steve""",
            },
        ],
    },
    "ERP_MIGRATION": {
        "subject": "Quick question about the ERP migration at {company}",
        "body": """Hi {first_name},

I saw {company} is going through an ERP migration. I've worked with a lot of companies through these transitions, and the #1 thing that derails them is migrating dirty data into the new system.

Duplicate vendors, inconsistent cost codes, reconciliation gaps that nobody can explain — it all follows you if you don't clean it first. We built a service specifically for this: clean the data before it moves, so day one on the new system actually works.

Typically $5k-$10k, done in 2-4 weeks. Worth a conversation to see if it applies?

Best,
Steve""",
        "variants": [
            {
                "subject": "One thing most companies miss during ERP migrations",
                "body": """Hi {first_name},

Most ERP migrations at companies like {company} focus on the system — configuration, training, go-live dates. But the data migration is where things actually break. Vendor masters with duplicates, GL accounts that don't map cleanly, historical data that nobody trusts.

We help companies clean their financial data before it moves. The result: your new ERP works on day one instead of month six.

Happy to walk through what that looks like — 20 minutes, no pitch.

Best,
Steve""",
            },
        ],
    },
    "AUDIT_CHANGE": {
        "subject": "New auditors at {company} — one thing to get ahead of",
        "body": """Hi {first_name},

I noticed {company} recently changed auditing firms. Every time that happens, the new team asks for everything from scratch: PBC lists, control documentation, reconciliation evidence. It's a lot of rework.

We help companies stay continuously audit-ready so the transition is a handoff, not a fire drill. Automated reconciliation, control monitoring, and evidence packaging that the new firm can walk right into.

Worth 30 minutes to see if it fits your situation?

Best,
Steve""",
        "variants": [
            {
                "subject": "Switching auditors? Here's what usually gets missed",
                "body": """Hi {first_name},

With {company} transitioning to new auditors, the biggest headache is usually proving data integrity all over again. New sampling requirements, new questions about your controls, new PBC lists.

We built tooling that keeps your reconciliation and controls evidence current 24/7 — so when the new auditors show up, the evidence package is already there.

Open to a quick call?

Best,
Steve""",
            },
        ],
    },
    "PE_ACQUISITION": {
        "subject": "Post-acquisition data integration at {company}",
        "body": """Hi {first_name},

I saw {company} was recently acquired. Congrats.

The post-close playbook is always the same: consolidate financial data, standardize the chart of accounts, get everyone on one reporting platform. Most PE firms we talk to say it takes 6-12 months.

We've gotten that down to weeks by cleaning and normalizing the financial data first, before trying to consolidate systems.

Worth a quick call to see if it applies here?

Best,
Steve""",
    },
    "M_AND_A_ACTIVITY": {
        "subject": "The data integration side of M&A at {company}",
        "body": """Hi {first_name},

I noticed {company} is involved in M&A activity. The financial integration is always the hard part — different ERPs, different charts of accounts, different close processes.

We help companies normalize financial data across entities so you can get to consolidated reporting faster. It's the part everyone underestimates.

Would a 20-minute overview be useful?

Best,
Steve""",
    },
    "CFO_HIRE": {
        "subject": "One thing for the new CFO at {company}",
        "body": """Hi {first_name},

I saw {company} is bringing on a new CFO. Every incoming finance leader I've worked with has the same experience: they inherit data they can't trust. AR aging doesn't match the GL, cost codes are a mess, and nobody can explain the reconciliation gaps.

We run a free Data Diagnostic that maps exactly where the financial data breaks. Most new CFOs find it useful as a clean baseline before they start making decisions.

Worth 30 minutes?

Best,
Steve""",
    },
    "CFO_DEPARTURE": {
        "subject": "Finance leadership gap at {company}",
        "body": """Hi {first_name},

I saw {company} recently had a CFO transition. Finance doesn't stop just because the seat is empty, and the data problems that were being managed by the outgoing CFO are now nobody's problem.

We help companies in exactly this spot — getting the financial data cleaned up and the close process stabilized so your team isn't flying blind during the search.

Happy to talk through what that looks like if it's relevant.

Best,
Steve""",
    },
    "MATERIAL_WEAKNESS": {
        "subject": "Material weakness remediation at {company}",
        "body": """Hi {first_name},

I saw {company} disclosed a material weakness in internal controls. The remediation plan usually focuses on adding controls — but the root cause is almost always the underlying data. If your GL doesn't reconcile cleanly, no amount of controls will fix that.

We help companies build a clean data foundation first, then layer automated controls on top. That way the remediation actually sticks.

Would it help to see what that looks like?

Best,
Steve""",
    },
    "LATE_FILING": {
        "subject": "Late filing at {company} — the data side",
        "body": """Hi {first_name},

Filing delays usually come down to one thing: the data isn't ready when it needs to be. At {company}, I'm guessing there's pressure to get the numbers right and get them out faster next quarter.

We help companies build a financial data foundation that's always close-ready — automated reconciliation, continuous monitoring, and close acceleration.

Worth a conversation?

Best,
Steve""",
    },
    "IPO_FILING": {
        "subject": "S-1 filed — is the financial data audit-ready?",
        "body": """Hi {first_name},

Congrats on the S-1 at {company}. As you go through the IPO process, the scrutiny on your financial data will be intense — auditors will stress-test every reconciliation, every control, every data lineage.

We help companies get their financial data IPO-ready: clean GL reconciliation, automated controls, and board-ready reporting.

Worth a quick conversation?

Best,
Steve""",
    },
    "ACCOUNTING_FIRM_CHANGE": {
        "subject": "Switching accounting firms at {company}",
        "body": """Hi {first_name},

I noticed {company} is changing accounting firms. That transition creates a window where your financial data needs to be cleaner than ever — the new engagement team will ask different questions, need different reports, and test different controls.

We help companies get their data house in order during exactly these transitions. Free diagnostic to see where the gaps are.

Interested?

Best,
Steve""",
    },
    "CONSTRUCTION_COMPANY": {
        "subject": "Built for construction finance teams like {company}",
        "body": """Hi {first_name},

{company} caught my eye because we built our platform specifically for construction. Most finance tools don't understand retainage, AIA billing, or WIP schedules — ours does.

We cover AR collections, job costing, subcontractor compliance, and month-end close, all running on clean data.

Worth seeing a demo with construction-specific numbers?

Best,
Steve""",
    },
    "COMPETITOR_FRUSTRATION": {
        "subject": "Outgrowing your current finance tools at {company}?",
        "body": """Hi {first_name},

I saw {company} might be evaluating finance tools. If you're hitting the ceiling — reports that don't tie out, manual reconciliation, month-end that drags on — you're not alone.

The first step is usually a Data Diagnostic that shows where the data actually breaks. It's free, takes about a week.

Would 20 minutes be worth it to see if it's relevant?

Best,
Steve""",
    },
    "HIGH_INTENT_VISITOR": {
        "subject": "Saw you checking us out",
        "body": """Hi {first_name},

I noticed someone from {company} was looking at our site recently. Rather than guessing what caught your attention, figured I'd reach out directly.

Whether it's data cleanup, close acceleration, or AR automation — happy to do a quick 15-minute walkthrough tailored to {company}.

What works for your schedule?

Best,
Steve""",
    },
    "LEGACY_TECH": {
        "subject": "Finance tools holding {company} back?",
        "body": """Hi {first_name},

A lot of companies at {company}'s stage are running on finance tools that worked at half their current size. Manual exports, spreadsheet reconciliation, reports that take days.

The first step is always understanding where the data actually breaks. We run a free diagnostic that maps that out.

Worth exploring?

Best,
Steve""",
    },
    # Default fallback
    "_DEFAULT": {
        "subject": "Quick question about {company}'s financial data",
        "body": """Hi {first_name},

I came across {company} while researching companies that might benefit from what we do — financial data cleanup for mid-market companies.

We help companies go from messy ERP data to clean, close-ready books. First step is a free Data Diagnostic that maps exactly where the data breaks.

Would that be worth a conversation?

Best,
Steve""",
    },
}

# Cleanup signal pairs that should trigger a combined message
_COMBO_SIGNALS = {
    frozenset({"RESTATEMENT", "ERP_MIGRATION"}): {
        "subject": "Restatement + ERP migration — let's fix the root cause at {company}",
        "body": """Hi {first_name},

I noticed {company} filed an amendment AND is going through an ERP migration. That's actually the perfect moment to fix the root cause: the financial data itself.

Most companies migrate messy data into a new system and wonder why the problems follow them. We do it differently — our Data Rehab service cleans your data BEFORE it goes into the new ERP. Duplicate vendors, broken cost codes, reconciliation gaps all get resolved.

$5k-$10k, done in 2-4 weeks. Would it be useful to see what we'd find in your data?

— Steve""",
    },
    frozenset({"PE_ACQUISITION", "ERP_MIGRATION"}): {
        "subject": "Post-acquisition ERP consolidation at {company}",
        "body": """Hi {first_name},

I saw {company} was recently acquired AND is migrating ERP systems. That's the hardest data integration scenario there is — two sets of books, two charts of accounts, two vendor masters, all going into one system.

We specialize in exactly this. Our Data Rehab service normalizes financial data across entities and our AI platform provides a single CFO control plane from day one. Most PE firms tell us the alternative takes 6-12 months. We do it in weeks.

Worth a quick call?

— Steve""",
    },
    frozenset({"RESTATEMENT", "AUDIT_CHANGE"}): {
        "subject": "New auditors after a restatement — let's make sure the data is right at {company}",
        "body": """Hi {first_name},

I noticed {company} recently restated financials AND changed auditors. The new firm is going to stress-test every number, every reconciliation, every control. After a restatement, there's zero room for error.

We help companies build a continuously audit-ready data foundation: automated reconciliation, 15 financial control rules running 24/7, and an audit evidence package that generates itself.

Would it help to see what that looks like before the new auditors dig in?

— Steve""",
    },
}


def _pick_template(signals: list[dict], company_name: str = "") -> dict:
    """Pick the best outreach template. Check for multi-signal combos first.

    When a template has variants, selects one deterministically based on
    company_name so the same company always gets the same variant but
    different companies get different ones.
    """
    if not signals:
        return SIGNAL_TEMPLATES["_DEFAULT"]

    sig_types = {s["signal_type"] for s in signals}

    # Check for high-value signal combinations first
    for combo_key, template in _COMBO_SIGNALS.items():
        if combo_key.issubset(sig_types):
            return template

    # Fall back to single strongest signal
    sorted_sigs = sorted(signals, key=lambda s: s["weight"], reverse=True)

    for sig in sorted_sigs:
        if sig["signal_type"] in SIGNAL_TEMPLATES:
            base = SIGNAL_TEMPLATES[sig["signal_type"]]
            variants = base.get("variants")
            if variants:
                # Build pool: base template + variants
                pool = [{"subject": base["subject"], "body": base["body"]}] + variants
                idx = hash(company_name) % len(pool)
                return pool[idx]
            return base

    return SIGNAL_TEMPLATES["_DEFAULT"]


def _first_name(full_name: str) -> str:
    """Extract first name from full name."""
    parts = full_name.strip().split()
    return parts[0] if parts else "there"


def run() -> int:
    """Generate outreach plans for scored leads. Returns count of outreach records created."""
    created = 0

    with get_connection(DB_PATH) as conn:
        # Get leads that are 'new' status and have contacts, ordered by score
        leads = conn.execute("""
            SELECT l.id as lead_id, l.account_id, l.score, a.name as company_name
            FROM leads l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.status = 'new' AND l.score >= ?
            ORDER BY l.score DESC
        """, (LEAD_TIERS.get("medium", 35),)).fetchall()

    if not leads:
        logger.info("outreach: no new leads above threshold.")
        return 0

    logger.info("outreach: processing %d leads for outreach planning.", len(leads))

    for lead in leads:
        with get_connection(DB_PATH) as conn:
            # Get contacts for this account, sorted by title priority
            contacts = conn.execute("""
                SELECT id, full_name, title, email, linkedin_url
                FROM contacts
                WHERE account_id = ?
            """, (lead["account_id"],)).fetchall()

            if not contacts:
                continue

            # Pick best contact
            best_contact = min(contacts, key=lambda c: _contact_priority(c["title"]))

            # Check if outreach already exists for this contact
            existing = conn.execute(
                "SELECT 1 FROM outreach WHERE contact_id = ? LIMIT 1",
                (best_contact["id"],),
            ).fetchone()
            if existing:
                continue

            # Check opt-out list
            contact_email = best_contact["email"]
            if contact_email:
                opted_out = conn.execute(
                    "SELECT 1 FROM opt_out WHERE email = ? LIMIT 1",
                    (contact_email.lower(),),
                ).fetchone()
                if opted_out:
                    logger.info("outreach: skipping %s (opted out)", contact_email)
                    continue

            # Get signals for template selection
            signals = conn.execute("""
                SELECT signal_type, weight
                FROM signals
                WHERE account_id = ?
                ORDER BY weight DESC
            """, (lead["account_id"],)).fetchall()

            template = _pick_template(signals, lead["company_name"])
            first = _first_name(best_contact["full_name"])
            # Escape braces in company name to prevent .format() crashes
            company = lead["company_name"].replace("{", "{{").replace("}", "}}")

            try:
                subject = template["subject"].format(first_name=first, company=company)
                body = template["body"].format(first_name=first, company=company)
            except (KeyError, IndexError) as e:
                logger.warning("outreach: template format error for %s: %s", company, e)
                continue

            # Get pain score from leads.notes
            lead_row = conn.execute(
                "SELECT notes, intent_summary FROM leads WHERE account_id = ?",
                (lead["account_id"],),
            ).fetchone()
            pain_score = 0
            try:
                lead_notes = json.loads(lead_row["notes"] or "{}") if lead_row else {}
                pain_score = lead_notes.get("data_cleanup_pain_score", 0)
            except (json.JSONDecodeError, TypeError):
                pass

            # Create outreach record
            conn.execute(
                """INSERT INTO outreach (contact_id, status, channel, notes)
                   VALUES (?, 'planned', 'email', ?)""",
                (best_contact["id"], json.dumps({
                    "subject": subject,
                    "body": body,
                    "signal_type": signals[0]["signal_type"] if signals else "none",
                    "lead_score": lead["score"],
                    "pain_score": pain_score,
                    "intent_summary": (lead_row["intent_summary"] or "") if lead_row else "",
                })),
            )
            created += 1

    logger.info("outreach: created %d outreach plans.", created)
    return created
