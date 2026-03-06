"""Tests for the scoring, signals, ICP, digest, and outreach pipeline stages."""

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)


def _seed_account_with_triggers(db_path, company_name="TestCorp", triggers=None, industry=None):
    """Insert an account and triggers. Returns account_id."""
    from radar_core.db.database import get_connection, normalize_name

    name = normalize_name(company_name)
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO accounts (name, industry) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET updated_at=CURRENT_TIMESTAMP RETURNING id",
            (name, industry),
        )
        account_id = cur.fetchone()[0]

        if triggers is None:
            triggers = [("cfo_hire", "2026-03-01"), ("erp_migration", "2026-03-02")]

        for trigger_type, trigger_date in triggers:
            conn.execute(
                "INSERT INTO triggers (account_id, trigger_type, trigger_date, payload_json, source) VALUES (?, ?, ?, ?, ?)",
                (account_id, trigger_type, trigger_date, '{}', "test"),
            )

    return account_id


def _seed_account_with_signals(db_path, company_name="TestCorp", signals=None, industry=None):
    """Insert an account and signals directly. Returns account_id."""
    from radar_core.db.database import get_connection, normalize_name

    name = normalize_name(company_name)
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO accounts (name, industry) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET updated_at=CURRENT_TIMESTAMP RETURNING id",
            (name, industry),
        )
        account_id = cur.fetchone()[0]

        if signals is None:
            signals = [("CFO_HIRE", 30), ("ERP_MIGRATION", 18)]

        for i, (sig_type, weight) in enumerate(signals):
            bucket = f"2026-W{10 + i:02d}"
            try:
                conn.execute(
                    "INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (?, ?, ?, ?, ?)",
                    (account_id, sig_type, weight, "test", bucket),
                )
            except sqlite3.IntegrityError:
                pass

    return account_id


# ===================================================================
# trigger_signals
# ===================================================================

class TestTriggerSignals:
    def test_converts_triggers_to_signals(self, mock_config, conn):
        aid = _seed_account_with_triggers(mock_config.DB_PATH, "SignalCorp",
                                          [("cfo_hire", "2026-03-01"), ("erp_migration", "2026-03-02")])

        from signals.trigger_signals import run
        count = run()
        assert count == 2

        signals = conn.execute("SELECT signal_type FROM signals WHERE account_id = ?", (aid,)).fetchall()
        types = {r["signal_type"] for r in signals}
        assert "CFO_HIRE" in types
        assert "ERP_MIGRATION" in types

    def test_idempotent_same_week(self, mock_config, conn):
        """Running twice in the same week should not create duplicate signals."""
        _seed_account_with_triggers(mock_config.DB_PATH, "IdempCorp", [("cfo_hire", "2026-03-01")])

        from signals.trigger_signals import run
        count1 = run()
        assert count1 >= 1  # At least one signal created

        count2 = run()
        assert count2 == 0  # No new signals second time

    def test_unmapped_trigger_type_ignored(self, mock_config, conn):
        _seed_account_with_triggers(mock_config.DB_PATH, "UnknownCorp",
                                    [("totally_unknown_type", "2026-03-01")])

        from signals.trigger_signals import run
        count = run()
        assert count == 0

    def test_all_trigger_types_have_mappings(self):
        from signals.trigger_signals import TRIGGER_TO_SIGNAL
        from config import SIGNAL_WEIGHTS

        for trigger_type, signal_type in TRIGGER_TO_SIGNAL.items():
            assert signal_type in SIGNAL_WEIGHTS, \
                f"Trigger '{trigger_type}' maps to signal '{signal_type}' which is not in SIGNAL_WEIGHTS"


# ===================================================================
# lead_scoring
# ===================================================================

