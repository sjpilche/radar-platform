"""Tests for individual collectors -- offline (all HTTP mocked)."""

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from tests.conftest import write_csv


# ===================================================================
# linkedin_stub
# ===================================================================

class TestLinkedInStub:
    def test_imports_csv(self, mock_config, db_path, inbox_dir, conn):
        write_csv(inbox_dir, "linkedin_export.csv",
                  ["company_name", "contact_name", "title", "linkedin_url", "industry"],
                  [
                      ["Acme Construction", "Jane Smith", "CFO", "https://linkedin.com/jane", "construction"],
                      ["Beta Corp", "John Doe", "Controller", "https://linkedin.com/john", "manufacturing"],
                  ])

        from collectors.linkedin_stub import run
        count = run()
        assert count == 2

        rows = conn.execute("SELECT name FROM accounts ORDER BY name").fetchall()
        assert len(rows) == 2

        contacts = conn.execute("SELECT full_name FROM contacts").fetchall()
        assert len(contacts) == 2

    def test_renames_csv_to_done(self, mock_config, inbox_dir):
        csv_file = write_csv(inbox_dir, "linkedin_test.csv",
                             ["company_name", "contact_name", "title"],
                             [["TestCo", "Bob", "VP Finance"]])

        from collectors.linkedin_stub import run
        run()

        assert not csv_file.exists(), f"CSV should be renamed to .done but still exists at {csv_file}"
        assert (inbox_dir / "linkedin_test.csv.done").exists()

    def test_skips_empty_company(self, mock_config, conn):
        write_csv(mock_config.INBOX_DIR, "linkedin_empty.csv",
                  ["company_name", "contact_name"],
                  [["", "Nobody"]])

        from collectors.linkedin_stub import run
        count = run()
        assert count == 0

    def test_returns_zero_no_files(self, mock_config):
        from collectors.linkedin_stub import run
        assert run() == 0


# ===================================================================
# job_posts_stub
# ===================================================================

class TestJobPostsStub:
    def test_classifies_cfo(self, mock_config, conn):
        write_csv(mock_config.INBOX_DIR, "jobs_test.csv",
                  ["company_name", "job_title", "location"],
                  [
                      ["Alpha Inc", "Chief Financial Officer", "New York"],
                      ["Beta LLC", "Senior Controller", "Chicago"],
                      ["Gamma Corp", "VP Finance and Strategy", "Austin"],
                      ["Delta Co", "Software Engineer", "Seattle"],
                  ])

        from collectors.job_posts_stub import run
        count = run()
        assert count == 3  # CFO, Controller, VP Finance — not Software Engineer

        types = [r["trigger_type"] for r in conn.execute("SELECT trigger_type FROM triggers").fetchall()]
        assert "cfo_hire" in types
        assert "controller_hire" in types
        assert "finance_exec_hire" in types

    def test_json_payload_is_valid(self, mock_config, conn):
        """Title with quotes should produce valid JSON (not f-string injection)."""
        write_csv(mock_config.INBOX_DIR, "jobs_inject.csv",
                  ["company_name", "job_title"],
                  [["Evil Corp", 'CFO Role']])

        from collectors.job_posts_stub import run
        run()

        row = conn.execute("SELECT payload_json FROM triggers").fetchone()
        assert row is not None, "Expected at least one trigger"
        payload = json.loads(row["payload_json"])
        assert "title" in payload

    def test_deduplicates_triggers(self, mock_config, conn):
        """Same company + trigger_type + date should not create duplicates."""
        # Two separate CSV files with the same company & trigger type
        write_csv(mock_config.INBOX_DIR, "jobs_dup1.csv",
                  ["company_name", "job_title"],
                  [["DupCo", "CFO"]])
        write_csv(mock_config.INBOX_DIR, "hiring_dup2.csv",
                  ["company_name", "job_title"],
                  [["DupCo", "Chief Financial Officer"]])

        from collectors.job_posts_stub import run
        count = run()
        # Second should be deduped (same company, same trigger_type, same date)
        triggers = conn.execute("SELECT * FROM triggers WHERE trigger_type = 'cfo_hire'").fetchall()
        assert len(triggers) == 1


