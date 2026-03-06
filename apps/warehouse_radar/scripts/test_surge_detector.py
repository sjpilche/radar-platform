"""
scripts/test_surge_detector.py -- Surge detector integration tests.

Creates a temporary SQLite database with seeded job_posting_daily rollup data
and verifies surge detection logic across 7 test cases:

  1. No data -> no signal
  2. V30 below minimum -> no signal
  3. MoM >= 30% with V30 >= 5 -> HIRING_SURGE fires
  4. Z-score >= 2.0 with V30 >= 5 -> HIRING_SURGE fires
  5. Run twice same week -> no duplicate (UNIQUE constraint)
  6. Coexistence: company has both HIRING_SPIKE and HIRING_SURGE
  7. Lead scoring integration: HIRING_SURGE weight and decay

Usage:
    python scripts/test_surge_detector.py
"""

import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Create temp DB BEFORE importing anything that touches the database
_tmpdir = tempfile.mkdtemp()
_tmp_db = os.path.join(_tmpdir, "test_radar.db")

from radar.db import database as db
from radar.config import SIGNAL_WEIGHTS, SIGNAL_DECAY_DAYS

# Override DB_PATH to temp
db.DB_PATH = Path(_tmp_db)

passed = 0
failed = 0


def _ok(label: str):
    global passed
    passed += 1
    print(f"  PASS: {label}")


def _fail(label: str, detail: str = ""):
    global failed
    failed += 1
    msg = f"  FAIL: {label}"
    if detail:
        msg += f" -- {detail}"
    print(msg)


def _assert(cond: bool, label: str, detail: str = ""):
    if cond:
        _ok(label)
    else:
        _fail(label, detail)


def setup_db():
    """Initialize temp database and seed test companies."""
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO companies (id, name) VALUES (1, 'NoDataCorp')")
        conn.execute("INSERT INTO companies (id, name) VALUES (2, 'LowVolumeCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (3, 'MoMSurgeCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (4, 'ZScoreSurgeCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (5, 'DedupCo')")
        conn.execute("INSERT INTO companies (id, name) VALUES (6, 'CoexistCo')")


def seed_rollups():
    """Seed job_posting_daily rows for test scenarios."""
    today = date.today()

    # Company 2: Low volume -- V30 = 3 (below SURGE_MIN_POSTINGS_V30 = 5)
    for i in range(3):
        db.upsert_daily_rollup(
            company_id=2,
            post_date=today - timedelta(days=i * 5),
            count=1, wh_count=1,
        )

    # Company 3: MoM surge -- prior 30d = 5, current 30d = 10 -> MoM = +100%
    # Prior period: days -60 to -31
    for i in range(5):
        db.upsert_daily_rollup(
            company_id=3,
            post_date=today - timedelta(days=35 + i * 5),
            count=1, wh_count=1,
        )
    # Current period: days -30 to -1 (10 postings)
    for i in range(10):
        db.upsert_daily_rollup(
            company_id=3,
            post_date=today - timedelta(days=1 + i * 3),
            count=1, wh_count=1,
        )

    # Company 4: Z-score surge -- steady baseline then spike
    # Baseline: 90 days ago to 8 days ago, 1 posting per week (~12 weeks)
    for week_offset in range(12):
        db.upsert_daily_rollup(
            company_id=4,
            post_date=today - timedelta(days=85 - week_offset * 7),
            count=1, wh_count=1,
        )
    # Current week: 8 postings in last 7 days (vs baseline avg of ~1/week -> z >> 2)
    for i in range(8):
        db.upsert_daily_rollup(
            company_id=4,
            post_date=today - timedelta(days=i),
            count=1, wh_count=1,
        )

    # Company 5: Same as Company 3 pattern for dedup test
    for i in range(5):
        db.upsert_daily_rollup(
            company_id=5,
            post_date=today - timedelta(days=35 + i * 5),
            count=1, wh_count=1,
        )
    for i in range(10):
        db.upsert_daily_rollup(
            company_id=5,
            post_date=today - timedelta(days=1 + i * 3),
            count=1, wh_count=1,
        )

    # Company 6: Coexistence test -- also seed for surge
    for i in range(5):
        db.upsert_daily_rollup(
            company_id=6,
            post_date=today - timedelta(days=35 + i * 5),
            count=1, wh_count=1,
        )
    for i in range(10):
        db.upsert_daily_rollup(
            company_id=6,
            post_date=today - timedelta(days=1 + i * 3),
            count=1, wh_count=1,
        )


def test_1_no_data():
    """Company 1 has no rollup data -> no signal."""
    print("\n[Test 1] No data -> no signal")
    from radar.signals.surge_detector import _compute_surge_metrics
    metrics = _compute_surge_metrics(1, ref_date=date.today())
    _assert(metrics is None, "No metrics returned for company with no data")


def test_2_below_minimum():
    """Company 2 has V30=3 (below minimum) -> no signal."""
    print("\n[Test 2] V30 below minimum -> no signal")
    from radar.signals.surge_detector import _compute_surge_metrics, _is_surge
    metrics = _compute_surge_metrics(2, ref_date=date.today())
    _assert(metrics is not None, "Metrics returned for company with some data")
    if metrics:
        _assert(metrics["v30"] < 5, f"V30={metrics['v30']} is below minimum",
                f"V30={metrics['v30']}")
        _assert(not _is_surge(metrics), "No surge triggered for low volume")


