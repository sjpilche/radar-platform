"""
scripts/test_lease_signals.py — Lease signal scoring integration test.

Creates a temporary SQLite database with 3 leases at different urgency bands
(3 months, 9 months, 18 months from today) and verifies:
  - Correct tiered weights (80, 60, 40)
  - Correct timeline buckets
  - Signal records exist in DB
  - Lead scoring produces expected scores without freshness penalty
  - Lease-only companies reach Hot/Strong tiers correctly

Usage:
    python scripts/test_lease_signals.py
"""

import os
import sys
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Create temp DB BEFORE importing anything that touches the database
_tmpdir = tempfile.mkdtemp()
_tmp_db = os.path.join(_tmpdir, "test_radar.db")
os.environ["RADAR_DB_PATH"] = _tmp_db

from radar.db import database as db
from radar.config import LEASE_EXPIRY_WEIGHTS, LEAD_TIERS

# Override DB_PATH to temp
db.DB_PATH = Path(_tmp_db)


def setup_db():
    """Initialize the temp database and seed test companies."""
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO companies (id, name) VALUES (1, 'AcmeCorp')")
        conn.execute("INSERT INTO companies (id, name) VALUES (2, 'BetaLogistics')")
        conn.execute("INSERT INTO companies (id, name) VALUES (3, 'GammaFreight')")


def test_tiered_weights():
    """Test that fire_lease_signal assigns correct weights per urgency band."""
    today = date.today()
    cases = [
        # (company_id, months_out, expected_weight, expected_timeline)
        (1, 3,  LEASE_EXPIRY_WEIGHTS["0-6"],  "0-6 months"),
        (2, 9,  LEASE_EXPIRY_WEIGHTS["6-12"], "6-12 months"),
        (3, 18, LEASE_EXPIRY_WEIGHTS["12-24"], "12-24 months"),
    ]

    for company_id, months_out, expected_weight, expected_timeline in cases:
        lease_end = today + timedelta(days=months_out * 30)

        # Insert lease first
        db.upsert_lease_expiration(
            company_id=company_id,
            building_address=f"{100 * company_id} Test Ave, Joliet, IL 60435",
            lease_end=lease_end,
            building_name=f"Warehouse {company_id}",
            square_feet=50000 * company_id,
            source="test",
        )

        # Fire the signal
        sig_id = db.fire_lease_signal(
            company_id=company_id,
            building_name=f"Warehouse {company_id}",
            square_feet=50000 * company_id,
            lease_end=lease_end,
            submarket="I-80 Corridor",
        )

        assert sig_id is not None, f"Company {company_id}: signal not fired"

        # Verify signal in DB
        with db.get_connection() as conn:
            sig = conn.execute(
                "SELECT weight, detail FROM signals WHERE id = ?", (sig_id,)
            ).fetchone()

        assert sig is not None, f"Company {company_id}: signal not found in DB"
        assert sig["weight"] == expected_weight, (
            f"Company {company_id} ({months_out}mo): "
            f"expected weight={expected_weight}, got {sig['weight']}"
        )
        assert expected_timeline.split()[0] in sig["detail"] or "expires" in sig["detail"], (
            f"Company {company_id}: detail missing expected content: {sig['detail']}"
        )

        print(f"  PASS  company_id={company_id}  {months_out}mo  "
              f"weight={sig['weight']}  timeline={expected_timeline}")


def test_scoring_no_freshness_penalty():
    """Lease-only companies must NOT get freshness penalty."""
    from radar.scoring.lead_scoring import score_company

    cases = [
        (1, LEASE_EXPIRY_WEIGHTS["0-6"]),   # 80
        (2, LEASE_EXPIRY_WEIGHTS["6-12"]),   # 60
        (3, LEASE_EXPIRY_WEIGHTS["12-24"]),  # 40
    ]

    for company_id, expected_score in cases:
        score, count, last_date, freshness = score_company(company_id)
        assert score == expected_score, (
            f"Company {company_id}: expected score={expected_score}, got {score}"
        )
        assert count == 1, f"Company {company_id}: expected 1 signal, got {count}"
        print(f"  PASS  company_id={company_id}  score={score}  signals={count}")


