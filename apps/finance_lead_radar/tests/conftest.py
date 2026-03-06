"""
Shared test fixtures for finance_lead_radar tests.

Key challenge: collectors do `from config import DB_PATH, INBOX_DIR` which copies
values at import time. We must patch the names in EACH collector module, not just
in config. The `mock_config` fixture handles this automatically.
"""

import importlib
import sys
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

# Ensure app and repo root are on sys.path
_APP_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _APP_DIR.parent.parent
for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

# All modules that import DB_PATH / INBOX_DIR / DATA_DIR from config
_MODULES_USING_CONFIG = [
    "collectors.linkedin_stub",
    "collectors.job_posts_stub",
    "collectors.job_classifier",
    "collectors.sec_edgar",
    "collectors.news_pr",
    "collectors.funding",
    "collectors.competitive_intel",
    "collectors.visitor_intent",
    "collectors.filing_monitor",
    "collectors.tech_stack",
    "collectors.linkedin_enrichment",
    "collectors.apollo_enrichment",
    "collectors.email_finder",
    "collectors.utils",
    "signals.trigger_signals",
    "scoring.lead_scoring",
    "scoring.icp_scoring",
    "scoring.data_cleanup_scoring",
    "scoring.lead_qualification",
    "digest.weekly_digest",
    "outreach.sequence_engine",
    "analytics.pilot_analysis",
    "analytics.signal_discovery",
    "scoring.signal_optimizer",
]


@pytest.fixture
def db_path(tmp_path):
    """Create a temporary SQLite database with both core and app schemas applied."""
    db_file = tmp_path / "test_radar.db"

    core_schema = _REPO_ROOT / "radar_core" / "db" / "schema_core.sql"
    app_schema = _APP_DIR / "db" / "schema_app.sql"

    conn = sqlite3.connect(db_file)
    conn.execute("PRAGMA foreign_keys=ON")
    for schema_file in [core_schema, app_schema]:
        conn.executescript(schema_file.read_text(encoding="utf-8"))
    conn.close()

    return db_file


@pytest.fixture
def inbox_dir(tmp_path):
    """Create a temporary inbox directory."""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    return inbox


@pytest.fixture
def mock_config(db_path, inbox_dir):
    """Patch DB_PATH, INBOX_DIR, DATA_DIR in config AND in every module that imports them."""
    import config
    data_dir = db_path.parent

    patches = [
        patch.object(config, "DB_PATH", db_path),
        patch.object(config, "INBOX_DIR", inbox_dir),
        patch.object(config, "DATA_DIR", data_dir),
    ]

    # Also patch in every module that does `from config import DB_PATH`
    for mod_name in _MODULES_USING_CONFIG:
        mod = sys.modules.get(mod_name)
        if mod is None:
            try:
                mod = importlib.import_module(mod_name)
            except ImportError:
                continue

        if hasattr(mod, "DB_PATH"):
            patches.append(patch.object(mod, "DB_PATH", db_path))
        if hasattr(mod, "INBOX_DIR"):
            patches.append(patch.object(mod, "INBOX_DIR", inbox_dir))
        if hasattr(mod, "DATA_DIR"):
            patches.append(patch.object(mod, "DATA_DIR", data_dir))

    for p in patches:
        p.start()
    yield config
    for p in patches:
        p.stop()


@pytest.fixture
def conn(db_path):
    """Get a database connection for assertions."""
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    yield c
    c.close()


def write_csv(inbox_dir: Path, filename: str, headers: list[str], rows: list[list[str]]) -> Path:
    """Helper to write a CSV file into the inbox."""
    csv_file = inbox_dir / filename
    lines = [",".join(headers)]
    for row in rows:
        # Properly quote fields that contain commas or quotes
        quoted = []
        for field in row:
            if ',' in field or '"' in field:
                quoted.append('"' + field.replace('"', '""') + '"')
            else:
                quoted.append(field)
        lines.append(",".join(quoted))
    csv_file.write_text("\n".join(lines), encoding="utf-8")
    return csv_file
