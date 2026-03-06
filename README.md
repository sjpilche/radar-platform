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
    finance_lead_radar/ <-- CFO/finance lead-gen (scaffold + pipeline)
```

`radar_core` contains NO domain-specific nouns (no warehouses, leases, submarkets, CFOs). Each app provides its own config, schema, collectors, signal definitions, and dashboard.

---

## How to Run

### Prerequisites

```bash
pip install -r requirements.txt
```

### Warehouse Radar (Industrial Real Estate)

```bash
# Run the 16-stage pipeline
python apps/warehouse_radar/main.py --full-run

# Launch the Streamlit dashboard
streamlit run apps/warehouse_radar/radar/dashboard/Home.py

# Seed sample data (first time)
python apps/warehouse_radar/main.py --seed
```

Dashboard opens at **http://localhost:8501**

### Finance Lead Radar (CFO/Finance Services)

```bash
# Drop CSV files into the inbox
# - LinkedIn: apps/finance_lead_radar/data/inbox/linkedin_contacts.csv
# - Job posts: apps/finance_lead_radar/data/inbox/jobs_finance.csv

# Run the pipeline
python apps/finance_lead_radar/main.py --full-run

# Launch the Streamlit dashboard
streamlit run apps/finance_lead_radar/dashboard/app.py
```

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
|   |   |-- database.py          # Connection helpers, schema init, pipeline tracking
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
|       |-- main.py              # Pipeline entry point
|       |-- config.py            # 12 signal types for finance leads
|       |-- db/schema_app.sql    # Accounts, contacts, triggers, signals, leads, outreach, opt_out
|       |-- collectors/
|       |   |-- linkedin_stub.py # CSV-based LinkedIn data ingestion
|       |   `-- job_posts_stub.py# CSV-based finance job detection
|       |-- signals/
|       |   `-- trigger_signals.py # Convert triggers -> signals
|       |-- scoring/
|       |   `-- lead_scoring.py  # Score using radar_core decay utilities
|       |-- dashboard/
|       |   `-- app.py           # Streamlit scaffold
|       `-- data/                # SQLite DB (gitignored)
|
|-- requirements.txt
|-- .gitignore
|-- .env.example
|-- README.md
`-- ARCHITECTURE.md
```
