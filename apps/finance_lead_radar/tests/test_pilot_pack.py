"""
Tests for the Manual Outbound Pilot Pack:
  - Manual review status logic
  - Review flags
  - Pilot report generation
  - Outreach realism constraints
  - Pilot tracking persistence
"""

import json
import sqlite3
import sys
from datetime import date, timedelta, datetime
from pathlib import Path

import pytest

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from scoring.lead_qualification import (
    score_signal_credibility,
    score_pain_plausibility,
    score_contact_relevance,
    score_outreach_sendability,
    compute_review_flags,
    compute_review_status,
    generate_pilot_report,
    generate_pilot_csv,
    run as run_qualification,
)
from outreach.sequence_engine import (
    SIGNAL_TEMPLATES,
    _COMBO_SIGNALS,
    _pick_template,
)

_WEEK_BUCKET = f"{date.today().isocalendar()[0]}-{date.today().isocalendar()[1]:02d}"


# ── Review status logic ──────────────────────────────────────────────────

class TestReviewStatus:
    def test_send_now_when_all_scores_high(self):
        status = compute_review_status(60, 60, 60, 55, [])
        assert status == "send_now"

    def test_send_now_requires_sendability_50(self):
        status = compute_review_status(60, 60, 60, 45, [])
        assert status == "review_needed"

    def test_discard_on_zero_credibility(self):
        status = compute_review_status(0, 60, 60, 55, [])
        assert status == "discard"

    def test_discard_on_zero_plausibility(self):
        status = compute_review_status(60, 0, 60, 55, [])
        assert status == "discard"

    def test_discard_on_no_email_flag(self):
        status = compute_review_status(60, 60, 60, 55, ["no_email"])
        assert status == "discard"

    def test_discard_on_wrong_icp_flag(self):
        status = compute_review_status(60, 60, 60, 55, ["likely_wrong_icp"])
        assert status == "discard"

    def test_review_needed_when_score_below_40(self):
        status = compute_review_status(30, 60, 60, 55, [])
        assert status == "review_needed"

    def test_review_needed_on_stale_signal(self):
        status = compute_review_status(60, 60, 60, 55, ["stale_signal"])
        assert status == "review_needed"

    def test_review_needed_on_generic_outreach(self):
        status = compute_review_status(60, 60, 60, 55, ["outreach_too_generic"])
        assert status == "review_needed"

    def test_boundary_all_scores_exactly_40(self):
        status = compute_review_status(40, 40, 40, 50, [])
        assert status == "send_now"


# ── Sub-score calculators ────────────────────────────────────────────────

