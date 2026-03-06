"""
collectors/job_posts_stub.py -- Reads finance job posting CSV from data/inbox/.

Expects CSV columns: company_name, job_title, location, source_url

Detects finance/accounting hires and creates triggers.
"""

import csv
import json
import logging
from datetime import date
from pathlib import Path

import sys
_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from config import DB_PATH, INBOX_DIR
from radar_core.db.database import get_connection, normalize_name

logger = logging.getLogger(__name__)

# Keywords for finance role classification
CFO_KEYWORDS = ["cfo", "chief financial officer"]
CONTROLLER_KEYWORDS = ["controller", "comptroller"]
FINANCE_EXEC_KEYWORDS = [
    "vp finance", "director of finance", "head of finance",
    "vp accounting", "director of accounting", "finance director",
]


def _classify_title(title: str) -> str | None:
    """Classify a job title into a trigger type."""
    t = title.lower()
    for kw in CFO_KEYWORDS:
        if kw in t:
            return "cfo_hire"
    for kw in CONTROLLER_KEYWORDS:
        if kw in t:
            return "controller_hire"
    for kw in FINANCE_EXEC_KEYWORDS:
        if kw in t:
            return "finance_exec_hire"
    return None


def run() -> int:
    """Ingest job posting CSVs from inbox. Returns count of triggers created."""
    csv_files = list(INBOX_DIR.glob("jobs*.csv")) + list(INBOX_DIR.glob("hiring*.csv"))
    if not csv_files:
        logger.info("job_posts_stub: no CSV files found in %s", INBOX_DIR)
        return 0

    total = 0
    for csv_file in csv_files:
        logger.info("job_posts_stub: reading %s", csv_file.name)
        with open(csv_file, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            with get_connection(DB_PATH) as conn:
                for row in reader:
                    company = normalize_name(row.get("company_name", "").strip())
                    title = row.get("job_title", "").strip()
                    if not company or not title:
                        continue

                    trigger_type = _classify_title(title)
                    if not trigger_type:
                        continue

                    # Upsert account
                    cur = conn.execute(
                        """INSERT INTO accounts (name)
                           VALUES (?)
                           ON CONFLICT(name) DO UPDATE SET updated_at = CURRENT_TIMESTAMP
                           RETURNING id""",
                        (company,),
                    )
                    account_id = cur.fetchone()[0]

                    # Insert trigger (dedup by account + type + date)
                    existing = conn.execute(
                        "SELECT 1 FROM triggers WHERE account_id = ? AND trigger_type = ? AND trigger_date = ? LIMIT 1",
                        (account_id, trigger_type, date.today().isoformat()),
                    ).fetchone()
                    if existing:
                        continue

                    conn.execute(
                        """INSERT INTO triggers (account_id, trigger_type, trigger_date, payload_json, source)
                           VALUES (?, ?, ?, ?, ?)""",
                        (account_id, trigger_type, date.today().isoformat(),
                         json.dumps({"title": title}), "job_csv"),
                    )
                    total += 1

        processed = csv_file.with_suffix(".csv.done")
        csv_file.rename(processed)

    logger.info("job_posts_stub: created %d triggers", total)
    return total
