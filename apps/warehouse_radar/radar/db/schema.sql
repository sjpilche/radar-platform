-- Warehouse Tenant Radar — SQLite Schema
-- 5-layer architecture: companies → raw → processed → signals → leads
--
-- Apply with:  sqlite3 data/radar.db < radar/db/schema.sql
-- Or via Python: database.init_db()

PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- ===========================================================================
-- LAYER 0: Companies
-- ===========================================================================

CREATE TABLE IF NOT EXISTS companies (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT    NOT NULL UNIQUE,
    industry     TEXT,
    hq_city      TEXT,
    website      TEXT,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_companies_name ON companies(name);

-- ===========================================================================
-- LAYER 1: Raw Data Tables
-- ===========================================================================

CREATE TABLE IF NOT EXISTS job_listings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT    NOT NULL,       -- raw string, not yet resolved to company_id
    job_title    TEXT    NOT NULL,
    location     TEXT,
    source       TEXT    NOT NULL,       -- 'indeed', 'linkedin', etc.
    url          TEXT    UNIQUE,         -- dedup key
    date_posted  DATE,
    collected_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed    BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_job_listings_company  ON job_listings(company_name);
CREATE INDEX IF NOT EXISTS idx_job_listings_processed ON job_listings(processed);

-- Daily rollups for surge detection (velocity/acceleration curves)
CREATE TABLE IF NOT EXISTS job_posting_daily (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    post_date   DATE    NOT NULL,
    count       INTEGER NOT NULL DEFAULT 0,
    wh_count    INTEGER NOT NULL DEFAULT 0,
    mgr_count   INTEGER NOT NULL DEFAULT 0,
    exec_count  INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(company_id, post_date)
);

CREATE INDEX IF NOT EXISTS idx_jpd_company_date ON job_posting_daily(company_id, post_date DESC);
CREATE INDEX IF NOT EXISTS idx_jpd_date         ON job_posting_daily(post_date DESC);

CREATE TABLE IF NOT EXISTS news_mentions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name   TEXT    NOT NULL,     -- raw string
    headline       TEXT    NOT NULL,
    source         TEXT    NOT NULL,     -- 'google_news', 'techcrunch', etc.
    url            TEXT    UNIQUE,       -- dedup key
    published_date DATE,
    collected_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed      BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_news_mentions_company   ON news_mentions(company_name);
CREATE INDEX IF NOT EXISTS idx_news_mentions_processed ON news_mentions(processed);

-- ===========================================================================
-- LAYER 2: Processed / Normalized Events
-- ===========================================================================

CREATE TABLE IF NOT EXISTS company_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    event_type  TEXT    NOT NULL,
    -- event types: warehouse_hire, logistics_exec_hire, warehouse_manager_hire,
    --              expansion_announced, funding_raised, market_entry, lease_expiry
    source_table TEXT   NOT NULL,        -- 'job_listings' or 'news_mentions'
    source_id    INTEGER NOT NULL,       -- FK into the source table
    occurred_at  DATE   NOT NULL,
    detail       TEXT,                   -- extracted snippet / summary
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_events_company    ON company_events(company_id);
CREATE INDEX IF NOT EXISTS idx_events_type_date  ON company_events(event_type, occurred_at);

-- ===========================================================================
-- LAYER 3: Signals
-- ===========================================================================

CREATE TABLE IF NOT EXISTS signals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    signal_type TEXT    NOT NULL,
    -- signal types: HIRING_SPIKE, LOGISTICS_EXECUTIVE_HIRE, WAREHOUSE_MANAGER_HIRE,
    --               DISTRIBUTION_EXPANSION, NEW_MARKET_ENTRY, MANUFACTURING_CAPACITY_INCREASE,
    --               FUNDING_ROUND, GROWTH_FUNDING, LEASE_EXPIRY_KNOWN, CURRENT_LOCATION_CONSTRAINTS
    weight      INTEGER NOT NULL,        -- raw weight from config (before decay)
    source      TEXT    NOT NULL,        -- which collector/processor created this
    week_bucket TEXT    NOT NULL,        -- ISO week: YYYY-WW  (dedup window)
    detail      TEXT,                    -- human-readable summary
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(company_id, signal_type, week_bucket)  -- one signal per type per week per company
);

CREATE INDEX IF NOT EXISTS idx_signals_company   ON signals(company_id);
CREATE INDEX IF NOT EXISTS idx_signals_type      ON signals(signal_type);
CREATE INDEX IF NOT EXISTS idx_signals_created   ON signals(created_at DESC);

