# Radar Platform -- Signal-Based Lead Scoring Monorepo

A reusable platform for building signal-based lead generation apps. Detects events from public data sources, converts them into weighted signals, applies exponential decay scoring, and surfaces ranked leads in a Streamlit dashboard.

## Architecture

```
radar-platform/
  radar_core/           <-- Shared, domain-agnostic platform code
    db/                     DB connection, schema init, pipeline tracking
    pipeline/               Stage orchestrator (dependency-aware)
    signals/                Decay scoring, convergence, signal firing
    resolution/             Fuzzy entity matching
    dashboard/              Shared UI components (score bars, pills)
    utils/                  Time, hashing helpers

  apps/
    warehouse_radar/    <-- Industrial real estate lead-gen (fully working)
    finance_lead_radar/ <-- CFO/finance lead-gen (fully working)
```

`radar_core` contains NO domain-specific nouns (no warehouses, leases, submarkets, CFOs). Each app provides its own config, schema, collectors, signal definitions, and dashboard.

---

## Quick Start

### Prerequisites

```bash
pip install -r requirements.txt
```

### Finance Lead Radar (CFO/Finance Services)

**One command (Windows):**
```
start.bat
```

**One command (bash/WSL/Mac):**
```bash
bash start.sh
```

This will:
1. Kill any existing Streamlit on port 8501
2. Restore inbox CSV files for re-processing
3. Run the full 18-stage pipeline
4. Launch the dashboard at http://localhost:8501

**Manual steps:**
```bash
# Drop CSV files into the inbox
# - LinkedIn:  apps/finance_lead_radar/data/inbox/linkedin_*.csv
# - Job posts: apps/finance_lead_radar/data/inbox/jobs_*.csv

# Run the pipeline
python apps/finance_lead_radar/main.py --full-run

# Launch the multi-page dashboard
streamlit run apps/finance_lead_radar/dashboard/Home.py
```

### Warehouse Radar (Industrial Real Estate)

```bash
# Run the 16-stage pipeline
python apps/warehouse_radar/main.py --full-run

# Launch the Streamlit dashboard
streamlit run apps/warehouse_radar/radar/dashboard/Home.py

# Or one-click on Windows
start.bat  (from the apps/warehouse_radar directory)
```

Dashboard opens at **http://localhost:8501**

---

## Finance Lead Radar

A signal-based lead scoring system for CFO and finance services. Monitors SEC filings, news, job postings, and LinkedIn data to identify companies with finance leadership changes, funding events, and compliance signals.

### Pipeline (18 stages)

| Stage | Module | What It Does |
|-------|--------|-------------|
| Job Classifier | `collectors.job_classifier` | Searches Google News for CFO departures, accounting firm changes |
| LinkedIn Import | `collectors.linkedin_stub` | Ingests LinkedIn CSV exports (contacts, titles, emails) |
| Job Posts | `collectors.job_posts_stub` | Ingests finance job posting CSVs |
| SEC EDGAR | `collectors.sec_edgar` | Monitors S-1 (IPO), 10-K/A (restatement), 8-K (auditor change) filings with SPAC/shell filtering |
| News/PR | `collectors.news_pr` | Searches for ERP migrations, expansions, hiring, M&A activity |
| Funding | `collectors.funding` | Tracks funding rounds and PE activity |
| Competitive Intel | `collectors.competitive_intel` | Detects QuickBooks/Sage frustration, ERP evaluations |
| Visitor Intent | `collectors.visitor_intent` | Leadfeeder/CSV-based website visitor tracking |
| Filing Monitor | `collectors.filing_monitor` | Monitors SEC filing activity across multiple form types |
| Tech Stack | `collectors.tech_stack` | Detects financial software stack signals |
| Trigger Signals | `signals.trigger_signals` | Converts triggers into weighted signals |
| Lead Scoring | `scoring.lead_scoring` | Scores leads using exponential decay and signal convergence |
| ICP Scoring | `scoring.icp_scoring` | Applies Ideal Customer Profile multipliers by industry |
| LinkedIn Enrichment | `collectors.linkedin_enrichment` | Extracts contacts from trigger payloads |
| Apollo Enrichment | `collectors.apollo_enrichment` | Enriches firmographics and contacts via Apollo.io API |
| Email Finder | `collectors.email_finder` | Discovers emails via Hunter.io + pattern generation |
| Weekly Digest | `digest.weekly_digest` | Generates HTML digest of top leads |
| Outreach Engine | `outreach.sequence_engine` | Creates personalized outreach plans per channel |