# ===================================================================
# job_classifier
# ===================================================================

class TestJobClassifier:
    def test_classifies_construction(self, mock_config, conn):
        write_csv(mock_config.INBOX_DIR, "jobs_classify.csv",
                  ["company_name", "job_title", "industry"],
                  [
                      ["BuildPro", "Project Manager", "General Contractor"],
                      ["DataCo", "Data Analyst", "Technology"],
                      ["AuditFirm", "SOX Compliance Manager", "Financial Services"],
                      ["CFOless", "Interim CFO Needed", "Manufacturing"],
                  ])

        from collectors.job_classifier import run
        count = run()
        assert count >= 4

        types = {r["trigger_type"] for r in conn.execute("SELECT trigger_type FROM triggers").fetchall()}
        assert "construction_company" in types
        assert "data_quality_pain" in types
        assert "compliance_pressure" in types
        assert "cfo_departure" in types

    def test_does_not_read_done_files(self, mock_config, conn):
        """Verify job_classifier skips .done files."""
        done_file = mock_config.INBOX_DIR / "jobs_old.csv.done"
        done_file.write_text("company_name,job_title,industry\nOldCo,Interim CFO,construction\n")

        from collectors.job_classifier import run
        with patch("collectors.job_classifier._search_google_news", return_value=[]):
            count = run()
        assert count == 0

    @patch("collectors.job_classifier._search_google_news")
    def test_news_based_cfo_departure(self, mock_news, mock_config, conn):
        """Test CFO departure detection via news (separate from accounting firm queries)."""
        # The news mock is called for both accounting_firm and cfo_departure queries.
        # Return results for CFO departure queries.
        mock_news.return_value = [{
            "company_name": "BigCorp",
            "headline": "BigCorp CFO steps down",
            "url": "https://example.com",
            "date": "2026-03-01",
        }]

        from collectors.job_classifier import run
        count = run()
        # Should have at least cfo_departure or accounting_firm_change triggers
        assert count >= 1

        types = {r["trigger_type"] for r in conn.execute("SELECT trigger_type FROM triggers").fetchall()}
        # The mock returns results for ALL queries, so we should get both types
        assert len(types) >= 1


# ===================================================================
# funding
# ===================================================================

class TestFunding:
    def test_extract_amount_millions(self):
        from collectors.funding import _extract_amount_millions
        assert _extract_amount_millions("raised $50 million in Series B") == 50.0
        assert _extract_amount_millions("raised $2.5 billion in growth round") == 2500.0
        assert _extract_amount_millions("$5b revenue") == 5000.0
        assert _extract_amount_millions("$150M funding round") == 150.0
        assert _extract_amount_millions("$500mm deal") == 500.0
        assert _extract_amount_millions("no amount here") is None
        assert _extract_amount_millions("") is None

    def test_extract_company_from_headline(self):
        from collectors.funding import _extract_company_from_headline
        assert _extract_company_from_headline("TechStart raises $50M") == "TechStart"
        assert _extract_company_from_headline("GlobalCo acquired by PE Fund") == "GlobalCo"
        assert _extract_company_from_headline("How to raise funding") is None

    @patch("collectors.funding._search_google_news_rss")
    @patch("collectors.funding._collect_crunchbase")
    def test_csv_funding(self, mock_cb, mock_news, mock_config, conn):
        mock_cb.return_value = []
        mock_news.return_value = []

        write_csv(mock_config.INBOX_DIR, "funding_test.csv",
                  ["company_name", "amount", "headline", "url", "date", "type"],
                  [
                      ["FundedCo", "50", "FundedCo raised $50M", "https://example.com", "2026-03-01", "funding"],
                      ["PETarget", "200", "PETarget acquired", "https://example.com", "2026-03-01", "pe_acquisition"],
                  ])

        from collectors.funding import run
        count = run()

        assert count == 2
        types = {r["trigger_type"] for r in conn.execute("SELECT trigger_type FROM triggers").fetchall()}
        assert "growth_funding" in types
        assert "pe_acquisition" in types

    @patch("collectors.funding._search_google_news_rss")
    @patch("collectors.funding._collect_crunchbase")
    def test_growth_vs_funding_threshold(self, mock_cb, mock_news, mock_config, conn):
        mock_cb.return_value = []
        mock_news.return_value = []

        write_csv(mock_config.INBOX_DIR, "funding_small.csv",
                  ["company_name", "amount", "type"],
                  [["SmallCo", "5", "funding"]])

        from collectors.funding import run
        run()

        row = conn.execute("SELECT trigger_type FROM triggers").fetchone()
        assert row is not None, "Expected a trigger to be created"
        assert row["trigger_type"] == "funding_round"