class TestSubScores:
    def test_credibility_zero_without_signals(self):
        assert score_signal_credibility([], []) == 0

    def test_credibility_high_for_sec_signals(self):
        signals = [{"signal_type": "RESTATEMENT", "weight": 40}]
        score = score_signal_credibility(signals, [])
        assert score >= 20

    def test_credibility_multi_source_bonus(self):
        signals = [{"signal_type": "RESTATEMENT", "weight": 40}]
        triggers_one = [{"source": "sec_edgar"}]
        triggers_multi = [{"source": "sec_edgar"}, {"source": "news_pr"}, {"source": "funding"}]
        s1 = score_signal_credibility(signals, triggers_one)
        s2 = score_signal_credibility(signals, triggers_multi)
        assert s2 > s1

    def test_credibility_penalizes_single_csv_source(self):
        signals = [{"signal_type": "RESTATEMENT", "weight": 40}]
        triggers_csv = [{"source": "job_csv"}]
        triggers_sec = [{"source": "sec_edgar"}]
        s_csv = score_signal_credibility(signals, triggers_csv)
        s_sec = score_signal_credibility(signals, triggers_sec)
        assert s_sec > s_csv

    def test_plausibility_zero_without_pain_or_signals(self):
        assert score_pain_plausibility(0, [], None) == 0

    def test_plausibility_grows_with_pain(self):
        s1 = score_pain_plausibility(20, ["RESTATEMENT"], "construction")
        s2 = score_pain_plausibility(80, ["RESTATEMENT"], "construction")
        assert s2 > s1

    def test_plausibility_industry_bonus(self):
        s1 = score_pain_plausibility(50, ["RESTATEMENT"], "unknown_industry")
        s2 = score_pain_plausibility(50, ["RESTATEMENT"], "construction")
        assert s2 > s1

    def test_contact_relevance_zero_without_contacts(self):
        assert score_contact_relevance([]) == 0

    def test_contact_relevance_senior_finance_highest(self):
        cfo = [{"full_name": "Jane Doe", "title": "CFO", "email": "j@x.com", "confidence": "high"}]
        ceo = [{"full_name": "John Doe", "title": "CEO", "email": "j@x.com", "confidence": "high"}]
        s_cfo = score_contact_relevance(cfo)
        s_ceo = score_contact_relevance(ceo)
        assert s_cfo > s_ceo

    def test_contact_relevance_email_confidence_matters(self):
        high = [{"full_name": "A B", "title": "CFO", "email": "a@b.com", "confidence": "high"}]
        low = [{"full_name": "A B", "title": "CFO", "email": "a@b.com", "confidence": "low"}]
        assert score_contact_relevance(high) > score_contact_relevance(low)

    def test_sendability_zero_without_outreach(self):
        assert score_outreach_sendability(None, None, None, 0) == 0

    def test_sendability_higher_with_specific_template(self):
        specific = {"subject": "Saw the 10-K/A", "body": "x" * 120, "signal_type": "RESTATEMENT"}
        generic = {"subject": "Quick question about data", "body": "x" * 120, "signal_type": "_DEFAULT"}
        s1 = score_outreach_sendability(specific, "a@b.com", "high", 50)
        s2 = score_outreach_sendability(generic, "a@b.com", "high", 50)
        assert s1 > s2

    def test_sendability_penalizes_no_email(self):
        notes = {"subject": "Saw the 10-K/A", "body": "x" * 120, "signal_type": "RESTATEMENT"}
        with_email = score_outreach_sendability(notes, "a@b.com", "high", 50)
        no_email = score_outreach_sendability(notes, None, None, 50)
        assert with_email > no_email


# ── Review flags ─────────────────────────────────────────────────────────

class TestReviewFlags:
    def test_stale_signal_flag(self):
        old_date = (date.today() - timedelta(days=90)).isoformat()
        flags = compute_review_flags([], [], None, 50, ["RESTATEMENT"], "construction", old_date)
        assert "stale_signal" in flags

    def test_no_stale_flag_for_recent(self):
        recent = (date.today() - timedelta(days=10)).isoformat()
        flags = compute_review_flags([], [], None, 50, ["RESTATEMENT"], "construction", recent)
        assert "stale_signal" not in flags

    def test_weak_evidence_no_cleanup_signals(self):
        flags = compute_review_flags([], [], None, 50, [], "construction", None)
        assert "weak_evidence" in flags

    def test_no_senior_finance_contact_flag(self):
        contacts = [{"title": "Marketing Manager"}]
        flags = compute_review_flags([], contacts, None, 50, ["RESTATEMENT"], "construction", None)
        assert "no_senior_finance_contact" in flags

    def test_no_flag_for_cfo(self):
        contacts = [{"title": "Chief Financial Officer"}]
        flags = compute_review_flags([], contacts, None, 50, ["RESTATEMENT"], "construction", None)
        assert "no_senior_finance_contact" not in flags

    def test_no_email_flag(self):
        contacts = [{"title": "CFO"}]
        flags = compute_review_flags([], contacts, None, 50, ["RESTATEMENT"], "construction", None)
        assert "no_email" in flags

    def test_low_confidence_email_flag(self):
        contacts = [{"title": "CFO", "email": "a@b.com", "confidence": "low"}]
        flags = compute_review_flags([], contacts, None, 50, ["RESTATEMENT"], "construction", None)
        assert "low_confidence_email" in flags

    def test_outreach_too_generic_flag(self):
        outreach = {"subject": "Quick question about data", "signal_type": "_DEFAULT"}
        flags = compute_review_flags([], [], outreach, 50, ["RESTATEMENT"], "construction", None)
        assert "outreach_too_generic" in flags

    def test_weak_pain_linkage_flag(self):
        flags = compute_review_flags([], [], None, 5, ["RESTATEMENT"], "construction", None)
        assert "weak_pain_linkage" in flags

    def test_likely_wrong_icp_flag(self):
        flags = compute_review_flags([], [], None, 50, ["RESTATEMENT"], "government", None)
        assert "likely_wrong_icp" in flags

    def test_unknown_industry_flag(self):
        flags = compute_review_flags([], [], None, 50, ["RESTATEMENT"], None, None)
        assert "unknown_industry" in flags