### Dashboard (3 pages)

- **Home / Lead Board** -- Ranked lead table with score bars, tier badges, signal feed, distribution charts, CSV export, sidebar filters (tier, industry, min score), company search, pipeline runner
- **Lead Intelligence** -- Company deep-dive with score breakdown, signal cards with weight bars, contacts with confidence badges, outreach timeline, status pipeline (CRM-lite), raw triggers log
- **Pipeline Admin** -- Individual stage runners, database health (row counts for all tables), signal type breakdown, collector source breakdown, pipeline run history

### Data Flow

```
CSV inbox / APIs --> Collectors --> Triggers --> Signals --> Scoring --> Leads
                                                                        |
                                              Enrichment <-- ICP <------+
                                                  |
                                            Outreach Plans
```

### Key Features

- **SPAC/shell filtering**: SEC EDGAR collector filters blank-check companies via name patterns + SIC codes
- **SIC industry mapping**: Extracts 2-digit SIC codes from EFTS API, maps to broad industry categories
- **Entity normalization**: Strips CIK numbers, ticker symbols, state designators, corporate suffixes
- **ICP multipliers**: Industry-based scoring boost (manufacturing 1.5x, professional services 1.3x, etc.)
- **Email confidence levels**: High (verified), Medium (LinkedIn), Low (pattern-generated)
- **Signal-matched outreach**: Templates personalized to the specific signals detected per lead

---

## Shared Core: `radar_core`

| Module | What It Does |
|--------|-------------|
| `db.database` | SQLite connection manager, schema init, pipeline run tracking, entity name normalization |
| `pipeline.runner` | Runs stages in order with dependency graph, logs results to `pipeline_runs` |
| `signals.scoring` | Exponential half-life decay, convergence multiplier, freshness penalty |
| `signals.base` | Idempotent signal firing (one per entity + type + week) |
| `resolution.entity_resolution` | Fuzzy name matching via rapidfuzz |
| `dashboard.components` | Score bars, tier labels, status pills |

### Adding a New App

1. Create `apps/your_app/` with `config.py`, `db/schema_app.sql`, `main.py`
2. Define your signal types and weights in `config.py`
3. Create collectors that ingest data and create events/triggers
4. Create signal processors that convert events into signals using `radar_core.signals.base.fire_signal()`
5. Create a scorer using `radar_core.signals.scoring` utilities
6. Wire everything into `main.py` using `radar_core.pipeline.runner.run_pipeline()`
7. Each app gets its own SQLite DB at `apps/your_app/data/radar.db`

---

## Database Strategy

- `radar_core/db/schema_core.sql` -- shared tables (pipeline_runs)
- Each app has `db/schema_app.sql` -- app-specific tables
- On startup, apps run core schema first, then app schema
- Each app has its own SQLite file under `apps/<app>/data/`

---

## Project Structure

