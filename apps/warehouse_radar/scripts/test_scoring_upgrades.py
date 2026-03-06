"""
scripts/test_scoring_upgrades.py -- Scoring upgrade integration tests.

Tests the exponential decay, convergence multiplier, and HIRING_SURGE
intelligence wiring introduced from the Google plan doc analysis.

Test cases:
  1. Exponential decay curve shape
  2. Convergence multiplier (1/2/3/5+ types)
  3. Multi-signal company scores higher than same-weight single-signal
  4. HIRING_SURGE appears in narrative text
  5. Lease-only companies still exempt from freshness penalty

Usage:
    python scripts/test_scoring_upgrades.py
"""

import os
import sys
import math
import tempfile
from datetime import date, timedelta, datetime
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Create temp DB BEFORE importing anything
_tmpdir = tempfile.mkdtemp()
_tmp_db = os.path.join(_tmpdir, "test_radar.db")

from radar.db import database as db
from radar.config import (
    CONVERGENCE_MAX, CONVERGENCE_STEP, DECAY_FLOOR,
    SIGNAL_WEIGHTS, SIGNAL_DECAY_DAYS,
    FRESHNESS_PENALTY_DAYS, FRESHNESS_PENALTY_FACTOR,
)

# Override DB_PATH
db.DB_PATH = Path(_tmp_db)

passed = 0
failed = 0


def _ok(label):
    global passed
    passed += 1
    print(f"  PASS: {label}")


def _fail(label, detail=""):
    global failed
    failed += 1
    msg = f"  FAIL: {label}"
    if detail:
        msg += f" -- {detail}"
    print(msg)


def _assert(cond, label, detail=""):
    if cond:
        _ok(label)
    else:
        _fail(label, detail)