# ── Outreach realism constraints ─────────────────────────────────────────

class TestOutreachRealism:
    def test_all_templates_end_with_best_steve(self):
        for key, tmpl in SIGNAL_TEMPLATES.items():
            body = tmpl["body"].strip()
            assert body.endswith("Steve"), f"Template {key} should end with 'Steve', got: ...{body[-30:]}"
            # Also check variants
            for v in tmpl.get("variants", []):
                vbody = v["body"].strip()
                assert vbody.endswith("Steve"), f"Variant of {key} should end with 'Steve'"

    def test_no_buzzwords_in_templates(self):
        buzzwords = ["synergy", "leverage", "paradigm", "disrupt", "best-in-class",
                     "world-class", "cutting-edge", "game-changing", "holistic"]
        for key, tmpl in SIGNAL_TEMPLATES.items():
            body_lower = tmpl["body"].lower()
            for bw in buzzwords:
                assert bw not in body_lower, f"Buzzword '{bw}' found in template {key}"
            for v in tmpl.get("variants", []):
                vbody_lower = v["body"].lower()
                for bw in buzzwords:
                    assert bw not in vbody_lower, f"Buzzword '{bw}' found in variant of {key}"

    def test_templates_use_placeholders(self):
        for key, tmpl in SIGNAL_TEMPLATES.items():
            body = tmpl["body"]
            assert "{first_name}" in body or "{company}" in body, (
                f"Template {key} missing personalization placeholders"
            )

    def test_templates_are_concise(self):
        for key, tmpl in SIGNAL_TEMPLATES.items():
            word_count = len(tmpl["body"].split())
            assert word_count < 200, f"Template {key} has {word_count} words (should be < 200)"

    def test_variant_selection_deterministic(self):
        """Same company should always get the same variant."""
        signals = [{"signal_type": "RESTATEMENT", "weight": 40}]
        t1 = _pick_template(signals, "Acme Corp")
        t2 = _pick_template(signals, "Acme Corp")
        assert t1["subject"] == t2["subject"]

    def test_variant_selection_varies_by_company(self):
        """Different companies may get different variants (not guaranteed but likely)."""
        signals = [{"signal_type": "RESTATEMENT", "weight": 40}]
        subjects = set()
        for i in range(20):
            t = _pick_template(signals, f"Company_{i}")
            subjects.add(t["subject"])
        # With 2 variants (base + 1), we should see at least 2 different subjects
        assert len(subjects) >= 2, "Variant selection should produce variety across companies"

    def test_combo_templates_take_priority(self):
        signals = [
            {"signal_type": "RESTATEMENT", "weight": 40},
            {"signal_type": "ERP_MIGRATION", "weight": 35},
        ]
        t = _pick_template(signals, "Test Co")
        assert "restatement" in t["subject"].lower() or "erp" in t["subject"].lower()

    def test_default_template_used_for_unknown_signals(self):
        signals = [{"signal_type": "UNKNOWN_SIGNAL_XYZ", "weight": 10}]
        t = _pick_template(signals, "Test Co")
        assert t == SIGNAL_TEMPLATES["_DEFAULT"]


# ── Pilot report generation ──────────────────────────────────────────────