def test_3_mom_trigger():
    """Company 3: MoM >= 30% with V30 >= 5 -> HIRING_SURGE fires."""
    print("\n[Test 3] MoM surge trigger")
    from radar.signals.surge_detector import _compute_surge_metrics, _is_surge
    metrics = _compute_surge_metrics(3, ref_date=date.today())
    _assert(metrics is not None, "Metrics returned")
    if metrics:
        _assert(metrics["v30"] >= 5, f"V30={metrics['v30']} >= 5")
        mom = metrics.get("mom_ratio")
        _assert(mom is not None and mom >= 0.30,
                f"MoM={mom:.0%} >= 30%",
                f"MoM={mom}")
        _assert(_is_surge(metrics), "Surge triggered via MoM path")


def test_4_zscore_trigger():
    """Company 4: Z-score >= 2.0 with V30 >= 5 -> HIRING_SURGE fires."""
    print("\n[Test 4] Z-score surge trigger")
    from radar.signals.surge_detector import _compute_surge_metrics, _is_surge
    metrics = _compute_surge_metrics(4, ref_date=date.today())
    _assert(metrics is not None, "Metrics returned")
    if metrics:
        _assert(metrics["v30"] >= 5, f"V30={metrics['v30']} >= 5")
        z = metrics.get("zscore")
        _assert(z is not None and z >= 2.0,
                f"z-score={z:.1f} >= 2.0",
                f"z={z}")
        _assert(_is_surge(metrics), "Surge triggered via z-score path")


def test_5_dedup():
    """Company 5: Running surge detector twice in same week -> no duplicate signal."""
    print("\n[Test 5] Dedup: no duplicate signals in same week")
    from radar.signals.surge_detector import run as run_surge

    # First run
    count1 = run_surge()
    _assert(count1 >= 1, f"First run fired {count1} signals (>= 1 expected)")

    # Second run same week -> should fire 0 new (all deduped)
    count2 = run_surge()
    _assert(count2 == 0, f"Second run fired {count2} signals (0 expected)",
            f"got {count2}")


def test_6_coexistence():
    """Company 6: Can have both HIRING_SPIKE and HIRING_SURGE signals."""
    print("\n[Test 6] Coexistence: HIRING_SPIKE + HIRING_SURGE")
    # Manually insert a HIRING_SPIKE signal
    db.upsert_signal(
        company_id=6,
        signal_type="HIRING_SPIKE",
        weight=SIGNAL_WEIGHTS["HIRING_SPIKE"],
        source="test",
        detail="HIRING_SPIKE: 15 postings in 30 days",
    )

    with db.get_connection() as conn:
        signals = conn.execute(
            "SELECT signal_type FROM signals WHERE company_id = 6"
        ).fetchall()
    types = {s["signal_type"] for s in signals}
    _assert("HIRING_SURGE" in types, "HIRING_SURGE signal exists for company 6")
    _assert("HIRING_SPIKE" in types, "HIRING_SPIKE signal also exists")
    _assert(len(types) >= 2, f"Multiple signal types coexist: {types}")


def test_7_scoring_integration():
    """HIRING_SURGE has correct weight and decay configuration."""
    print("\n[Test 7] Scoring integration: weight and decay config")
    _assert("HIRING_SURGE" in SIGNAL_WEIGHTS,
            "HIRING_SURGE in SIGNAL_WEIGHTS")
    _assert(SIGNAL_WEIGHTS["HIRING_SURGE"] == 22,
            f"Weight = {SIGNAL_WEIGHTS['HIRING_SURGE']} (expected 22)")
    _assert("HIRING_SURGE" in SIGNAL_DECAY_DAYS,
            "HIRING_SURGE in SIGNAL_DECAY_DAYS")
    _assert(SIGNAL_DECAY_DAYS["HIRING_SURGE"] == 60,
            f"Decay = {SIGNAL_DECAY_DAYS['HIRING_SURGE']} days (expected 60)")

    # Verify signal stored with correct weight
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT weight FROM signals WHERE signal_type = 'HIRING_SURGE' LIMIT 1"
        ).fetchone()
    _assert(row is not None, "HIRING_SURGE signal exists in DB")
    if row:
        _assert(row["weight"] == 22, f"Stored weight = {row['weight']} (expected 22)")


def main():
    print("=" * 60)
    print("Surge Detector Integration Tests")
    print("=" * 60)

    setup_db()
    seed_rollups()

    test_1_no_data()
    test_2_below_minimum()
    test_3_mom_trigger()
    test_4_zscore_trigger()
    test_5_dedup()
    test_6_coexistence()
    test_7_scoring_integration()

    print("\n" + "=" * 60)
    total = passed + failed
    print(f"Results: {passed}/{total} passed, {failed}/{total} failed")
    if failed:
        print("SOME TESTS FAILED")
        sys.exit(1)
    else:
        print("ALL TESTS PASSED")
    print("=" * 60)

    # Cleanup
    import shutil
    shutil.rmtree(_tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
