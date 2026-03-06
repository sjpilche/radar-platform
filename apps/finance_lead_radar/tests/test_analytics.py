"""
Tests for the Learning & Signal Optimization Engine:
  - Pilot analysis (funnel, signal conversion, template, persona)
  - Signal optimizer recommendations
  - Signal discovery engine
"""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

_WEEK_BUCKET = f"{date.today().isocalendar()[0]}-{date.today().isocalendar()[1]:02d}"


def _seed_full_pipeline(conn, companies):
    """Seed accounts, leads, signals, contacts, outreach, and pilot_log entries.

    Each company dict should have:
      name, industry, score, signal_types, pain_score,
      contact_title, contact_email,
      pilot: {delivered, replied, reply_type, meeting_booked, channel}
    """
    for co in companies:
        conn.execute(
            "INSERT INTO accounts (name, industry, domain) VALUES (?, ?, ?)",
            (co["name"], co.get("industry", "construction"), f'{co["name"].lower().replace(" ","")}.com'),
        )
        acct_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        notes = json.dumps({
            "data_cleanup_pain_score": co.get("pain_score", 50),
            "cleanup_signals": co.get("signal_types", ["RESTATEMENT"]),
            "qa": {
                "signal_credibility_score": 60,
                "pain_plausibility_score": 60,
                "contact_relevance_score": 60,
                "outreach_sendability_score": 55,
                "review_flags": [],
                "manual_review_status": "send_now",
            },
        })

        conn.execute(
            "INSERT INTO leads (account_id, score, signal_count, status, notes, last_signal_date) "
            "VALUES (?, ?, ?, 'new', ?, ?)",
            (acct_id, co.get("score", 70), len(co.get("signal_types", ["RESTATEMENT"])),
             notes, date.today().isoformat()),
        )
        lead_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        for sig in co.get("signal_types", ["RESTATEMENT"]):
            conn.execute(
                "INSERT OR IGNORE INTO signals (account_id, signal_type, weight, source, week_bucket) "
                "VALUES (?, ?, 35, 'sec_edgar', ?)",
                (acct_id, sig, _WEEK_BUCKET),
            )

        conn.execute(
            "INSERT INTO triggers (account_id, trigger_type, trigger_date, source) "
            "VALUES (?, ?, ?, 'sec_edgar')",
            (acct_id, co.get("signal_types", ["RESTATEMENT"])[0].lower(),
             date.today().isoformat()),
        )

        title = co.get("contact_title", "CFO")
        email = co.get("contact_email", f"contact@{co['name'].lower().replace(' ','')}.com")
        conn.execute(
            "INSERT INTO contacts (account_id, full_name, title, email, confidence) "
            "VALUES (?, ?, ?, ?, 'high')",
            (acct_id, f"Contact at {co['name']}", title, email),
        )
        contact_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        outreach_signal = co.get("signal_types", ["RESTATEMENT"])[0]
        conn.execute(
            "INSERT INTO outreach (contact_id, status, channel, notes) VALUES (?, 'planned', 'email', ?)",
            (contact_id, json.dumps({
                "subject": f"Test subject for {co['name']}",
                "body": "Test body " * 20,
                "signal_type": outreach_signal,
            })),
        )

        pilot = co.get("pilot", {})
        if pilot:
            conn.execute("""
                INSERT INTO pilot_log
                    (lead_id, date_sent, channel, persona_contacted,
                     delivered, replied, reply_type, meeting_booked, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                lead_id, date.today().isoformat(),
                pilot.get("channel", "email"),
                title,
                1 if pilot.get("delivered", True) else 0,
                1 if pilot.get("replied", False) else 0,
                pilot.get("reply_type", "no_response"),
                1 if pilot.get("meeting_booked", False) else 0,
                "",
            ))

    conn.commit()


# ── Funnel tests ─────────────────────────────────────────────────────────

class TestFunnel:
    def test_empty_funnel(self, mock_config, conn):
        from analytics.pilot_analysis import compute_funnel
        funnel = compute_funnel()
        assert funnel["sent"] == 0
        assert funnel["meetings"] == 0
        assert funnel["reply_rate"] == 0.0

    def test_funnel_counts(self, mock_config, conn):
        from analytics.pilot_analysis import compute_funnel
        _seed_full_pipeline(conn, [
            {"name": "Co A", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "pilot": {"delivered": True, "replied": True, "reply_type": "neutral", "meeting_booked": False}},
            {"name": "Co C", "pilot": {"delivered": True, "replied": False, "reply_type": "no_response", "meeting_booked": False}},
            {"name": "Co D", "pilot": {"delivered": False, "replied": False, "reply_type": "bounced", "meeting_booked": False}},
        ])
        funnel = compute_funnel()
        assert funnel["sent"] == 4
        assert funnel["delivered"] == 3
        assert funnel["replied"] == 2
        assert funnel["positive"] == 1
        assert funnel["meetings"] == 1

    def test_funnel_rates(self, mock_config, conn):
        from analytics.pilot_analysis import compute_funnel
        _seed_full_pipeline(conn, [
            {"name": "Co A", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "pilot": {"delivered": True, "replied": False, "reply_type": "no_response"}},
        ])
        funnel = compute_funnel()
        assert funnel["delivery_rate"] == 100.0
        assert funnel["reply_rate"] == 50.0
        assert funnel["meeting_rate"] == 50.0


# ── Signal conversion tests ─────────────────────────────────────────────

class TestSignalConversion:
    def test_conversion_by_signal_empty(self, mock_config, conn):
        from analytics.pilot_analysis import conversion_by_signal
        result = conversion_by_signal()
        assert result == []

    def test_conversion_by_signal_ranks_by_effectiveness(self, mock_config, conn):
        from analytics.pilot_analysis import conversion_by_signal
        _seed_full_pipeline(conn, [
            {"name": "Co A", "signal_types": ["RESTATEMENT"], "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "signal_types": ["ERP_MIGRATION"], "pilot": {"delivered": True, "replied": False, "reply_type": "no_response"}},
        ])
        result = conversion_by_signal()
        assert len(result) >= 1
        # RESTATEMENT should rank higher (has meeting)
        restatement = next((s for s in result if s["signal_type"] == "RESTATEMENT"), None)
        erp = next((s for s in result if s["signal_type"] == "ERP_MIGRATION"), None)
        if restatement and erp:
            assert restatement["effectiveness"] > erp["effectiveness"]

    def test_classify_signals_tiers(self, mock_config, conn):
        from analytics.pilot_analysis import classify_signals
        _seed_full_pipeline(conn, [
            {"name": "Co A", "signal_types": ["RESTATEMENT"], "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "signal_types": ["ERP_MIGRATION"], "pilot": {"delivered": True, "replied": True, "reply_type": "neutral", "meeting_booked": False}},
            {"name": "Co C", "signal_types": ["LATE_FILING"], "pilot": {"delivered": True, "replied": False, "reply_type": "no_response"}},
        ])
        result = classify_signals()
        assert "top_performers" in result
        assert "reply_only" in result
        assert "non_converters" in result
        assert "never_tested" in result

        # RESTATEMENT should be top performer
        top_sigs = [s["signal_type"] for s in result["top_performers"]]
        assert "RESTATEMENT" in top_sigs


# ── Template performance tests ───────────────────────────────────────────

class TestTemplatePerformance:
    def test_template_performance_empty(self, mock_config, conn):
        from analytics.pilot_analysis import outreach_template_performance
        result = outreach_template_performance()
        assert result == []

    def test_template_performance_with_data(self, mock_config, conn):
        from analytics.pilot_analysis import outreach_template_performance
        _seed_full_pipeline(conn, [
            {"name": "Co A", "signal_types": ["RESTATEMENT"], "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "signal_types": ["ERP_MIGRATION"], "pilot": {"delivered": True, "replied": False}},
        ])
        result = outreach_template_performance()
        assert len(result) >= 1
        for t in result:
            assert "template" in t
            assert "reply_rate" in t
            assert "meeting_rate" in t


# ── Persona performance tests ────────────────────────────────────────────

class TestPersonaPerformance:
    def test_persona_empty(self, mock_config, conn):
        from analytics.pilot_analysis import persona_performance
        result = persona_performance()
        assert result == []

    def test_persona_groups_by_title(self, mock_config, conn):
        from analytics.pilot_analysis import persona_performance
        _seed_full_pipeline(conn, [
            {"name": "Co A", "contact_title": "CFO", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "contact_title": "Controller", "pilot": {"delivered": True, "replied": False}},
            {"name": "Co C", "contact_title": "CFO", "pilot": {"delivered": True, "replied": True, "reply_type": "neutral"}},
        ])
        result = persona_performance()
        assert len(result) >= 1
        # CFO should have higher reply rate
        cfo = next((p for p in result if p["persona"] == "CFO"), None)
        assert cfo is not None
        assert cfo["sent"] == 2
        assert cfo["replied"] == 2


# ── Pain bucket tests ────────────────────────────────────────────────────

class TestPainBucket:
    def test_pain_buckets(self, mock_config, conn):
        from analytics.pilot_analysis import conversion_by_pain_bucket
        _seed_full_pipeline(conn, [
            {"name": "Co A", "pain_score": 85, "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Co B", "pain_score": 30, "pilot": {"delivered": True, "replied": False}},
        ])
        result = conversion_by_pain_bucket()
        assert len(result) == 5
        high = next(b for b in result if b["pain_bucket"] == "80-100")
        low = next(b for b in result if b["pain_bucket"] == "20-40")
        assert high["meetings"] == 1
        assert low["meetings"] == 0


# ── Signal optimizer tests ───────────────────────────────────────────────

class TestSignalOptimizer:
    def test_empty_recommendations(self, mock_config, conn):
        from scoring.signal_optimizer import generate_recommendations
        recs = generate_recommendations()
        assert recs["sample_size"] == 0
        assert recs["confidence"] == "low"
        assert recs["weight_changes"] == []

    def test_recommendations_with_data(self, mock_config, conn):
        from scoring.signal_optimizer import generate_recommendations
        # Seed enough data: RESTATEMENT converts, LATE_FILING does not
        companies = []
        for i in range(5):
            companies.append({
                "name": f"Good Co {i}",
                "signal_types": ["RESTATEMENT"],
                "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True},
            })
        for i in range(5):
            companies.append({
                "name": f"Bad Co {i}",
                "signal_types": ["LATE_FILING"],
                "pilot": {"delivered": True, "replied": False, "reply_type": "no_response"},
            })
        _seed_full_pipeline(conn, companies)

        recs = generate_recommendations(min_sample=2)
        assert recs["sample_size"] == 10
        assert recs["confidence"] in ("low", "medium")
        # Should recommend increasing RESTATEMENT and decreasing LATE_FILING
        assert len(recs["weight_changes"]) >= 1

    def test_recommendations_structure(self, mock_config, conn):
        from scoring.signal_optimizer import generate_recommendations
        _seed_full_pipeline(conn, [
            {"name": "Co A", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
        ])
        recs = generate_recommendations()
        assert "weight_changes" in recs
        assert "threshold_changes" in recs
        assert "industry_insights" in recs
        assert "summary" in recs
        assert "confidence" in recs

    def test_format_text(self, mock_config, conn):
        from scoring.signal_optimizer import generate_recommendations, format_recommendations_text
        _seed_full_pipeline(conn, [
            {"name": "Co A", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
        ])
        recs = generate_recommendations()
        text = format_recommendations_text(recs)
        assert "SIGNAL OPTIMIZATION RECOMMENDATIONS" in text
        assert isinstance(text, str)


# ── Signal discovery tests ───────────────────────────────────────────────

class TestSignalDiscovery:
    def test_discovery_no_data(self, mock_config, conn):
        from analytics.signal_discovery import generate_discovery_report
        report = generate_discovery_report()
        assert report["status"] == "insufficient_data"

    def test_discovery_with_converters(self, mock_config, conn):
        from analytics.signal_discovery import generate_discovery_report
        _seed_full_pipeline(conn, [
            {"name": "Convert Co", "signal_types": ["RESTATEMENT", "ERP_MIGRATION"],
             "industry": "construction",
             "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Non Conv", "signal_types": ["LATE_FILING"],
             "industry": "retail",
             "pilot": {"delivered": True, "replied": False, "reply_type": "no_response"}},
        ])
        report = generate_discovery_report()
        assert report["status"] == "ready"
        assert report["converting_accounts"] == 1
        assert report["non_converting_accounts"] == 1
        assert isinstance(report["trigger_patterns"], list)
        assert isinstance(report["title_patterns"], list)
        assert isinstance(report["signal_cooccurrence"], list)
        assert isinstance(report["industry_concentration"], list)

    def test_industry_concentration(self, mock_config, conn):
        from analytics.signal_discovery import discover_industry_concentration
        _seed_full_pipeline(conn, [
            {"name": "Const Co 1", "industry": "construction", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Const Co 2", "industry": "construction", "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Retail Co", "industry": "retail", "pilot": {"delivered": True, "replied": False}},
        ])
        result = discover_industry_concentration()
        if result:
            construction = next((r for r in result if r["industry"] == "construction"), None)
            assert construction is not None
            assert construction["lift"] > 1.0


# ── Combo analysis tests ────────────────────────────────────────────────

class TestComboAnalysis:
    def test_combo_analysis_single_signals(self, mock_config, conn):
        from analytics.pilot_analysis import conversion_by_signal_combo
        _seed_full_pipeline(conn, [
            {"name": "Co A", "signal_types": ["RESTATEMENT"], "pilot": {"delivered": True}},
        ])
        result = conversion_by_signal_combo()
        # Single signal leads produce no combos
        assert result == []

    def test_combo_analysis_multi_signals(self, mock_config, conn):
        from analytics.pilot_analysis import conversion_by_signal_combo
        _seed_full_pipeline(conn, [
            {"name": "Co A", "signal_types": ["RESTATEMENT", "ERP_MIGRATION"],
             "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
        ])
        result = conversion_by_signal_combo()
        assert len(result) >= 1
        assert "RESTATEMENT" in result[0]["combo"]
        assert "ERP_MIGRATION" in result[0]["combo"]


# ── Top converting leads tests ───────────────────────────────────────────

class TestTopConverting:
    def test_top_converting_empty(self, mock_config, conn):
        from analytics.pilot_analysis import top_converting_leads
        result = top_converting_leads()
        assert result == []

    def test_top_converting_returns_meetings(self, mock_config, conn):
        from analytics.pilot_analysis import top_converting_leads
        _seed_full_pipeline(conn, [
            {"name": "Winner Co", "score": 90, "pilot": {"delivered": True, "replied": True, "reply_type": "positive", "meeting_booked": True}},
            {"name": "Loser Co", "score": 80, "pilot": {"delivered": True, "replied": False}},
        ])
        result = top_converting_leads()
        assert len(result) == 1
        assert result[0]["company"] == "Winner Co"
        assert result[0]["meeting_booked"] is True