class TestLeadScoring:
    def test_scores_accounts_with_signals(self, mock_config, conn):
        _seed_account_with_signals(mock_config.DB_PATH, "ScoreCorp",
                                   [("CFO_HIRE", 30), ("ERP_MIGRATION", 18)])

        from scoring.lead_scoring import run
        count = run()
        assert count == 1

        lead = conn.execute("SELECT score, signal_count FROM leads").fetchone()
        assert lead["score"] > 0
        assert lead["signal_count"] == 2

    def test_no_signals_returns_zero(self, mock_config):
        from scoring.lead_scoring import run
        count = run()
        assert count == 0

    def test_multiple_accounts_scored(self, mock_config, conn):
        _seed_account_with_signals(mock_config.DB_PATH, "Corp A", [("CFO_HIRE", 30)])
        _seed_account_with_signals(mock_config.DB_PATH, "Corp B",
                                   [("IPO_FILING", 35), ("RESTATEMENT", 28)])

        from scoring.lead_scoring import run
        count = run()
        assert count == 2

        leads = conn.execute("SELECT score FROM leads ORDER BY score DESC").fetchall()
        assert len(leads) == 2
        # Corp B should score higher (2 signals with higher weights)
        assert leads[0]["score"] > leads[1]["score"]


# ===================================================================
# icp_scoring
# ===================================================================

class TestICPScoring:
    def test_construction_gets_multiplier(self, mock_config, conn):
        _seed_account_with_signals(mock_config.DB_PATH, "BuildCo",
                                   [("CFO_HIRE", 30)], industry="construction")

        from scoring.lead_scoring import run as score_run
        score_run()

        lead_before = conn.execute("SELECT score FROM leads").fetchone()
        assert lead_before is not None, "Lead should exist after scoring"
        score_before = lead_before["score"]

        from scoring.icp_scoring import run as icp_run
        icp_run()

        lead_after = conn.execute("SELECT score, icp_multiplier FROM leads").fetchone()
        assert lead_after["score"] > score_before
        assert lead_after["icp_multiplier"] >= 2.0

    def test_unknown_industry_gets_1x(self):
        from scoring.icp_scoring import _get_industry_multiplier
        assert _get_industry_multiplier(None) == 1.0
        assert _get_industry_multiplier("") == 1.0

    def test_partial_match_works(self):
        """'manufacturing' should partial-match against the industry map."""
        from scoring.icp_scoring import _get_industry_multiplier
        assert _get_industry_multiplier("manufacturing") == 1.5
        assert _get_industry_multiplier("Construction Services") == 2.0


# ===================================================================
# weekly_digest
# ===================================================================

class TestWeeklyDigest:
    def test_generates_html(self, mock_config, conn):
        _seed_account_with_signals(mock_config.DB_PATH, "DigestCorp", [("CFO_HIRE", 30)])

        from scoring.lead_scoring import run as score_run
        score_run()

        # Verify a lead exists
        lead = conn.execute("SELECT * FROM leads").fetchone()
        assert lead is not None, "Lead should exist after scoring"

        from digest.weekly_digest import generate_digest_data, render_html
        data = generate_digest_data()
        assert len(data["top_leads"]) >= 1
        assert data["total_accounts"] >= 1

        html = render_html(data)
        assert "Finance Lead Radar" in html

    def test_all_signal_types_have_narratives(self):
        from config import SIGNAL_WEIGHTS
        from digest.weekly_digest import SIGNAL_NARRATIVES

        for sig_type in SIGNAL_WEIGHTS:
            assert sig_type in SIGNAL_NARRATIVES, \
                f"Signal type '{sig_type}' missing from SIGNAL_NARRATIVES in weekly_digest.py"

    def test_run_falls_back_to_file(self, mock_config):
        _seed_account_with_signals(mock_config.DB_PATH, "FileCorp", [("CFO_HIRE", 30)])

        from scoring.lead_scoring import run as score_run
        score_run()

        import os
        env_overrides = {
            "RESEND_API_KEY": "",
            "SMTP_HOST": "",
            "SMTP_USER": "",
            "SMTP_PASSWORD": "",
        }
        with patch.dict(os.environ, env_overrides):
            from digest.weekly_digest import run
            result = run()

        assert result == 1
        digest_files = list(mock_config.DATA_DIR.glob("digest_*.html"))
        assert len(digest_files) == 1


# ===================================================================
# outreach/sequence_engine
# ===================================================================

