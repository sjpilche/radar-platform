"""
scripts/cleanup_db.py

One-time (and safe-to-rerun) database cleanup:

  1. Purge test/fictional companies and all their associated data
  2. Merge known duplicate company pairs
     (e.g. "Bobcat" → "Bobcat Company", "Comcast Business" → "Comcast")
  3. Delete noise companies (cities, generic words, universities) that
     slipped through before the noise filter was tightened
  4. Fix "Mondelez International ." trailing-period name

Run:
    python scripts/cleanup_db.py
    python scripts/cleanup_db.py --dry-run    # preview changes, no writes
"""

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

# --path setup ───────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from radar.config import DB_PATH

# --Configuration ─────────────────────────────────────────────────────────────

# Companies to DELETE outright (test data / clearly fictional)
TEST_COMPANIES = {
    "Startup",
    "Manufacturing",
    "Project",
    "Investors",
    "Test Logistics Corp",
    "TestCorp Alpha",
    "TestCorp Beta",
    "TestCorp Gamma",
    "Gateway Logistics Group",
    "Rockford Cold Storage Co.",
    "Prairie State Fulfillment",
    "Midwest Cold Chain Co.",
    "UrbanBox Fulfillment",
    "SteelPath Distribution",
    "Dynamic Manufacturing",        # generic fictional name
    "Partytime-Hdo Operations",     # appears to be test noise
    "Ren Contracting",              # single signal, likely noise
}

# Companies to DELETE because they're cities / noise that slipped through
NOISE_COMPANIES = {
    "Moline",                   # city, not a company
    "Florida Tech",             # university
    "Weta",                     # NZ VFX studio, not an IL warehouse tenant
    # Real-estate brokers / advisors (not warehouse tenants)
    "JLL Capital Markets",
    # PE / investment firms (capital providers, not space users)
    "Advent International",
    "Mapletree Investments",
    "Brennan Investment Group",
}

# Merge pairs: (name_to_drop, name_to_keep)
# All signals, events, and leads from the dropped company are re-assigned
# to the kept company, then the duplicate is removed.
MERGE_PAIRS = [
    ("Bobcat",            "Bobcat Company"),     # same company, keep longer name
    ("Comcast Business",  "Comcast"),            # division → parent entity
    ("Mondelez International .", "Mondelez International"),  # fix trailing period
]

# Tables with company_id FK that need updating during merges
COMPANY_FK_TABLES = [
    "company_events",
    "signals",
    "leads",
]


# --Helpers ──────────────────────────────────────────────────────────────────

def _get_company_id(conn: sqlite3.Connection, name: str) -> int | None:
    row = conn.execute("SELECT id FROM companies WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _delete_company_cascade(conn: sqlite3.Connection, company_id: int, name: str, dry_run: bool) -> None:
    """Delete a company and all its dependent rows."""
    for table in COMPANY_FK_TABLES:
        rows = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE company_id = ?", (company_id,)
        ).fetchone()[0]
        if rows:
            print(f"    ->{table}: {rows} rows to delete")
            if not dry_run:
                conn.execute(f"DELETE FROM {table} WHERE company_id = ?", (company_id,))

    # Also clean up lead_feedback by company name
    fb = conn.execute(
        "SELECT COUNT(*) FROM lead_feedback WHERE company_name = ?", (name,)
    ).fetchone()[0]
    if fb:
        print(f"    ->lead_feedback: {fb} rows to delete")
        if not dry_run:
            conn.execute("DELETE FROM lead_feedback WHERE company_name = ?", (name,))

    if not dry_run:
        conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
    print(f"    ->companies: deleted '{name}' (id={company_id})")


