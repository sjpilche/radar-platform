"""
Tests for the Data Cleanup Sprint features:
  - Signal reweighting (config.py)
  - data_cleanup_pain_score (scoring/data_cleanup_scoring.py)
  - Outreach template selection (outreach/sequence_engine.py)
  - Daily lead report data generation
"""

import json
import sqlite3
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)


# ── Config tests ──────────────────────────────────────────────────────────

class TestConfigWeights:
    def test_cleanup_signals_are_highest_weighted(self):
        from config import SIGNAL_WEIGHTS, CLEANUP_SIGNAL_TYPES
        for sig in CLEANUP_SIGNAL_TYPES:
            assert sig in SIGNAL_WEIGHTS, f"{sig} missing from SIGNAL_WEIGHTS"
            assert SIGNAL_WEIGHTS[sig] >= 25, f"{sig} weight too low: {SIGNAL_WEIGHTS[sig]}"

    def test_deprioritized_signals_are_low(self):
        from config import SIGNAL_WEIGHTS
        assert SIGNAL_WEIGHTS["HEADCOUNT_GROWTH"] <= 10
        assert SIGNAL_WEIGHTS["EXPANSION_ANNOUNCED"] <= 10
        assert SIGNAL_WEIGHTS["FUNDING_ROUND"] <= 15

    def test_cleanup_pain_weights_sum(self):
        from config import CLEANUP_PAIN_WEIGHTS
        total = sum(CLEANUP_PAIN_WEIGHTS.values())
        assert total > 5.0, "Total pain weights should be significant"
        assert total < 20.0, "Total pain weights shouldn't be absurd"

    def test_all_cleanup_signals_have_pain_weights(self):
        from config import CLEANUP_SIGNAL_TYPES, CLEANUP_PAIN_WEIGHTS
        for sig in CLEANUP_SIGNAL_TYPES:
            assert sig in CLEANUP_PAIN_WEIGHTS, f"{sig} missing from CLEANUP_PAIN_WEIGHTS"

    def test_all_signals_have_decay(self):
        from config import SIGNAL_WEIGHTS, SIGNAL_DECAY_DAYS
        for sig in SIGNAL_WEIGHTS:
            assert sig in SIGNAL_DECAY_DAYS, f"{sig} missing from SIGNAL_DECAY_DAYS"

    def test_erp_migration_boosted(self):
        from config import SIGNAL_WEIGHTS
        assert SIGNAL_WEIGHTS["ERP_MIGRATION"] >= 30

    def test_restatement_boosted(self):
        from config import SIGNAL_WEIGHTS
        assert SIGNAL_WEIGHTS["RESTATEMENT"] >= 35


# ── Pain score computation tests ──────────────────────────────────────────

