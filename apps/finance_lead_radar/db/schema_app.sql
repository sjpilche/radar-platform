-- apps/finance_lead_radar/db/schema_app.sql
-- Finance Lead Radar -- app-specific tables.
-- Applied AFTER radar_core/db/schema_core.sql.

PRAGMA foreign_keys=ON;

-- ===========================================================================
-- Accounts (company-level targets)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    domain      TEXT,
    industry    TEXT,
    size_band   TEXT    CHECK(size_band IN ('smb','mid_market','enterprise','unknown')),
    hq_city     TEXT,
    hq_state    TEXT,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_accounts_name     ON accounts(name);
CREATE INDEX IF NOT EXISTS idx_accounts_industry ON accounts(industry);

-- ===========================================================================
-- Contacts (people at target accounts)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS contacts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    full_name   TEXT    NOT NULL,
    title       TEXT,
    email       TEXT,
    linkedin_url TEXT,
    source      TEXT    NOT NULL DEFAULT 'manual',
    confidence  TEXT    DEFAULT 'medium'
                CHECK(confidence IN ('high','medium','low')),
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_contacts_account ON contacts(account_id);

-- ===========================================================================
-- Triggers (raw events / intent signals before processing)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS triggers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id    INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    trigger_type  TEXT    NOT NULL,
    trigger_date  DATE    NOT NULL,
    payload_json  TEXT,
    source        TEXT    NOT NULL,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_triggers_account ON triggers(account_id);
CREATE INDEX IF NOT EXISTS idx_triggers_type    ON triggers(trigger_type, trigger_date);

-- ===========================================================================
-- Signals (materialized scored signals)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS signals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    signal_type     TEXT    NOT NULL,
    weight          INTEGER NOT NULL,
    source          TEXT    NOT NULL,
    week_bucket     TEXT    NOT NULL,
    detail          TEXT,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(account_id, signal_type, week_bucket)
);

CREATE INDEX IF NOT EXISTS idx_signals_account ON signals(account_id);
CREATE INDEX IF NOT EXISTS idx_signals_type    ON signals(signal_type);

-- ===========================================================================
-- Leads (scored output)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS leads (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    score           REAL    NOT NULL DEFAULT 0.0,
    signal_count    INTEGER NOT NULL DEFAULT 0,
    last_signal_date DATE,
    intent_summary  TEXT,
    icp_multiplier  REAL    DEFAULT 1.0,
    confidence_tier TEXT    CHECK(confidence_tier IN ('confirmed','strong','emerging','speculative')),
    status          TEXT    NOT NULL DEFAULT 'new'
                    CHECK(status IN ('new','contacted','qualified','disqualified','signed','not_a_fit')),
    notes           TEXT,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_leads_score ON leads(score DESC);

-- ===========================================================================
-- Outreach (workflow tracking)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS outreach (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    status      TEXT    NOT NULL DEFAULT 'planned'
                CHECK(status IN ('planned','sent','replied','meeting','closed','no_response')),
    channel     TEXT    DEFAULT 'email'
                CHECK(channel IN ('email','phone','linkedin','in_person')),
    last_touch  TIMESTAMP,
    notes       TEXT,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_outreach_contact ON outreach(contact_id);

-- ===========================================================================
-- Opt-out (compliance)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS opt_out (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    email       TEXT    NOT NULL UNIQUE,
    reason      TEXT,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_opt_out_email ON opt_out(email);

-- ===========================================================================
-- Pilot log (manual outbound pilot tracking)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS pilot_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id         INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    contact_id      INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    date_sent       DATE,
    channel         TEXT    DEFAULT 'email'
                    CHECK(channel IN ('email','phone','linkedin','in_person')),
    persona_contacted TEXT,
    delivered       INTEGER DEFAULT 0 CHECK(delivered IN (0,1)),
    replied         INTEGER DEFAULT 0 CHECK(replied IN (0,1)),
    reply_type      TEXT    CHECK(reply_type IN (
                        'positive','neutral','negative','wrong_person','bounced','no_response'
                    )),
    meeting_booked  INTEGER DEFAULT 0 CHECK(meeting_booked IN (0,1)),
    notes           TEXT,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pilot_log_lead ON pilot_log(lead_id);
