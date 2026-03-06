"""
radar_core/pipeline/runner.py -- Domain-agnostic pipeline stage orchestrator.

Runs a list of (stage_name, module_path, function_name) stages in order,
respecting a dependency graph and recording results to pipeline_runs.
"""

import importlib
import logging
from pathlib import Path

from radar_core.db.database import start_pipeline_run, finish_pipeline_run

logger = logging.getLogger(__name__)

# Type alias for a stage definition
StageDef = tuple[str, str, str]  # (stage_name, module_path, function_name)


def run_pipeline(
    db_path: Path,
    stages: list[StageDef],
    upstream: dict[str, set[str]] | None = None,
) -> dict[str, str]:
    """Execute pipeline stages in order, tracking success/failure.

    Args:
        db_path: Path to the SQLite database.
        stages: Ordered list of (stage_name, module_path, func_name).
        upstream: Optional dependency graph {stage: {required_stages}}.

    Returns:
        Dict of {stage_name: "success" | "error" | "skipped"}.
    """
    upstream = upstream or {}
    failed_stages: set[str] = set()
    results: dict[str, str] = {}

    for stage_name, module_path, func_name in stages:
        # Skip if any upstream stage failed
        deps = upstream.get(stage_name, set())
        if deps & failed_stages:
            logger.warning(
                "  %s SKIPPED: upstream %s failed",
                stage_name, deps & failed_stages,
            )
            run_id = start_pipeline_run(db_path, stage_name)
            finish_pipeline_run(
                db_path, run_id,
                status="error",
                detail=f"Skipped: upstream {deps & failed_stages} failed",
            )
            failed_stages.add(stage_name)
            results[stage_name] = "skipped"
            continue

        run_id = start_pipeline_run(db_path, stage_name)
        try:
            mod = importlib.import_module(module_path)
            n = getattr(mod, func_name)()
            n = n if isinstance(n, int) else 0
            finish_pipeline_run(db_path, run_id, records=n, status="success")
            logger.info("  %s: %d records", stage_name, n)
            results[stage_name] = "success"
        except Exception as exc:
            finish_pipeline_run(
                db_path, run_id, status="error", detail=str(exc)[:500],
            )
            logger.error("  %s FAILED: %s", stage_name, exc)
            failed_stages.add(stage_name)
            results[stage_name] = "error"

    return results
