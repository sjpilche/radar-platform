"""
scripts/import_leases.py — CLI for importing lease CSV files with run tracking.

Usage:
    python scripts/import_leases.py --file path/to/leases.csv
    python scripts/import_leases.py --file path/to/leases.csv --source costar
    python scripts/import_leases.py --file path/to/leases.csv --source manual --dry-run
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from radar.db.database import init_db
from radar.parsers.lease_csv_parser import parse_lease_csv, import_lease_csv


def main():
    parser = argparse.ArgumentParser(
        description="Import a lease CSV file into the Radar database with run tracking."
    )
    parser.add_argument(
        "--file", "-f", required=True,
        help="Path to the CSV file to import",
    )
    parser.add_argument(
        "--source", "-s", default="csv_import",
        help="Source tag (default: csv_import). E.g. costar, manual, assessor",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Parse and validate only; do not write to the database",
    )
    args = parser.parse_args()

    csv_path = Path(args.file)
    if not csv_path.exists():
        print(f"ERROR: File not found: {csv_path}")
        sys.exit(1)

    raw = csv_path.read_bytes()
    filename = csv_path.name

    if args.dry_run:
        print(f"DRY RUN: Parsing {filename} (no database writes)")
        print()
        result = parse_lease_csv(raw, source=args.source)

        print(f"Column mapping:")
        for orig, field in result["column_mapping"].items():
            print(f"  {orig} -> {field}")
        print()

        print(f"Valid leases: {len(result['leases'])}")
        for lease in result["leases"][:5]:
            print(f"  {lease['company_name']} | {lease['building_address']} | expires {lease['lease_end']}")
        if len(result["leases"]) > 5:
            print(f"  ... and {len(result['leases']) - 5} more")
        print()

        if result["skipped"]:
            print(f"Skipped rows: {len(result['skipped'])}")
            for s in result["skipped"]:
                print(f"  Row {s['row']}: {s['reason']}")
            print()

        if result["warnings"]:
            print(f"Warnings: {len(result['warnings'])}")
            for w in result["warnings"]:
                print(f"  {w}")
            print()

        print("Dry run complete. Use without --dry-run to import.")
        return

    # Full import
    init_db()
    print(f"Importing {filename} (source={args.source})...")

    result = import_lease_csv(raw, source=args.source, filename=filename)
    parsed = result["parsed"]

    print()
    print(f"Run #{result['run_id']} complete:")
    print(f"  Inserted: {result['inserted']}")
    print(f"  Updated:  {result['updated']}")
    print(f"  Failed:   {result['failed']}")
    print(f"  Skipped:  {len(parsed['skipped'])}")
    print()

    if parsed["warnings"]:
        print("Warnings:")
        for w in parsed["warnings"]:
            print(f"  {w}")
        print()

    if parsed["skipped"]:
        print("Skipped rows:")
        for s in parsed["skipped"]:
            print(f"  Row {s['row']}: {s['reason']}")
        print()

    total_ok = result["inserted"] + result["updated"]
    if total_ok > 0:
        print(f"SUCCESS: {total_ok} leases imported/updated.")
    else:
        print("WARNING: No leases were imported.")
        sys.exit(1)


if __name__ == "__main__":
    main()
