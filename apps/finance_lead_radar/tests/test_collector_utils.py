"""Tests for collectors/utils.py -- shared collector utilities."""

import sqlite3
from unittest.mock import patch, MagicMock
from pathlib import Path

import pytest
import sys

_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from collectors.utils import (
    extract_company_from_title,
    upsert_account,
    insert_trigger,
    search_google_news,
    http_get,
    truncate,
)


# ---------------------------------------------------------------------------
# extract_company_from_title
# ---------------------------------------------------------------------------

class TestExtractCompany:
    def test_announces_pattern(self):
        assert extract_company_from_title("Acme Corp announces ERP migration") == "Acme Corp"

    def test_raises_pattern(self):
        assert extract_company_from_title("TechStart raises $50M in Series B") == "TechStart"

    def test_acquired_by_pattern(self):
        result = extract_company_from_title("acquired by Global Holdings for $200M")
        assert result == "Global Holdings"

    def test_is_hiring_pattern(self):
        assert extract_company_from_title("DataCo is hiring a new CFO") == "DataCo"

    def test_filters_bad_prefixes(self):
        assert extract_company_from_title("How to migrate your ERP") is None
        assert extract_company_from_title("Why companies need better accounting") is None
        assert extract_company_from_title("The future of finance automation") is None

    def test_filters_short_names(self):
        assert extract_company_from_title("AI announces new product") is None  # "AI" = 2 chars

    def test_empty_input(self):
        assert extract_company_from_title("") is None

    def test_no_pattern_match(self):
        assert extract_company_from_title("random text with no verbs") is None

    def test_strips_quotes(self):
        result = extract_company_from_title('"BigCorp" announces quarterly results')
        assert result == "BigCorp"

    def test_strips_google_news_source_suffix(self):
        result = extract_company_from_title("Acme Corp - Bloomberg announces new CFO")
        # Should extract "Acme Corp" not "Acme Corp - Bloomberg"
        assert result is not None
        assert "Bloomberg" not in result


# ---------------------------------------------------------------------------
# upsert_account
# ---------------------------------------------------------------------------

class TestUpsertAccount:
    def test_creates_account(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            aid = upsert_account(c, "Acme Corporation")
        assert aid > 0

        row = conn.execute("SELECT name FROM accounts WHERE id = ?", (aid,)).fetchone()
        assert row is not None
        assert "acme" in row["name"].lower()

    def test_deduplicates_by_name(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            id1 = upsert_account(c, "Acme Corp")
        with get_connection(db_path) as c:
            id2 = upsert_account(c, "ACME CORP")  # Different case
        # normalize_name should make these the same
        assert id1 == id2

    def test_rejects_short_names(self, db_path):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            assert upsert_account(c, "AB") == 0
            assert upsert_account(c, "") == 0

    def test_sets_industry(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            aid = upsert_account(c, "Builder Bros", industry="construction")
        row = conn.execute("SELECT industry FROM accounts WHERE id = ?", (aid,)).fetchone()
        assert row["industry"] == "construction"

    def test_preserves_industry_on_update(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            upsert_account(c, "Builder Bros", industry="construction")
        with get_connection(db_path) as c:
            aid = upsert_account(c, "Builder Bros", industry=None)
        row = conn.execute("SELECT industry FROM accounts WHERE id = ?", (aid,)).fetchone()
        assert row["industry"] == "construction"


# ---------------------------------------------------------------------------
# insert_trigger
# ---------------------------------------------------------------------------

class TestInsertTrigger:
    def test_inserts_trigger(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            aid = upsert_account(c, "TestCorp")
            result = insert_trigger(c, aid, "cfo_hire", "2026-03-01", {"title": "CFO"}, "test")
        assert result is True
        row = conn.execute("SELECT * FROM triggers WHERE account_id = ?", (aid,)).fetchone()
        assert row["trigger_type"] == "cfo_hire"
        assert row["source"] == "test"

    def test_deduplicates(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            aid = upsert_account(c, "TestCorp")
            insert_trigger(c, aid, "cfo_hire", "2026-03-01", {"title": "CFO"}, "test")
        with get_connection(db_path) as c:
            result = insert_trigger(c, aid, "cfo_hire", "2026-03-01", {"title": "CFO"}, "test")
        assert result is False  # duplicate

    def test_allows_same_type_different_date(self, db_path, conn):
        from radar_core.db.database import get_connection
        with get_connection(db_path) as c:
            aid = upsert_account(c, "TestCorp")
            insert_trigger(c, aid, "cfo_hire", "2026-03-01", {}, "test")
        with get_connection(db_path) as c:
            result = insert_trigger(c, aid, "cfo_hire", "2026-03-02", {}, "test")
        assert result is True


# ---------------------------------------------------------------------------
# truncate
# ---------------------------------------------------------------------------

class TestTruncate:
    def test_short_string(self):
        assert truncate("hello", 500) == "hello"

    def test_long_string(self):
        assert len(truncate("x" * 1000, 500)) == 500


# ---------------------------------------------------------------------------
# http_get with mocking
# ---------------------------------------------------------------------------

class TestHttpGet:
    @patch("collectors.utils.urlopen")
    def test_returns_bytes_on_success(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"hello"
        mock_resp.__enter__ = MagicMock(return_value=mock_resp)
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = http_get("http://example.com/test")
        assert result == b"hello"

    @patch("collectors.utils.urlopen")
    def test_returns_none_on_failure(self, mock_urlopen):
        from urllib.error import URLError
        mock_urlopen.side_effect = URLError("connection refused")

        result = http_get("http://example.com/fail", max_retries=0)
        assert result is None


# ---------------------------------------------------------------------------
# search_google_news with mocked HTTP
# ---------------------------------------------------------------------------

class TestSearchGoogleNews:
    SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Acme Corp announces ERP migration to NetSuite</title>
          <link>https://example.com/acme</link>
          <pubDate>Mon, 03 Mar 2026 10:00:00 GMT</pubDate>
        </item>
        <item>
          <title>How to choose the right ERP system</title>
          <link>https://example.com/guide</link>
          <pubDate>Mon, 03 Mar 2026 09:00:00 GMT</pubDate>
        </item>
        <item>
          <title>BuilderCo implements new accounting system</title>
          <link>https://example.com/builder</link>
          <pubDate>Sun, 02 Mar 2026 08:00:00 GMT</pubDate>
        </item>
      </channel>
    </rss>"""

    @patch("collectors.utils.http_get")
    def test_parses_rss_and_extracts_companies(self, mock_get):
        mock_get.return_value = self.SAMPLE_RSS

        results = search_google_news("test query")

        # Should find Acme Corp and BuilderCo but NOT "How to..."
        companies = [r["company_name"] for r in results]
        assert "Acme Corp" in companies
        assert "BuilderCo" in companies
        assert len(results) == 2  # "How to..." should be filtered

    @patch("collectors.utils.http_get")
    def test_returns_empty_on_failure(self, mock_get):
        mock_get.return_value = None
        assert search_google_news("test") == []

    @patch("collectors.utils.http_get")
    def test_handles_malformed_xml(self, mock_get):
        mock_get.return_value = b"<not valid xml"
        assert search_google_news("test") == []

    @patch("collectors.utils.http_get")
    def test_parses_dates_correctly(self, mock_get):
        mock_get.return_value = self.SAMPLE_RSS
        results = search_google_news("test")
        for r in results:
            assert r["date"]  # Should have a date
            assert len(r["date"]) == 10  # ISO format YYYY-MM-DD