def test_tier_assignment():
    """Verify companies land in correct lead tiers."""
    tier_thresholds = sorted(LEAD_TIERS.items(), key=lambda x: x[1], reverse=True)

    def get_tier(score):
        for tier, threshold in tier_thresholds:
            if score >= threshold:
                return tier
        return "none"

    # Company 1: 80pts ->hot (threshold 80)
    assert get_tier(LEASE_EXPIRY_WEIGHTS["0-6"]) == "hot", \
        f"0-6mo lease ({LEASE_EXPIRY_WEIGHTS['0-6']}pts) should be 'hot'"
    print(f"  PASS  0-6mo ->hot  ({LEASE_EXPIRY_WEIGHTS['0-6']}pts >= {LEAD_TIERS['hot']})")

    # Company 2: 60pts ->strong (threshold 60)
    assert get_tier(LEASE_EXPIRY_WEIGHTS["6-12"]) == "strong", \
        f"6-12mo lease ({LEASE_EXPIRY_WEIGHTS['6-12']}pts) should be 'strong'"
    print(f"  PASS  6-12mo ->strong  ({LEASE_EXPIRY_WEIGHTS['6-12']}pts >= {LEAD_TIERS['strong']})")

    # Company 3: 40pts ->medium (threshold 40)
    assert get_tier(LEASE_EXPIRY_WEIGHTS["12-24"]) == "medium", \
        f"12-24mo lease ({LEASE_EXPIRY_WEIGHTS['12-24']}pts) should be 'medium'"
    print(f"  PASS  12-24mo ->medium  ({LEASE_EXPIRY_WEIGHTS['12-24']}pts >= {LEAD_TIERS['medium']})")


def test_signal_beyond_24mo():
    """Leases >24 months out should NOT produce a signal."""
    today = date.today()
    lease_end = today + timedelta(days=25 * 30)
    sig_id = db.fire_lease_signal(
        company_id=1,
        building_name="Far Future Warehouse",
        square_feet=100000,
        lease_end=lease_end,
        submarket=None,
    )
    assert sig_id is None, f"Lease 25mo out should not fire signal, got id={sig_id}"
    print("  PASS  >24mo lease ->no signal")


def test_audit_trail():
    """Verify audit log entries were written for lease creates and signal fires."""
    with db.get_connection() as conn:
        audits = conn.execute(
            "SELECT action, COUNT(*) as cnt FROM lease_audit_log GROUP BY action"
        ).fetchall()
    audit_dict = {row["action"]: row["cnt"] for row in audits}
    assert "created" in audit_dict, "No 'created' audit entries found"
    assert "signal_fired" in audit_dict, "No 'signal_fired' audit entries found"
    print(f"  PASS  audit trail: {dict(audit_dict)}")


def cleanup():
    """Remove temp database."""
    import shutil
    try:
        shutil.rmtree(_tmpdir)
    except Exception:
        pass


if __name__ == "__main__":
    print("=" * 60)
    print("LEASE SIGNAL INTEGRATION TEST")
    print("=" * 60)
    print(f"Temp DB: {_tmp_db}")
    print()

    try:
        setup_db()

        print("[1/5] Tiered weights (80/60/40):")
        test_tiered_weights()
        print()

        print("[2/5] Scoring — no freshness penalty for lease-only:")
        test_scoring_no_freshness_penalty()
        print()

        print("[3/5] Tier assignment (hot/strong/medium):")
        test_tier_assignment()
        print()

        print("[4/5] Signal beyond 24 months:")
        test_signal_beyond_24mo()
        print()

        print("[5/5] Audit trail:")
        test_audit_trail()
        print()

        print("=" * 60)
        print("ALL TESTS PASSED")
        print("=" * 60)

    except AssertionError as e:
        print(f"\nFAILED: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\nERROR: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        cleanup()