def _merge_company(
    conn: sqlite3.Connection,
    drop_name: str,
    keep_name: str,
    dry_run: bool,
) -> None:
    """Re-point all rows from drop_id to keep_id, then delete drop company."""
    drop_id = _get_company_id(conn, drop_name)
    keep_id = _get_company_id(conn, keep_name)

    if drop_id is None and keep_id is None:
        # Neither exists — maybe drop_name has a trailing period version
        print(f"  SKIP merge '{drop_name}' -> '{keep_name}': neither found")
        return

    if drop_id is None:
        # Might be a name-fix case — just rename in companies table
        existing = conn.execute(
            "SELECT id FROM companies WHERE name = ?", (drop_name,)
        ).fetchone()
        if existing is None:
            print(f"  SKIP merge '{drop_name}' -> '{keep_name}': source not found")
            return

    if keep_id is None:
        # Keep company doesn't exist yet — rename the drop company
        print(f"  RENAME '{drop_name}' -> '{keep_name}'")
        if not dry_run:
            conn.execute(
                "UPDATE companies SET name = ? WHERE id = ?", (keep_name, drop_id)
            )
            # Fix lead_feedback if it references the old name
            conn.execute(
                "UPDATE lead_feedback SET company_name = ? WHERE company_name = ?",
                (keep_name, drop_name),
            )
        return

    if drop_id == keep_id:
        print(f"  SKIP merge '{drop_name}' -> '{keep_name}': same record")
        return

    print(f"  MERGE '{drop_name}' (id={drop_id}) -> '{keep_name}' (id={keep_id})")
    for table in COMPANY_FK_TABLES:
        rows = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE company_id = ?", (drop_id,)
        ).fetchone()[0]
        if rows:
            print(f"    ->{table}: re-pointing {rows} rows")
            if not dry_run:
                if table == "leads":
                    # One lead per company — delete the duplicate
                    conn.execute(
                        "DELETE FROM leads WHERE company_id = ? AND EXISTS "
                        "(SELECT 1 FROM leads WHERE company_id = ?)",
                        (drop_id, keep_id),
                    )
                    conn.execute(
                        "UPDATE leads SET company_id = ? WHERE company_id = ?",
                        (keep_id, drop_id),
                    )
                elif table == "signals":
                    # Unique on (company_id, signal_type, week_bucket) —
                    # delete collisions first, then update the rest
                    conn.execute("""
                        DELETE FROM signals
                        WHERE company_id = ?
                          AND (signal_type, week_bucket) IN (
                              SELECT signal_type, week_bucket FROM signals WHERE company_id = ?
                          )
                    """, (drop_id, keep_id))
                    conn.execute(
                        "UPDATE signals SET company_id = ? WHERE company_id = ?",
                        (keep_id, drop_id),
                    )
                else:
                    conn.execute(
                        f"UPDATE {table} SET company_id = ? WHERE company_id = ?",
                        (keep_id, drop_id),
                    )

    if not dry_run:
        conn.execute("DELETE FROM companies WHERE id = ?", (drop_id,))
        # Fix lead_feedback name reference
        conn.execute(
            "UPDATE lead_feedback SET company_name = ? WHERE company_name = ?",
            (keep_name, drop_name),
        )
    print(f"    ->deleted company record '{drop_name}'")


# --Main ──────────────────────────────────────────────────────────────────────

def run(dry_run: bool = False) -> None:
    label = "[DRY RUN] " if dry_run else ""
    print(f"\n{label}=== Doug's Illinois Warehouse World — DB Cleanup ===")
    print(f"Database: {DB_PATH}\n")

    if not DB_PATH.exists():
        print("ERROR: database not found. Run `python main.py` first.")
        sys.exit(1)

    # Backup before any writes
    if not dry_run:
        backup_path = DB_PATH.with_suffix(
            f".backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        )
        shutil.copy2(DB_PATH, backup_path)
        print(f"Backup saved: {backup_path}\n")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    try:
        # --1. Delete test companies ──────────────────────────────────────────
        print("-- Step 1: Purge test/fictional companies --")
        for name in sorted(TEST_COMPANIES):
            cid = _get_company_id(conn, name)
            if cid is None:
                print(f"  SKIP '{name}': not in DB")
                continue
            print(f"  DELETE '{name}' (id={cid})")
            _delete_company_cascade(conn, cid, name, dry_run)

        print()

        # --2. Delete noise companies ─────────────────────────────────────────
        print("--Step 2: Delete noise companies (cities, universities) --")
        for name in sorted(NOISE_COMPANIES):
            cid = _get_company_id(conn, name)
            if cid is None:
                print(f"  SKIP '{name}': not in DB")
                continue
            print(f"  DELETE '{name}' (id={cid})")
            _delete_company_cascade(conn, cid, name, dry_run)

        print()

        # --3. Merge duplicates ───────────────────────────────────────────────
        print("--Step 3: Merge duplicate companies --")
        for drop_name, keep_name in MERGE_PAIRS:
            _merge_company(conn, drop_name, keep_name, dry_run)

        print()

        if not dry_run:
            conn.commit()
            print("--Changes committed --")

            # Show remaining leads count
            count = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            print(f"Leads remaining: {count}")

            company_count = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            print(f"Companies remaining: {company_count}")
        else:
            print("--DRY RUN complete — no changes written --")

    except Exception as e:
        conn.rollback()
        print(f"\nERROR: {e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clean up the radar database")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing")
    args = parser.parse_args()
    run(dry_run=args.dry_run)