-- ===========================================================================
-- LAYER 4: Leads (scored output)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS leads (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id       INTEGER NOT NULL UNIQUE REFERENCES companies(id) ON DELETE CASCADE,
    score            REAL    NOT NULL DEFAULT 0.0,
    signal_count     INTEGER NOT NULL DEFAULT 0,
    last_signal_date DATE,
    estimated_sf     INTEGER,           -- estimated square footage needed
    timeline         TEXT,              -- '0-3 months', '3-6 months', '6-12 months'
    target_submarket TEXT,              -- e.g. "I-55 Corridor"
    market_region    TEXT,              -- e.g. "Chicago Metro", "Rockford", "Metro East"
    intelligence_summary TEXT,          -- 2-3 sentence broker narrative
    talking_points   TEXT,              -- JSON array of 3 broker talking points
    confidence_tier  TEXT               -- 'confirmed', 'strong', 'emerging', 'speculative'
                     CHECK(confidence_tier IN ('confirmed','strong','emerging','speculative')),
    status           TEXT    NOT NULL DEFAULT 'new'
                     CHECK(status IN ('new','contacted','qualified','disqualified')),
    notes            TEXT,
    created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_leads_score ON leads(score DESC);

-- ===========================================================================
-- LAYER 5: Market Intelligence
-- ===========================================================================

CREATE TABLE IF NOT EXISTS market_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    quarter      TEXT    NOT NULL,           -- e.g. '2025-Q4', '2026-Q1'
    publisher    TEXT    NOT NULL DEFAULT 'Cushman & Wakefield',
    report_date  DATE,
    source_file  TEXT,
    uploaded_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(quarter, publisher)
);

CREATE INDEX IF NOT EXISTS idx_market_reports_quarter ON market_reports(quarter);

CREATE TABLE IF NOT EXISTS submarket_metrics (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id              INTEGER NOT NULL REFERENCES market_reports(id) ON DELETE CASCADE,
    submarket              TEXT    NOT NULL,     -- 'OVERALL', 'O''Hare', 'I-55 Corridor', etc.
    market_region          TEXT,                 -- 'Chicago Metro', 'Rockford', etc.
    total_inventory_msf    REAL,
    vacancy_rate_pct       REAL,
    direct_vacancy_pct     REAL,
    net_absorption_msf     REAL,
    asking_rent_psf        REAL,
    under_construction_msf REAL,
    deliveries_msf         REAL,
    rent_growth_yoy_pct    REAL,
    created_at             TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(report_id, submarket)
);

CREATE INDEX IF NOT EXISTS idx_submarket_metrics_report ON submarket_metrics(report_id);
CREATE INDEX IF NOT EXISTS idx_submarket_metrics_submarket ON submarket_metrics(submarket);

-- ===========================================================================
-- LAYER 6: Lease Expirations (Lease Radar)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS lease_expirations (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id       INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    building_name    TEXT,
    building_address TEXT    NOT NULL,
    square_feet      INTEGER,            -- total building SF
    leased_sf        INTEGER,            -- tenant's leased portion (may differ from building SF)
    submarket        TEXT,
    lease_start      DATE,
    lease_end        DATE    NOT NULL,    -- the money field
    landlord         TEXT,
    source           TEXT    NOT NULL DEFAULT 'manual',
                     -- 'costar', 'manual', 'sec_filing', 'assessor', 'csv_import'
    confidence       TEXT    DEFAULT 'medium'
                     CHECK(confidence IN ('high','medium','low')),
    notes            TEXT,
    created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(company_id, building_address)
);

CREATE INDEX IF NOT EXISTS idx_lease_exp_company   ON lease_expirations(company_id);
CREATE INDEX IF NOT EXISTS idx_lease_exp_end       ON lease_expirations(lease_end);
CREATE INDEX IF NOT EXISTS idx_lease_exp_submarket ON lease_expirations(submarket);

CREATE TABLE IF NOT EXISTS lease_audit_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    lease_id       INTEGER REFERENCES lease_expirations(id) ON DELETE SET NULL,
    company_id     INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    action         TEXT    NOT NULL
                   CHECK(action IN ('created','updated','deleted','signal_fired','signal_removed','csv_import')),
    field_changed  TEXT,                -- NULL for create/delete/signal; column name for updates
    old_value      TEXT,
    new_value      TEXT,
    actor          TEXT    NOT NULL DEFAULT 'system',
                   -- 'system', 'csv_import', 'manual', 'pipeline'
    created_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_lease_audit_lease   ON lease_audit_log(lease_id);
CREATE INDEX IF NOT EXISTS idx_lease_audit_company ON lease_audit_log(company_id);
CREATE INDEX IF NOT EXISTS idx_lease_audit_created ON lease_audit_log(created_at DESC);

-- ===========================================================================
-- LAYER 6b: Lease Import Tracking
-- ===========================================================================

CREATE TABLE IF NOT EXISTS lease_import_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    filename      TEXT,
    source        TEXT    NOT NULL DEFAULT 'csv_import',
    rows_total    INTEGER NOT NULL DEFAULT 0,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    rows_updated  INTEGER NOT NULL DEFAULT 0,
    rows_failed   INTEGER NOT NULL DEFAULT 0,
    started_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at   TIMESTAMP,
    notes         TEXT
);

CREATE INDEX IF NOT EXISTS idx_import_runs_started ON lease_import_runs(started_at DESC);

