"""
collectors/linkedin_stub.py -- Reads LinkedIn-sourced CSV from data/inbox/.

Expects CSV columns: company_name, contact_name, title, linkedin_url, industry

Drop CSV files into apps/finance_lead_radar/data/inbox/ and run the pipeline.
"""

import csv
import logging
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


def run() -> int:
    """Ingest LinkedIn CSV files from inbox. Returns count of records imported."""
    csv_files = list(INBOX_DIR.glob("linkedin*.csv"))
    if not csv_files:
        logger.info("linkedin_stub: no CSV files found in %s", INBOX_DIR)
        return 0

    total = 0
    for csv_file in csv_files:
        logger.info("linkedin_stub: reading %s", csv_file.name)
        with open(csv_file, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            with get_connection(DB_PATH) as conn:
                for row in reader:
                    company = normalize_name(row.get("company_name", "").strip())
                    if not company:
                        continue

                    # Upsert account
                    cur = conn.execute(
                        """INSERT INTO accounts (name, industry)
                           VALUES (?, ?)
                           ON CONFLICT(name) DO UPDATE SET
                               industry = COALESCE(excluded.industry, industry),
                               updated_at = CURRENT_TIMESTAMP
                           RETURNING id""",
                        (company, row.get("industry", "").strip() or None),
                    )
                    account_id = cur.fetchone()[0]

                    # Upsert contact
                    contact_name = row.get("contact_name", "").strip()
                    if contact_name:
                        email = row.get("email", "").strip() or None
                        confidence = "high" if email else "medium"
                        conn.execute(
                            """INSERT INTO contacts
                               (account_id, full_name, title, email, linkedin_url, source, confidence)
                               VALUES (?, ?, ?, ?, ?, 'linkedin_csv', ?)
                               ON CONFLICT DO NOTHING""",
                            (
                                account_id,
                                contact_name,
                                row.get("title", "").strip() or None,
                                email,
                                row.get("linkedin_url", "").strip() or None,
                                confidence,
                            ),
                        )

                    total += 1

        # Move processed file
        processed = csv_file.with_suffix(".csv.done")
        csv_file.rename(processed)
        logger.info("linkedin_stub: processed %s -> %s", csv_file.name, processed.name)

    logger.info("linkedin_stub: imported %d records", total)
    return total
