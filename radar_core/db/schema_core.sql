-- radar_core/db/schema_core.sql -- Shared tables for all radar apps.
-- Applied FIRST, before any app-specific schema.

PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- ===========================================================================
-- Pipeline Runs (observability)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    stage       TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'running'
                CHECK(status IN ('running','success','error')),
    records     INTEGER,
    detail      TEXT,
    started_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pipeline_runs_stage ON pipeline_runs(stage, started_at DESC);