class TestPilotReport:
    def _seed_lead(self, conn, company="Acme Corp", score=80.0, industry="construction",
                   pain_score=60, cleanup_signals=None, qa=None):
        """Insert a full account/lead/signal/contact/outreach chain."""
        if cleanup_signals is None:
            cleanup_signals = ["RESTATEMENT", "ERP_MIGRATION"]
        if qa is None:
            qa = {
                "signal_credibility_score": 60,
                "pain_plausibility_score": 60,
                "contact_relevance_score": 60,
                "outreach_sendability_score": 55,
                "review_flags": [],
                "manual_review_status": "send_now",
            }

        conn.execute(
            "INSERT INTO accounts (name, industry, domain) VALUES (?, ?, ?)",
            (company, industry, f"{company.lower().replace(' ','')}.com"),
        )
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        notes = json.dumps({
            "data_cleanup_pain_score": pain_score,
            "cleanup_signals": cleanup_signals,
            "qa": qa,
        })
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status, notes, last_signal_date) "
            "VALUES (?, ?, 3, 'new', ?, ?)",
            (acct_id, score, notes, date.today().isoformat()),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute(
            "INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (?, 'RESTATEMENT', 40, 'sec_edgar', ?)",
            (acct_id, _WEEK_BUCKET),
        )

        conn.execute(
            "INSERT INTO contacts (account_id, full_name, title, email, confidence) VALUES (?, ?, 'CFO', ?, 'high')",
            (acct_id, f"Jane at {company}", f"jane@{company.lower().replace(' ','')}.com"),
        )
        contact_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute(
            "INSERT INTO outreach (contact_id, status, channel, notes) VALUES (?, 'planned', 'email', ?)",
            (contact_id, json.dumps({"subject": "Test subject", "body": "Test body content here " * 10, "signal_type": "RESTATEMENT"})),
        )

        return lead_id, acct_id

    def test_report_excludes_discards(self, mock_config, conn):
        self._seed_lead(conn, "Good Co", score=80, qa={
            "signal_credibility_score": 60, "pain_plausibility_score": 60,
            "contact_relevance_score": 60, "outreach_sendability_score": 55,
            "review_flags": [], "manual_review_status": "send_now",
        })
        self._seed_lead(conn, "Bad Co", score=90, industry="government", qa={
            "signal_credibility_score": 60, "pain_plausibility_score": 60,
            "contact_relevance_score": 60, "outreach_sendability_score": 55,
            "review_flags": ["likely_wrong_icp"], "manual_review_status": "discard",
        })
        conn.commit()

        report = generate_pilot_report(50)
        companies = [r["company"] for r in report]
        assert "Good Co" in companies
        assert "Bad Co" not in companies

    def test_report_sorts_send_now_first(self, mock_config, conn):
        self._seed_lead(conn, "Review Co", score=90, qa={
            "signal_credibility_score": 30, "pain_plausibility_score": 60,
            "contact_relevance_score": 60, "outreach_sendability_score": 55,
            "review_flags": [], "manual_review_status": "review_needed",
        })
        self._seed_lead(conn, "Send Co", score=70, qa={
            "signal_credibility_score": 60, "pain_plausibility_score": 60,
            "contact_relevance_score": 60, "outreach_sendability_score": 55,
            "review_flags": [], "manual_review_status": "send_now",
        })
        conn.commit()

        report = generate_pilot_report(50)
        assert report[0]["company"] == "Send Co"
        assert report[1]["company"] == "Review Co"

    def test_report_assigns_sequential_ranks(self, mock_config, conn):
        for i in range(5):
            self._seed_lead(conn, f"Company {i}", score=80 - i)
        conn.commit()

        report = generate_pilot_report(50)
        ranks = [r["rank"] for r in report]
        assert ranks == list(range(1, len(report) + 1))

    def test_report_respects_limit(self, mock_config, conn):
        for i in range(10):
            self._seed_lead(conn, f"Company {i}", score=80 - i)
        conn.commit()

        report = generate_pilot_report(3)
        assert len(report) == 3

    def test_csv_export_has_header(self, mock_config, conn):
        self._seed_lead(conn, "CSV Co")
        conn.commit()

        csv_data = generate_pilot_csv(50)
        assert csv_data
        lines = csv_data.strip().split("\n")
        header = lines[0]
        assert "rank" in header
        assert "company" in header
        assert "manual_review_status" in header

    def test_csv_export_empty_when_no_leads(self, mock_config, conn):
        csv_data = generate_pilot_csv(50)
        assert csv_data == ""


# ── Pilot tracking persistence ───────────────────────────────────────────