class TestPainScoreComputation:
    def test_no_signals_returns_zero(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        score, reasons = compute_pain_score([])
        assert score == 0.0
        assert reasons == []

    def test_single_restatement(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        score, reasons = compute_pain_score(["RESTATEMENT"])
        assert score > 0
        assert len(reasons) == 1
        assert "restatement" in reasons[0].lower()

    def test_multiple_cleanup_signals_higher_than_single(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        single_score, _ = compute_pain_score(["RESTATEMENT"])
        multi_score, _ = compute_pain_score(["RESTATEMENT", "ERP_MIGRATION", "AUDIT_CHANGE"])
        assert multi_score > single_score

    def test_convergence_bonus_at_three_signals(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        two_score, _ = compute_pain_score(["RESTATEMENT", "ERP_MIGRATION"])
        three_score, _ = compute_pain_score(["RESTATEMENT", "ERP_MIGRATION", "AUDIT_CHANGE"])
        # Three signals should get convergence bonus (1.2x)
        assert three_score > two_score

    def test_max_score_capped_at_100(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        from config import CLEANUP_PAIN_WEIGHTS
        all_signals = list(CLEANUP_PAIN_WEIGHTS.keys())
        score, _ = compute_pain_score(all_signals)
        assert score <= 100.0

    def test_non_cleanup_signals_ignored(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        score, reasons = compute_pain_score(["HEADCOUNT_GROWTH", "EXPANSION_ANNOUNCED"])
        assert score == 0.0
        assert reasons == []

    def test_duplicate_signals_not_double_counted(self):
        from scoring.data_cleanup_scoring import compute_pain_score
        single, _ = compute_pain_score(["RESTATEMENT"])
        double, _ = compute_pain_score(["RESTATEMENT", "RESTATEMENT"])
        assert single == double


# ── Pain score pipeline stage tests ───────────────────────────────────────

class TestPainScorePipeline:
    def _seed_data(self, conn, signal_types):
        """Insert an account, signals, and a lead for testing."""
        conn.execute("INSERT INTO accounts (name) VALUES ('Test Corp')")
        account_id = conn.execute("SELECT id FROM accounts WHERE name='Test Corp'").fetchone()[0]

        for sig in signal_types:
            conn.execute(
                "INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (?, ?, 30, 'test', '2026-W10')",
                (account_id, sig),
            )

        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, last_signal_date) VALUES (?, 50.0, ?, ?)",
            (account_id, len(signal_types), date.today().isoformat()),
        )
        conn.commit()
        return account_id

    def test_run_populates_intent_summary(self, mock_config, db_path, conn):
        self._seed_data(conn, ["RESTATEMENT", "ERP_MIGRATION"])
        from scoring import data_cleanup_scoring
        count = data_cleanup_scoring.run()
        assert count == 1

        lead = conn.execute("SELECT intent_summary, confidence_tier, notes FROM leads").fetchone()
        assert lead["intent_summary"] is not None
        assert "Pain score" in lead["intent_summary"]
        assert lead["confidence_tier"] == "strong"  # 2 cleanup signals

        notes = json.loads(lead["notes"])
        assert notes["data_cleanup_pain_score"] > 0
        assert "RESTATEMENT" in notes["cleanup_signals"]

    def test_run_with_no_cleanup_signals(self, mock_config, db_path, conn):
        self._seed_data(conn, ["HEADCOUNT_GROWTH"])
        from scoring import data_cleanup_scoring
        count = data_cleanup_scoring.run()
        assert count == 1

        lead = conn.execute("SELECT confidence_tier, notes FROM leads").fetchone()
        assert lead["confidence_tier"] == "speculative"
        notes = json.loads(lead["notes"])
        assert notes["data_cleanup_pain_score"] == 0.0

    def test_confidence_tiers(self, mock_config, db_path, conn):
        # 3+ signals = confirmed
        self._seed_data(conn, ["RESTATEMENT", "ERP_MIGRATION", "AUDIT_CHANGE"])
        from scoring import data_cleanup_scoring
        data_cleanup_scoring.run()
        lead = conn.execute("SELECT confidence_tier FROM leads").fetchone()
        assert lead["confidence_tier"] == "confirmed"


# ── Outreach template tests ──────────────────────────────────────────────

class TestOutreachTemplates:
    def test_combo_template_restatement_erp(self):
        from outreach.sequence_engine import _pick_template
        signals = [
            {"signal_type": "RESTATEMENT", "weight": 35},
            {"signal_type": "ERP_MIGRATION", "weight": 32},
        ]
        template = _pick_template(signals)
        assert "restatement" in template["subject"].lower() or "erp" in template["subject"].lower()

    def test_combo_template_pe_erp(self):
        from outreach.sequence_engine import _pick_template
        signals = [
            {"signal_type": "PE_ACQUISITION", "weight": 30},
            {"signal_type": "ERP_MIGRATION", "weight": 32},
        ]
        template = _pick_template(signals)
        assert "acquisition" in template["subject"].lower() or "erp" in template["subject"].lower()

    def test_single_signal_fallback(self):
        from outreach.sequence_engine import _pick_template
        signals = [{"signal_type": "CFO_HIRE", "weight": 30}]
        template = _pick_template(signals)
        assert "cfo" in template["subject"].lower()

    def test_default_template(self):
        from outreach.sequence_engine import _pick_template
        template = _pick_template([])
        assert "financial data" in template["subject"].lower() or "financial" in template["body"].lower()

    def test_accounting_firm_change_template_exists(self):
        from outreach.sequence_engine import SIGNAL_TEMPLATES
        assert "ACCOUNTING_FIRM_CHANGE" in SIGNAL_TEMPLATES

    def test_all_templates_have_placeholders(self):
        from outreach.sequence_engine import SIGNAL_TEMPLATES
        for key, template in SIGNAL_TEMPLATES.items():
            assert "{first_name}" in template["body"] or "{company}" in template["body"], \
                f"Template {key} missing placeholders"

    def test_title_priority_includes_data_roles(self):
        from outreach.sequence_engine import TITLE_PRIORITY
        assert "vp data" in TITLE_PRIORITY
        assert "cto" in TITLE_PRIORITY
        assert "director of it" in TITLE_PRIORITY


# ── Outreach pipeline with pain score tests ───────────────────────────────

class TestOutreachWithPainScore:
    def _seed_lead_with_contact(self, conn):
        conn.execute("INSERT INTO accounts (name, domain) VALUES ('Pain Corp', 'paincorp.com')")
        account_id = conn.execute("SELECT id FROM accounts WHERE name='Pain Corp'").fetchone()[0]

        conn.execute(
            "INSERT INTO contacts (account_id, full_name, title, email, source) VALUES (?, 'Jane Doe', 'CFO', 'jane@paincorp.com', 'test')",
            (account_id,),
        )
        conn.execute(
            "INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (?, 'RESTATEMENT', 35, 'test', '2026-W10')",
            (account_id,),
        )
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, last_signal_date, status, notes, intent_summary) VALUES (?, 80.0, 1, ?, 'new', ?, ?)",
            (account_id, date.today().isoformat(),
             json.dumps({"data_cleanup_pain_score": 65, "cleanup_signals": ["RESTATEMENT"]}),
             "Pain score: 65/100. This company filed a financial restatement."),
        )
        conn.commit()
        return account_id

    def test_outreach_includes_pain_score(self, mock_config, db_path, conn):
        self._seed_lead_with_contact(conn)
        from outreach import sequence_engine
        count = sequence_engine.run()
        assert count == 1

        outreach = conn.execute("SELECT notes FROM outreach").fetchone()
        data = json.loads(outreach["notes"])
        assert "pain_score" in data
        assert data["pain_score"] == 65
        assert "intent_summary" in data
