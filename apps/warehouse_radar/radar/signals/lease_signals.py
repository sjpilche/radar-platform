"""
radar/signals/lease_signals.py — Automated lease signal refresh.

Scans all lease_expirations and (re-)fires LEASE_EXPIRY_KNOWN signals
for any lease ending within 24 months. Keeps signal urgency tier current
as time passes (e.g. a lease that was "Planning" last month may now be
"Approaching").

Called by the pipeline orchestrator alongside hiring_signals and
expansion_signals.
"""

import logging
from radar.db.database import get_connection, fire_lease_signal

logger = logging.getLogger(__name__)


def run() -> int:
    """Refresh lease signals for all tracked lease expirations.

    Returns count of signals created or updated.
    """
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT le.company_id, le.building_name, le.square_feet,
                   le.lease_end, le.submarket
            FROM lease_expirations le
            WHERE julianday(le.lease_end) - julianday('now') BETWEEN -30 AND 730
            """
        ).fetchall()

    fired = 0
    for row in rows:
        sig_id = fire_lease_signal(
            company_id=row["company_id"],
            building_name=row["building_name"],
            square_feet=row["square_feet"],
            lease_end=row["lease_end"],
            submarket=row["submarket"],
        )
        if sig_id is not None:
            fired += 1

    logger.info("Lease signals: %d of %d leases produced signals", fired, len(rows))
    return fired