```
radar-platform/
|-- radar_core/
|   |-- __init__.py
|   |-- db/
|   |   |-- database.py          # Connection helpers, schema init, pipeline tracking, name normalization
|   |   `-- schema_core.sql      # Shared tables (pipeline_runs)
|   |-- pipeline/
|   |   `-- runner.py            # Stage orchestrator with dependency graph
|   |-- signals/
|   |   |-- base.py              # Idempotent signal firing
|   |   `-- scoring.py           # Exponential decay, convergence, freshness
|   |-- resolution/
|   |   `-- entity_resolution.py # Fuzzy entity matching
|   |-- dashboard/
|   |   `-- components.py        # Score bars, tier pills, status badges
|   `-- utils/
|       |-- time.py              # ISO week bucket helper
|       `-- hashing.py           # URL dedup hashing
|
|-- apps/
|   |-- warehouse_radar/
|   |   |-- main.py              # Pipeline entry point
|   |   |-- radar/               # Full warehouse-specific package
|   |   |   |-- config.py        # 19 signal types, IL markets, keywords
|   |   |   |-- db/schema.sql    # 10-layer warehouse schema
|   |   |   |-- collectors/      # 7 collectors (JSearch, News, WARN, SEC, BLS, Permits)
|   |   |   |-- processors/      # 5 processors
|   |   |   |-- signals/         # 4 signal detectors
|   |   |   |-- scoring/         # Warehouse lead scorer
|   |   |   |-- intelligence/    # Narrative generation, SF estimates
|   |   |   |-- dashboard/       # 11-page Streamlit dashboard
|   |   |   |-- analysis/        # Market analysis modules
|   |   |   |-- parsers/         # CSV/PDF parsers
|   |   |   `-- utils/           # Noise filtering, retry
|   |   |-- scripts/             # Standalone scripts, weekly digest
|   |   `-- data/                # SQLite DB (gitignored)
|   |
|   `-- finance_lead_radar/
|       |-- main.py              # 18-stage pipeline orchestrator
|       |-- config.py            # Signal types, weights, ICP multipliers, lead tiers
|       |-- db/schema_app.sql    # Accounts, contacts, triggers, signals, leads, outreach, opt_out
|       |-- collectors/
|       |   |-- linkedin_stub.py       # CSV-based LinkedIn import (contacts + emails)
|       |   |-- job_posts_stub.py      # CSV-based finance job detection
|       |   |-- job_classifier.py      # Google News CFO/accounting firm changes
|       |   |-- sec_edgar.py           # SEC EDGAR S-1/10-K/A/8-K with SPAC filtering + SIC mapping
|       |   |-- news_pr.py             # ERP migrations, expansions, M&A, hiring news
|       |   |-- funding.py             # Funding rounds, PE activity
|       |   |-- competitive_intel.py   # Competitor frustration signals
|       |   |-- visitor_intent.py      # Website visitor tracking
|       |   |-- filing_monitor.py      # SEC filing activity monitor
|       |   |-- tech_stack.py          # Financial software detection
|       |   |-- linkedin_enrichment.py # Contact extraction from triggers
|       |   |-- apollo_enrichment.py   # Apollo.io firmographic + contact enrichment
|       |   `-- email_finder.py        # Hunter.io + email pattern generation
|       |-- signals/
|       |   `-- trigger_signals.py     # Convert triggers -> weighted signals
|       |-- scoring/
|       |   |-- lead_scoring.py        # Exponential decay scoring
|       |   `-- icp_scoring.py         # Industry-based ICP multipliers
|       |-- dashboard/
|       |   |-- Home.py                # Streamlit multipage entry point
|       |   |-- app.py                 # Lead board + shared theme/utilities
|       |   `-- pages/
|       |       |-- 1_Lead_Intelligence.py  # Company deep-dive
|       |       `-- 2_Pipeline_Admin.py     # Stage runners, DB health
|       |-- digest/
|       |   `-- weekly_digest.py       # HTML email digest
|       |-- outreach/
|       |   `-- sequence_engine.py     # Signal-matched outreach planning
|       |-- tests/                     # 73 tests
|       `-- data/                      # SQLite DB + inbox CSVs (gitignored)
|
|-- start.sh                   # One-command launcher (bash/WSL/Mac)
|-- start.bat                  # One-command launcher (Windows)
|-- requirements.txt
|-- .gitignore
|-- .env.example
`-- README.md
```

---

## Tests

```bash
# Finance Lead Radar (73 tests)
python -m pytest apps/finance_lead_radar/tests/ -v

# All tests
python -m pytest
```

---

## Environment Variables (optional)

| Variable | Used By | Purpose |
|----------|---------|---------|
| `APOLLO_API_KEY` | apollo_enrichment | Contact + company enrichment via Apollo.io |
| `HUNTER_API_KEY` | email_finder | Email discovery via Hunter.io |
| `LEADFEEDER_API_KEY` | visitor_intent | Website visitor tracking |
| `RAPIDAPI_KEY` | warehouse_radar collectors | JSearch job API access |
