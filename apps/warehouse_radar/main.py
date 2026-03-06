"""
apps/warehouse_radar/main.py -- Warehouse Tenant Radar orchestrator.

Usage:
    python apps/warehouse_radar/main.py --seed        Seed sample raw data
    python apps/warehouse_radar/main.py --full-run    Run full pipeline
    python apps/warehouse_radar/main.py               Print current leads
"""

import argparse
import logging
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Path setup: ensure both the app dir (for `radar.*`) and repo root
# (for `radar_core.*`) are importable.
# ---------------------------------------------------------------------------
_APP_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _APP_DIR.parent.parent

for p in [str(_APP_DIR), str(_REPO_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def print_leads() -> None:
    from radar.db.database import get_ranked_leads
    from radar.config import MIN_DISPLAY_SCORE

    leads = get_ranked_leads(min_score=MIN_DISPLAY_SCORE)
    if not leads:
        print("\nNo leads scored yet. Run: python apps/warehouse_radar/main.py --full-run")
        return

    print(f"\n{'#':<4} {'Company':<35} {'Score':>6}  {'Sigs':>4}  {'Status':<14}  Last Signal")
    print("-" * 82)
    for i, lead in enumerate(leads, 1):
        print(
            f"{i:<4} {lead['company_name']:<35} {lead['score']:>6.1f}  "
            f"{lead['signal_count']:>4}  {lead['status']:<14}  "
            f"{lead['last_signal_date'] or '-'}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Doug's Illinois Warehouse World")
    parser.add_argument("--seed",     action="store_true", help="Seed sample raw data and exit")
    parser.add_argument("--full-run", action="store_true", help="Run full pipeline")
    args = parser.parse_args()

    from radar.config import validate_config
    for warning in validate_config():
        logger.warning("CONFIG: %s", warning)

    from radar.db.database import init_db
    init_db()

    if args.seed:
        from radar.db.database import seed_sample_data
        seed_sample_data()
        print("\nSeed complete. Raw data loaded into job_listings and news_mentions.")
        return

    if args.full_run:
        from radar.db.database import start_pipeline_run, finish_pipeline_run

        logger.info("=== Full pipeline run ===")

        stages = [
            ("jsearch_collector",   "radar.collectors.jobs.jsearch_collector",      "run"),
            ("news_collector",      "radar.collectors.news.news_collector",         "run"),
            ("warn_collector",      "radar.collectors.warn.warn_collector",         "run"),
            ("permits_collector",   "radar.collectors.permits.permits_collector",   "run"),
            ("sec_collector",       "radar.collectors.sec.sec_collector",           "run"),
            ("bls_collector",      "radar.collectors.bls.bls_collector",           "run"),
            ("job_processor",       "radar.processors.job_processor",               "run"),
            ("news_processor",      "radar.processors.news_processor",              "run"),
            ("dev_extractor",      "radar.processors.development_extractor",       "run"),
            ("daily_rollup",        "radar.processors.daily_rollup",                "run"),
            ("hiring_signals",      "radar.signals.hiring_signals",                 "run"),
            ("surge_detector",      "radar.signals.surge_detector",                 "run"),
            ("expansion_signals",   "radar.signals.expansion_signals",              "run"),
            ("lease_signals",       "radar.signals.lease_signals",                  "run"),
            ("lease_extractor",    "radar.processors.lease_extractor",              "run"),
            ("lead_scoring",        "radar.scoring.lead_scoring",                   "run"),
            ("lead_intelligence",   "radar.intelligence.lead_intel",                "run"),
        ]

        import importlib
        failed_stages = set()
        upstream = {
            "job_processor":     {"jsearch_collector"},
            "news_processor":    {"news_collector", "warn_collector", "permits_collector", "sec_collector"},
            "daily_rollup":      {"job_processor"},
            "hiring_signals":    {"job_processor"},
            "surge_detector":    {"daily_rollup"},
            "expansion_signals": {"news_processor"},
            "dev_extractor":     {"permits_collector"},
            "lease_extractor":   {"sec_collector"},
            "lead_scoring":      {"hiring_signals", "expansion_signals", "lease_signals", "surge_detector"},
            "lead_intelligence": {"lead_scoring"},
        }
        for stage_name, module_path, func_name in stages:
            deps = upstream.get(stage_name, set())
            if deps & failed_stages:
                logger.warning("  %s SKIPPED: upstream %s failed",
                               stage_name, deps & failed_stages)
                run_id = start_pipeline_run(stage_name)
                finish_pipeline_run(run_id, status="error",
                                    detail=f"Skipped: upstream {deps & failed_stages} failed")
                failed_stages.add(stage_name)
                continue

            run_id = start_pipeline_run(stage_name)
            try:
                mod = importlib.import_module(module_path)
                n = getattr(mod, func_name)()
                n = n if isinstance(n, int) else 0
                finish_pipeline_run(run_id, records=n, status="success")
                logger.info("  %s: %d records", stage_name, n)
            except Exception as exc:
                finish_pipeline_run(run_id, status="error", detail=str(exc)[:500])
                logger.error("  %s FAILED: %s", stage_name, exc)
                failed_stages.add(stage_name)

        logger.info("=== Pipeline complete ===")

    print_leads()


if __name__ == "__main__":
    main()