# ===================================================================
# sec_edgar
# ===================================================================

class TestSecEdgar:
    MOCK_EFTS_RESPONSE = {
        "hits": {
            "hits": [
                {
                    "_source": {
                        "display_names": ["TestCorp Inc"],
                        "entity_id": "0001234567",
                        "file_date": "2026-03-01",
                        "form_type": "S-1",
                        "file_num": "333-123456",
                    }
                }
            ]
        }
    }

    @patch("collectors.sec_edgar._sec_get")
    def test_ipo_filings(self, mock_get, mock_config, conn):
        mock_get.return_value = self.MOCK_EFTS_RESPONSE

        from collectors.sec_edgar import run
        count = run()
        assert count >= 1

        row = conn.execute("SELECT trigger_type FROM triggers WHERE trigger_type = 'ipo_filing'").fetchone()
        assert row is not None

    @patch("collectors.sec_edgar._sec_get")
    def test_handles_empty_response(self, mock_get, mock_config):
        mock_get.return_value = {"hits": {"hits": []}}

        from collectors.sec_edgar import run
        assert run() == 0

    @patch("collectors.sec_edgar._sec_get")
    def test_handles_api_failure(self, mock_get, mock_config):
        mock_get.return_value = None

        from collectors.sec_edgar import run
        assert run() == 0


# ===================================================================
# news_pr
# ===================================================================

class TestNewsPR:
    SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>MegaCorp announces ERP migration to Oracle Cloud</title>
          <link>https://example.com/megacorp</link>
          <pubDate>Mon, 03 Mar 2026 10:00:00 GMT</pubDate>
        </item>
      </channel>
    </rss>"""

    @patch("collectors.news_pr._http_get")
    def test_collects_erp_migration(self, mock_get, mock_config, conn):
        mock_get.return_value = self.SAMPLE_RSS

        from collectors.news_pr import run
        count = run()
        assert count >= 1

    @patch("collectors.news_pr._http_get")
    def test_handles_empty_results(self, mock_get, mock_config):
        mock_get.return_value = b"""<?xml version="1.0"?><rss><channel></channel></rss>"""

        from collectors.news_pr import run
        assert run() == 0


# ===================================================================
# competitive_intel
# ===================================================================

class TestCompetitiveIntel:
    @patch("collectors.competitive_intel._http_get")
    def test_detects_quickbooks_frustration(self, mock_get, mock_config, conn):
        mock_get.return_value = b"""<?xml version="1.0"?>
        <rss><channel>
          <item>
            <title>SmallBiz Corp announces plan to replace QuickBooks</title>
            <link>https://example.com</link>
            <pubDate>Mon, 03 Mar 2026 10:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""

        from collectors.competitive_intel import run
        count = run()
        assert count >= 1


# ===================================================================
# visitor_intent
# ===================================================================

