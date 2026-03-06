# Radar Platform -- Architecture

## Design Principles

1. **Signals First** -- Everything revolves around weighted, time-decaying signals, not raw data.
2. **Strict Layer Separation** -- Collectors -> Events -> Signals -> Scoring -> Intelligence -> Dashboard.
3. **Domain Agnostic Core** -- `radar_core` has no industry-specific nouns. Each app supplies its own vocabulary.
4. **Each App is Self-Contained** -- Own config, schema, collectors, signals, scorer, dashboard, and database.
5. **Shared Utilities, Not Shared State** -- Apps share code (scoring math, pipeline runner) but never share databases.

## Scoring Model (radar_core)

### Exponential Half-Life Decay
```
decay_factor = exp(-ln(2) * days_old / half_life)
half_life = decay_window / 2
minimum = DECAY_FLOOR (default 0.1)
```

### Convergence Multiplier
Rewards entities with diverse signal types:
```
convergence = min(MAX, 1.0 + STEP * (distinct_types - 1))
```

### Freshness Penalty
Stale leads (no signal in N days) get a score reduction.

### Final Score
```
score = SUM(weight * decay) * convergence * freshness
```

## Pipeline Runner (radar_core)

The `run_pipeline()` function executes stages in order with:
- Dependency graph (skip downstream if upstream fails)
- Per-stage timing and result recording in `pipeline_runs` table
- Dynamic module import by dotted path

## Database Strategy

Each app initializes its DB by applying schema files in order:
1. `radar_core/db/schema_core.sql` -- pipeline_runs (shared)
2. `apps/<app>/db/schema_app.sql` -- app-specific tables

This ensures core tables exist before app tables that may reference them.

## Import Strategy

Each app's entry points (`main.py`, dashboard `app.py`, `Home.py`) add two paths to `sys.path`:
1. The app directory -- for app-local imports (`radar.*` for warehouse, `config.*` for finance)
2. The repo root -- for `radar_core.*` imports

This keeps all `import radar.*` statements working for the warehouse app without modification.