CREATE TABLE IF NOT EXISTS lease_import_errors (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        INTEGER NOT NULL REFERENCES lease_import_runs(id) ON DELETE CASCADE,
    row_number    INTEGER NOT NULL,
    raw_row_json  TEXT,              -- full row as JSON for debugging
    error_message TEXT    NOT NULL,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_import_errors_run ON lease_import_errors(run_id);

-- ===========================================================================
-- LAYER 7: Industrial Developments (supply pipeline)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS developments (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    project_name      TEXT    NOT NULL,          -- "Elwood Logistics Park Phase II"
    developer         TEXT,                       -- "Hillwood", "CenterPoint", etc.
    municipality      TEXT,                       -- "Elwood", "Bolingbrook", "Romeoville"
    address           TEXT,
    submarket         TEXT,                       -- "I-80 Corridor", "I-55 Corridor", etc.
    market_region     TEXT,                       -- "Chicago Metro", "Rockford", etc.
    square_feet       INTEGER,                    -- total SF being developed
    building_type     TEXT    DEFAULT 'spec'
                      CHECK(building_type IN ('spec','build_to_suit','expansion','redevelopment')),
    status            TEXT    NOT NULL DEFAULT 'filed'
                      CHECK(status IN ('rumored','filed','approved','under_construction','delivered','cancelled')),
    expected_delivery DATE,                       -- target completion date
    actual_delivery   DATE,                       -- when actually delivered
    permit_number     TEXT,
    zoning_case       TEXT,                       -- zoning board case number
    stories           INTEGER DEFAULT 1,
    clear_height_ft   INTEGER,                    -- warehouse clear height (32, 36, 40 ft)
    dock_doors        INTEGER,
    trailer_parking   INTEGER,
    source            TEXT    NOT NULL DEFAULT 'manual',
                      -- 'permit_feed', 'manual', 'news', 'csv_import', 'zoning_board'
    source_url        TEXT,
    notes             TEXT,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(municipality, address)
);

CREATE INDEX IF NOT EXISTS idx_dev_status    ON developments(status);
CREATE INDEX IF NOT EXISTS idx_dev_submarket ON developments(submarket);
CREATE INDEX IF NOT EXISTS idx_dev_delivery  ON developments(expected_delivery);
CREATE INDEX IF NOT EXISTS idx_dev_developer ON developments(developer);

-- ===========================================================================
-- LAYER 8: Lead Score History (delta tracking)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS lead_score_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    score       REAL    NOT NULL,
    signal_count INTEGER NOT NULL DEFAULT 0,
    snapshot_date DATE  NOT NULL DEFAULT (DATE('now')),

    UNIQUE(company_id, snapshot_date)
);

CREATE INDEX IF NOT EXISTS idx_score_history_company ON lead_score_history(company_id, snapshot_date DESC);

-- ===========================================================================
-- LAYER 9: Pipeline Runs (observability)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    stage       TEXT    NOT NULL,    -- 'indeed_collector', 'news_collector', 'job_processor', etc.
    status      TEXT    NOT NULL DEFAULT 'running'
                CHECK(status IN ('running','success','error')),
    records     INTEGER,             -- rows created/processed
    detail      TEXT,                -- error message or summary
    started_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pipeline_runs_stage ON pipeline_runs(stage, started_at DESC);

-- ===========================================================================
-- LAYER 10: CRM-Lite (contacts, activities, follow-ups)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS contacts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id   INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name         TEXT    NOT NULL,
    title        TEXT,                    -- 'VP Logistics', 'Facilities Manager'
    phone        TEXT,
    email        TEXT,
    is_primary   BOOLEAN NOT NULL DEFAULT FALSE,
    notes        TEXT,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company_id);

CREATE TABLE IF NOT EXISTS activities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id   INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    contact_id   INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    activity_type TEXT   NOT NULL
                  CHECK(activity_type IN ('call','email','meeting','tour','note','proposal')),
    subject      TEXT    NOT NULL,        -- short summary
    detail       TEXT,                    -- full notes
    outcome      TEXT,                    -- 'interested', 'not_ready', 'no_answer', 'left_vm', etc.
    activity_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_activities_company ON activities(company_id);
CREATE INDEX IF NOT EXISTS idx_activities_date    ON activities(activity_date DESC);

CREATE TABLE IF NOT EXISTS follow_ups (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id   INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    contact_id   INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    due_date     DATE    NOT NULL,
    action       TEXT    NOT NULL,        -- 'call back', 'send proposal', 'schedule tour'
    priority     TEXT    NOT NULL DEFAULT 'normal'
                  CHECK(priority IN ('high','normal','low')),
    completed    BOOLEAN NOT NULL DEFAULT FALSE,
    completed_at TIMESTAMP,
    notes        TEXT,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_follow_ups_company ON follow_ups(company_id);
CREATE INDEX IF NOT EXISTS idx_follow_ups_due     ON follow_ups(due_date, completed);
