"""
analytics/signal_discovery.py -- Detect potential new useful signals.

Analyzes converting companies for patterns not currently captured as
explicit signal types. Looks at:
  - Trigger types that appear on converting leads but aren't weighted signals
  - Job title patterns in converting companies' contacts
  - Signal co-occurrence patterns
  - Industry concentrations in conversions

Outputs a structured report of candidate signals.
"""

import json
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, SIGNAL_WEIGHTS
from radar_core.db.database import get_connection

logger = logging.getLogger(__name__)


def _get_converting_accounts(db_path) -> set[int]:
    """Account IDs that produced positive replies or meetings."""
    with get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT DISTINCT l.account_id
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            WHERE p.meeting_booked = 1 OR p.reply_type = 'positive'
        """).fetchall()
    return {r["account_id"] for r in rows}


def _get_non_converting_accounts(db_path) -> set[int]:
    """Account IDs that were contacted but got no positive results."""
    with get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT DISTINCT l.account_id
            FROM pilot_log p
            JOIN leads l ON l.id = p.lead_id
            WHERE l.account_id NOT IN (
                SELECT DISTINCT l2.account_id
                FROM pilot_log p2
                JOIN leads l2 ON l2.id = p2.lead_id
                WHERE p2.meeting_booked = 1 OR p2.reply_type = 'positive'
            )
        """).fetchall()
    return {r["account_id"] for r in rows}


def discover_trigger_patterns(db_path=None) -> list[dict]:
    """Find trigger types disproportionately present on converting accounts.

    Compares trigger frequency on converting vs non-converting accounts.
    """
    db = db_path or DB_PATH
    converting = _get_converting_accounts(db)
    non_converting = _get_non_converting_accounts(db)

    if not converting:
        return []

    with get_connection(db) as conn:
        triggers = conn.execute(
            "SELECT account_id, trigger_type FROM triggers"
        ).fetchall()

    conv_triggers = Counter()
    non_conv_triggers = Counter()

    for t in triggers:
        if t["account_id"] in converting:
            conv_triggers[t["trigger_type"]] += 1
        elif t["account_id"] in non_converting:
            non_conv_triggers[t["trigger_type"]] += 1

    results = []
    conv_total = len(converting) or 1
    non_conv_total = len(non_converting) or 1

    for trigger_type in set(conv_triggers) | set(non_conv_triggers):
        conv_rate = conv_triggers[trigger_type] / conv_total
        non_conv_rate = non_conv_triggers[trigger_type] / non_conv_total

        # Signal is interesting if more common on converters
        if conv_rate > non_conv_rate * 1.3 and conv_triggers[trigger_type] >= 2:
            lift = round(conv_rate / max(non_conv_rate, 0.01), 2)
            already_signal = trigger_type.upper() in SIGNAL_WEIGHTS

            results.append({
                "trigger_type": trigger_type,
                "converting_count": conv_triggers[trigger_type],
                "non_converting_count": non_conv_triggers[trigger_type],
                "converting_rate": round(conv_rate * 100, 1),
                "lift": lift,
                "already_a_signal": already_signal,
                "recommendation": "increase_weight" if already_signal else "consider_new_signal",
            })

    results.sort(key=lambda x: x["lift"], reverse=True)
    return results


def discover_title_patterns(db_path=None) -> list[dict]:
    """Find contact title keywords more common on converting accounts."""
    db = db_path or DB_PATH
    converting = _get_converting_accounts(db)
    non_converting = _get_non_converting_accounts(db)

    if not converting:
        return []

    with get_connection(db) as conn:
        contacts = conn.execute(
            "SELECT account_id, title FROM contacts WHERE title IS NOT NULL"
        ).fetchall()

    conv_titles = Counter()
    non_conv_titles = Counter()

    for c in contacts:
        if not c["title"]:
            continue
        # Normalize title to keywords
        words = c["title"].lower().split()
        for word in words:
            word = word.strip(".,;:()")
            if len(word) < 3:
                continue
            if c["account_id"] in converting:
                conv_titles[word] += 1
            elif c["account_id"] in non_converting:
                non_conv_titles[word] += 1

    results = []
    for word in conv_titles:
        if conv_titles[word] < 2:
            continue
        conv_rate = conv_titles[word]
        non_conv_rate = non_conv_titles.get(word, 0)
        if conv_rate > non_conv_rate:
            lift = round(conv_rate / max(non_conv_rate, 0.5), 2)
            results.append({
                "title_keyword": word,
                "converting_count": conv_rate,
                "non_converting_count": non_conv_rate,
                "lift": lift,
            })

    results.sort(key=lambda x: x["lift"], reverse=True)
    return results[:15]