class TestPilotTracking:
    def test_pilot_log_insert(self, mock_config, conn):
        """Verify pilot_log table exists and accepts inserts."""
        # Seed a lead
        conn.execute("INSERT INTO accounts (name) VALUES ('Test Co')")
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status) VALUES (?, 50, 1, 'new')",
            (acct_id,),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute("""
            INSERT INTO pilot_log (lead_id, date_sent, channel, persona_contacted,
                                   delivered, replied, reply_type, meeting_booked, notes)
            VALUES (?, ?, 'email', 'CFO', 1, 0, 'no_response', 0, 'First touch')
        """, (lead_id, date.today().isoformat()))
        conn.commit()

        row = conn.execute("SELECT * FROM pilot_log WHERE lead_id = ?", (lead_id,)).fetchone()
        assert row is not None
        assert row["channel"] == "email"
        assert row["delivered"] == 1
        assert row["replied"] == 0
        assert row["reply_type"] == "no_response"
        assert row["meeting_booked"] == 0

    def test_pilot_log_channel_constraint(self, mock_config, conn):
        """Invalid channel should be rejected by CHECK constraint."""
        conn.execute("INSERT INTO accounts (name) VALUES ('Test Co')")
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status) VALUES (?, 50, 1, 'new')",
            (acct_id,),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO pilot_log (lead_id, channel) VALUES (?, 'carrier_pigeon')",
                (lead_id,),
            )

    def test_pilot_log_reply_type_constraint(self, mock_config, conn):
        """Invalid reply_type should be rejected."""
        conn.execute("INSERT INTO accounts (name) VALUES ('Test Co')")
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status) VALUES (?, 50, 1, 'new')",
            (acct_id,),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO pilot_log (lead_id, channel, reply_type) VALUES (?, 'email', 'invalid_type')",
                (lead_id,),
            )

    def test_pilot_log_cascade_delete(self, mock_config, conn):
        """Deleting a lead should cascade-delete its pilot_log entries."""
        conn.execute("INSERT INTO accounts (name) VALUES ('Test Co')")
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status) VALUES (?, 50, 1, 'new')",
            (acct_id,),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO pilot_log (lead_id, channel) VALUES (?, 'email')", (lead_id,),
        )
        conn.commit()

        conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
        conn.commit()

        count = conn.execute("SELECT COUNT(*) FROM pilot_log WHERE lead_id = ?", (lead_id,)).fetchone()[0]
        assert count == 0

    def test_multiple_logs_per_lead(self, mock_config, conn):
        """A lead can have multiple pilot log entries (multi-touch tracking)."""
        conn.execute("INSERT INTO accounts (name) VALUES ('Test Co')")
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status) VALUES (?, 50, 1, 'new')",
            (acct_id,),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        for channel in ["email", "linkedin", "phone"]:
            conn.execute(
                "INSERT INTO pilot_log (lead_id, channel, reply_type) VALUES (?, ?, 'no_response')",
                (lead_id, channel),
            )
        conn.commit()

        count = conn.execute("SELECT COUNT(*) FROM pilot_log WHERE lead_id = ?", (lead_id,)).fetchone()[0]
        assert count == 3


# ── Qualification pipeline integration ───────────────────────────────────

class TestQualificationPipeline:
    def test_run_stores_qa_in_notes(self, mock_config, conn):
        """run() should compute QA and store it in leads.notes['qa']."""
        conn.execute("INSERT INTO accounts (name, industry) VALUES ('Pipeline Co', 'construction')")
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status, notes, last_signal_date) "
            "VALUES (?, 60, 2, 'new', ?, ?)",
            (acct_id, json.dumps({"data_cleanup_pain_score": 50, "cleanup_signals": ["RESTATEMENT"]}),
             date.today().isoformat()),
        )
        conn.execute(
            "INSERT INTO signals (account_id, signal_type, weight, source, week_bucket) VALUES (?, 'RESTATEMENT', 40, 'sec_edgar', ?)",
            (acct_id, _WEEK_BUCKET),
        )
        conn.execute(
            "INSERT INTO contacts (account_id, full_name, title, email, confidence) "
            "VALUES (?, 'Jane Doe', 'CFO', 'jane@pipe.com', 'high')",
            (acct_id,),
        )
        conn.commit()

        count = run_qualification()
        assert count == 1

        row = conn.execute("SELECT notes FROM leads WHERE account_id = ?", (acct_id,)).fetchone()
        notes = json.loads(row["notes"])
        qa = notes.get("qa")
        assert qa is not None
        assert "signal_credibility_score" in qa
        assert "manual_review_status" in qa
        assert qa["manual_review_status"] in ("send_now", "review_needed", "discard")