def setup_db():
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO companies (id, name) VALUES (1, 'SingleSignalCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (2, 'MultiSignalCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (3, 'SurgeCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (4, 'LeaseOnlyCo')")


def test_1_exponential_decay():
    """Verify exponential decay curve shape."""
    print("\n[Test 1] Exponential decay curve")
    from radar.scoring.lead_scoring import _decay_factor

    # HIRING_SPIKE has decay_days=45, so half_life=22.5
    decay_days = SIGNAL_DECAY_DAYS["HIRING_SPIKE"]  # 45
    half_life = decay_days / 2.0  # 22.5

    # Day 0: factor should be 1.0
    now_str = datetime.now().isoformat()
    factor_0 = _decay_factor("HIRING_SPIKE", now_str)
    _assert(abs(factor_0 - 1.0) < 0.01, f"Day 0: factor={factor_0:.3f} ~= 1.0")

    # At half-life: factor should be ~0.5
    hl_days = int(half_life)
    half_life_date = (datetime.now() - timedelta(days=hl_days)).isoformat()
    factor_half = _decay_factor("HIRING_SPIKE", half_life_date)
    expected_half = math.exp(-math.log(2) * hl_days / half_life)
    _assert(abs(factor_half - expected_half) < 0.05,
            f"Day {hl_days} (half-life): factor={factor_half:.3f} ~= {expected_half:.3f}")

    # At decay_days: factor should be ~0.25
    full_date = (datetime.now() - timedelta(days=decay_days)).isoformat()
    factor_full = _decay_factor("HIRING_SPIKE", full_date)
    _assert(abs(factor_full - 0.25) < 0.05,
            f"Day {decay_days} (full window): factor={factor_full:.3f} ~= 0.25")

    # At 3x decay_days: should hit floor
    old_date = (datetime.now() - timedelta(days=decay_days * 3)).isoformat()
    factor_old = _decay_factor("HIRING_SPIKE", old_date)
    _assert(factor_old == DECAY_FLOOR,
            f"Day {decay_days*3}: factor={factor_old:.3f} = floor ({DECAY_FLOOR})")

    # No-decay signal (LEASE_EXPIRY_KNOWN) always 1.0
    factor_lease = _decay_factor("LEASE_EXPIRY_KNOWN", old_date)
    _assert(factor_lease == 1.0, f"LEASE_EXPIRY (no decay): factor={factor_lease}")


def test_2_convergence_multiplier():
    """Verify convergence multiplier formula."""
    print("\n[Test 2] Convergence multiplier")

    def _cm(n):
        return min(CONVERGENCE_MAX, 1.0 + CONVERGENCE_STEP * (n - 1))

    _assert(_cm(1) == 1.0, f"1 type: C_m={_cm(1)}")
    _assert(abs(_cm(2) - 1.15) < 0.001, f"2 types: C_m={_cm(2)}")
    _assert(abs(_cm(3) - 1.30) < 0.001, f"3 types: C_m={_cm(3)}")
    _assert(abs(_cm(4) - 1.45) < 0.001, f"4 types: C_m={_cm(4)}")
    _assert(_cm(5) == 1.6, f"5 types: C_m={_cm(5)} (cap)")
    _assert(_cm(10) == 1.6, f"10 types: C_m={_cm(10)} (still capped)")


def test_3_multi_vs_single_signal():
    """Multi-signal company (diverse types) scores higher than single-type."""
    print("\n[Test 3] Multi-signal beats single-signal")

    # Company 1: 3 signals, all same type (DISTRIBUTION_EXPANSION, weight=20)
    for i in range(3):
        db.upsert_signal(
            company_id=1,
            signal_type="DISTRIBUTION_EXPANSION",
            weight=SIGNAL_WEIGHTS["DISTRIBUTION_EXPANSION"],
            source="test",
            week_bucket=f"2026-{10+i}",
            detail="test signal",
        )

    # Company 2: 3 signals, 3 different types (same total raw weight: 20+20+20=60)
    db.upsert_signal(
        company_id=2,
        signal_type="DISTRIBUTION_EXPANSION",
        weight=SIGNAL_WEIGHTS["DISTRIBUTION_EXPANSION"],
        source="test",
        detail="test expansion",
    )
    db.upsert_signal(
        company_id=2,
        signal_type="HIRING_SPIKE",
        weight=SIGNAL_WEIGHTS["HIRING_SPIKE"],
        source="test",
        detail="test spike",
    )
    db.upsert_signal(
        company_id=2,
        signal_type="HIRING_SURGE",
        weight=SIGNAL_WEIGHTS["HIRING_SURGE"],
        source="test",
        detail="test surge",
    )

    from radar.scoring.lead_scoring import score_company

    score1, count1, _, _ = score_company(1)
    score2, count2, _, _ = score_company(2)

    _assert(count1 == 3, f"Company 1: {count1} signals")
    _assert(count2 == 3, f"Company 2: {count2} signals")
    _assert(score2 > score1,
            f"Multi-type ({score2:.1f}) > single-type ({score1:.1f})",
            f"score2={score2:.1f} vs score1={score1:.1f}")


def test_4_hiring_surge_narrative():
    """HIRING_SURGE generates proper narrative text."""
    print("\n[Test 4] HIRING_SURGE in narrative")

    db.upsert_signal(
        company_id=3,
        signal_type="HIRING_SURGE",
        weight=SIGNAL_WEIGHTS["HIRING_SURGE"],
        source="test",
        detail="HIRING_SURGE: V30=15, MoM=+50%, z=2.5, vel=+4/wk",
    )

    from radar.intelligence.lead_intel import (
        generate_narrative, estimate_timeline, SIGNAL_VERBS, TIMELINE_MAP,
    )

    _assert("HIRING_SURGE" in SIGNAL_VERBS, "HIRING_SURGE in SIGNAL_VERBS")
    _assert("HIRING_SURGE" in TIMELINE_MAP, "HIRING_SURGE in TIMELINE_MAP")

    tl = estimate_timeline(3, ["HIRING_SURGE"])
    _assert(tl == "3-6 months", f"Timeline={tl} (expected 3-6 months)")

    narrative = generate_narrative(
        "SurgeCo",
        ["HIRING_SURGE"],
        ["HIRING_SURGE: V30=15"],
        "emerging",
        None,
        "3-6 months",
        None,
    )
    _assert("surge" in narrative.lower(), f"Narrative contains 'surge': {narrative[:80]}...")


def test_5_lease_only_no_penalty():
    """Lease-only companies still exempt from freshness penalty."""
    print("\n[Test 5] Lease-only freshness exemption preserved")

    # Insert a lease signal dated 30 days ago (older than FRESHNESS_PENALTY_DAYS=21)
    old_date = (datetime.now() - timedelta(days=30)).isoformat()
    with db.get_connection() as conn:
        conn.execute(
            """INSERT INTO signals (company_id, signal_type, weight, source, week_bucket, detail, created_at)
               VALUES (4, 'LEASE_EXPIRY_KNOWN', 80, 'test', '2026-01', 'lease test', ?)""",
            (old_date,),
        )

    from radar.scoring.lead_scoring import score_company
    score, count, last_date, freshness = score_company(4)

    _assert(count == 1, f"Signal count = {count}")
    _assert(freshness is not None and freshness >= FRESHNESS_PENALTY_DAYS,
            f"Freshness = {freshness} days (>= {FRESHNESS_PENALTY_DAYS})")

    # LEASE_EXPIRY_KNOWN has no decay (None), so weight should be 80 * 1.0 = 80
    # Convergence with 1 type = 1.0x, and no freshness penalty
    _assert(score == 80.0, f"Score = {score} (expected 80.0, no penalty)",
            f"got {score}")


def main():
    print("=" * 60)
    print("Scoring Upgrades Integration Tests")
    print("=" * 60)

    setup_db()

    test_1_exponential_decay()
    test_2_convergence_multiplier()
    test_3_multi_vs_single_signal()
    test_4_hiring_surge_narrative()
    test_5_lease_only_no_penalty()

    print("\n" + "=" * 60)
    total = passed + failed
    print(f"Results: {passed}/{total} passed, {failed}/{total} failed")
    if failed:
        print("SOME TESTS FAILED")
        sys.exit(1)
    else:
        print("ALL TESTS PASSED")
    print("=" * 60)

    import shutil
    shutil.rmtree(_tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