class TestOutreachEngine:
    def _setup_lead_with_contact(self, db_path):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            c.execute("INSERT INTO accounts (name, industry) VALUES ('OutreachCo', 'construction')")
            c.execute("INSERT INTO contacts (account_id, full_name, title, email) VALUES (1, 'Jane CFO', 'CFO', 'jane@outreach.com')")
            c.execute("INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (1, 'CFO_HIRE', 30, 'test', '2026-W10')")
            c.execute("INSERT INTO leads (account_id, score, signal_count, status) VALUES (1, 80.0, 1, 'new')")

    def test_creates_outreach_plan(self, mock_config, conn):
        self._setup_lead_with_contact(mock_config.DB_PATH)

        from outreach.sequence_engine import run
        count = run()
        assert count == 1

        outreach = conn.execute("SELECT status, channel, notes FROM outreach").fetchone()
        assert outreach["status"] == "planned"
        assert outreach["channel"] == "email"

        notes = json.loads(outreach["notes"])
        assert "subject" in notes
        assert "body" in notes

    def test_skips_opted_out_contacts(self, mock_config, conn):
        self._setup_lead_with_contact(mock_config.DB_PATH)

        from radar_core.db.database import get_connection
        with get_connection(mock_config.DB_PATH) as c:
            c.execute("INSERT INTO opt_out (email) VALUES ('jane@outreach.com')")

        from outreach.sequence_engine import run
        count = run()
        assert count == 0

    def test_skips_existing_outreach(self, mock_config, conn):
        self._setup_lead_with_contact(mock_config.DB_PATH)

        from outreach.sequence_engine import run
        count1 = run()
        assert count1 == 1

        count2 = run()
        assert count2 == 0  # Already has outreach record

    def test_handles_braces_in_company_name(self, mock_config, conn):
        from radar_core.db.database import get_connection
        with get_connection(mock_config.DB_PATH) as c:
            c.execute("INSERT INTO accounts (name) VALUES ('Weird{{Name}}Corp')")
            c.execute("INSERT INTO contacts (account_id, full_name, title, email) VALUES (1, 'Bob', 'CFO', 'bob@weird.com')")
            c.execute("INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (1, 'CFO_HIRE', 30, 'test', '2026-W10')")
            c.execute("INSERT INTO leads (account_id, score, signal_count, status) VALUES (1, 80.0, 1, 'new')")

        from outreach.sequence_engine import run
        # Should not crash
        count = run()
        assert isinstance(count, int)

    def test_contact_priority(self):
        from outreach.sequence_engine import _contact_priority
        assert _contact_priority("CFO") < _contact_priority("Controller")
        assert _contact_priority("Controller") < _contact_priority("Software Engineer")
        assert _contact_priority(None) == 999


# ===================================================================
# Config consistency checks
# ===================================================================

class TestConfigConsistency:
    def test_signal_weights_match_decay_days(self):
        from config import SIGNAL_WEIGHTS, SIGNAL_DECAY_DAYS
        for sig_type in SIGNAL_WEIGHTS:
            assert sig_type in SIGNAL_DECAY_DAYS, \
                f"Signal '{sig_type}' in SIGNAL_WEIGHTS but not in SIGNAL_DECAY_DAYS"

    def test_decay_days_match_signal_weights(self):
        from config import SIGNAL_WEIGHTS, SIGNAL_DECAY_DAYS
        for sig_type in SIGNAL_DECAY_DAYS:
            assert sig_type in SIGNAL_WEIGHTS, \
                f"Signal '{sig_type}' in SIGNAL_DECAY_DAYS but not in SIGNAL_WEIGHTS"

    def test_trigger_to_signal_maps_to_valid_weights(self):
        from signals.trigger_signals import TRIGGER_TO_SIGNAL
        from config import SIGNAL_WEIGHTS
        for trigger, signal in TRIGGER_TO_SIGNAL.items():
            assert signal in SIGNAL_WEIGHTS, \
                f"Trigger '{trigger}' maps to '{signal}' which is not in SIGNAL_WEIGHTS"