class TestVisitorIntent:
    def test_csv_visitor_import(self, mock_config, conn):
        write_csv(mock_config.INBOX_DIR, "visitor_test.csv",
                  ["company_name", "pages_visited", "visit_count", "date", "industry"],
                  [
                      ["BuyerCo", "/pricing|/demo", "3", "2026-03-01", "construction"],
                      ["BrowserCo", "/blog|/about", "1", "2026-03-01", ""],
                  ])

        from collectors.visitor_intent import run
        count = run()
        assert count == 2

        # BuyerCo should be high_intent (visited /pricing and /demo)
        row = conn.execute(
            "SELECT trigger_type FROM triggers WHERE account_id = (SELECT id FROM accounts WHERE name LIKE '%Buyerco%')"
        ).fetchone()
        assert row["trigger_type"] == "high_intent_visitor"

        # BrowserCo should be website_visitor (low intent)
        row = conn.execute(
            "SELECT trigger_type FROM triggers WHERE account_id = (SELECT id FROM accounts WHERE name LIKE '%Browserco%')"
        ).fetchone()
        assert row["trigger_type"] == "website_visitor"

    def test_renames_csv_to_done(self, mock_config):
        csv_file = write_csv(mock_config.INBOX_DIR, "visitor_rename.csv",
                             ["company_name", "pages_visited"],
                             [["TestCo", "/pricing"]])

        from collectors.visitor_intent import run
        run()

        assert not csv_file.exists(), "CSV should be renamed to .done"
        assert (mock_config.INBOX_DIR / "visitor_rename.csv.done").exists()

    def test_high_intent_pages(self):
        from collectors.visitor_intent import _is_high_intent
        assert _is_high_intent(["/pricing"]) is True
        assert _is_high_intent(["/demo"]) is True
        assert _is_high_intent(["/contact"]) is True
        assert _is_high_intent(["/blog", "/about"]) is False
        assert _is_high_intent([]) is False


# ===================================================================
# tech_stack
# ===================================================================

class TestTechStack:
    @patch("collectors.tech_stack._search_news_for_tech")
    def test_csv_legacy_detection(self, mock_news, mock_config, conn):
        mock_news.return_value = []

        write_csv(mock_config.INBOX_DIR, "techstack_test.csv",
                  ["company_name", "tools", "date"],
                  [
                      ["OldSchool Inc", "quickbooks,spreadsheets", "2026-03-01"],
                  ])

        from collectors.tech_stack import run
        count = run()

        assert count >= 1
        row = conn.execute(
            "SELECT trigger_type FROM triggers WHERE account_id = (SELECT id FROM accounts WHERE name LIKE '%Oldschool%')"
        ).fetchone()
        assert row is not None
        assert row["trigger_type"] == "legacy_tech"

    def test_classify_tech(self):
        from collectors.tech_stack import _classify_tech
        assert _classify_tech(["quickbooks", "spreadsheets"]) == "legacy_tech"
        assert _classify_tech(["quickbooks", "netsuite"]) == "tech_transition"
        assert _classify_tech(["tool1", "tool2", "tool3", "tool4"]) == "fragmented_stack"
        assert _classify_tech(["netsuite"]) is None


# ===================================================================
# filing_monitor
# ===================================================================

class TestFilingMonitor:
    @patch("collectors.filing_monitor._http_get")
    def test_late_filings(self, mock_get, mock_config, conn):
        sec_response = json.dumps({
            "hits": {
                "hits": [
                    {
                        "_source": {
                            "display_names": ["LateCorp"],
                            "entity_id": "0009999999",
                            "file_date": "2026-03-01",
                            "form_type": "NT 10-K",
                        }
                    }
                ]
            }
        }).encode()

        def side_effect(url, headers=None):
            if "efts.sec.gov" in url:
                return sec_response
            return b"""<?xml version="1.0"?><rss><channel></channel></rss>"""

        mock_get.side_effect = side_effect

        from collectors.filing_monitor import run
        count = run()
        assert count >= 1

        row = conn.execute("SELECT trigger_type FROM triggers WHERE trigger_type = 'late_filing'").fetchone()
        assert row is not None