def discover_signal_cooccurrence(db_path=None) -> list[dict]:
    """Find signal combinations that appear disproportionately on converters."""
    db = db_path or DB_PATH
    converting = _get_converting_accounts(db)
    non_converting = _get_non_converting_accounts(db)

    if not converting:
        return []

    with get_connection(db) as conn:
        signals = conn.execute(
            "SELECT account_id, signal_type FROM signals"
        ).fetchall()

    account_signals = defaultdict(set)
    for s in signals:
        account_signals[s["account_id"]].add(s["signal_type"])

    conv_combos = Counter()
    non_conv_combos = Counter()

    for acct_id, sigs in account_signals.items():
        sorted_sigs = sorted(sigs)
        for i in range(len(sorted_sigs)):
            for j in range(i + 1, len(sorted_sigs)):
                combo = f"{sorted_sigs[i]} + {sorted_sigs[j]}"
                if acct_id in converting:
                    conv_combos[combo] += 1
                elif acct_id in non_converting:
                    non_conv_combos[combo] += 1

    results = []
    for combo in conv_combos:
        if conv_combos[combo] < 2:
            continue
        conv_count = conv_combos[combo]
        non_conv_count = non_conv_combos.get(combo, 0)
        if conv_count > non_conv_count:
            lift = round(conv_count / max(non_conv_count, 0.5), 2)
            results.append({
                "signal_combo": combo,
                "converting_count": conv_count,
                "non_converting_count": non_conv_count,
                "lift": lift,
            })

    results.sort(key=lambda x: x["lift"], reverse=True)
    return results[:10]


def discover_industry_concentration(db_path=None) -> list[dict]:
    """Find industries over-represented in converting accounts."""
    db = db_path or DB_PATH
    converting = _get_converting_accounts(db)
    non_converting = _get_non_converting_accounts(db)

    if not converting:
        return []

    with get_connection(db) as conn:
        accounts = conn.execute(
            "SELECT id, industry FROM accounts WHERE industry IS NOT NULL"
        ).fetchall()

    conv_ind = Counter()
    non_conv_ind = Counter()

    for a in accounts:
        if a["id"] in converting:
            conv_ind[a["industry"]] += 1
        elif a["id"] in non_converting:
            non_conv_ind[a["industry"]] += 1

    results = []
    conv_total = len(converting) or 1
    non_conv_total = len(non_converting) or 1

    for ind in conv_ind:
        conv_rate = conv_ind[ind] / conv_total
        non_conv_rate = non_conv_ind.get(ind, 0) / non_conv_total

        if conv_rate > non_conv_rate:
            lift = round(conv_rate / max(non_conv_rate, 0.01), 2)
            results.append({
                "industry": ind,
                "converting_count": conv_ind[ind],
                "non_converting_count": non_conv_ind.get(ind, 0),
                "converting_rate": round(conv_rate * 100, 1),
                "lift": lift,
            })

    results.sort(key=lambda x: x["lift"], reverse=True)
    return results


def generate_discovery_report(db_path=None) -> dict:
    """Generate the full signal discovery report.

    Returns a structured dict with all discovery findings.
    """
    db = db_path or DB_PATH

    converting = _get_converting_accounts(db)
    non_converting = _get_non_converting_accounts(db)

    if not converting:
        return {
            "status": "insufficient_data",
            "message": "No converting accounts found. Need positive replies or meetings before discovery works.",
            "trigger_patterns": [],
            "title_patterns": [],
            "signal_cooccurrence": [],
            "industry_concentration": [],
            "converting_accounts": 0,
            "non_converting_accounts": len(non_converting),
        }

    return {
        "status": "ready",
        "converting_accounts": len(converting),
        "non_converting_accounts": len(non_converting),
        "trigger_patterns": discover_trigger_patterns(db),
        "title_patterns": discover_title_patterns(db),
        "signal_cooccurrence": discover_signal_cooccurrence(db),
        "industry_concentration": discover_industry_concentration(db),
    }
