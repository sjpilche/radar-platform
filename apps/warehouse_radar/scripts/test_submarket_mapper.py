"""
scripts/test_submarket_mapper.py — Submarket address mapping test.

Tests 15+ Chicago-area warehouse addresses against expected submarket results.
Covers all major corridors: I-55, I-80, I-88, I-90, O'Hare, Lake County,
South Suburbs, and edge cases.

Usage:
    python scripts/test_submarket_mapper.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from radar.parsers.submarket_mapper import map_address_to_submarket


# (address, optional_city_hint, expected_submarket)
TEST_CASES = [
    # I-80 Corridor
    ("3500 Channahon Rd, Joliet, IL 60435", None, "I-80 Corridor"),
    ("100 Logistics Blvd, Elwood, IL 60421", None, "I-80 Corridor"),
    ("200 Industrial Pkwy, Minooka, IL 60447", None, "I-80 Corridor"),

    # I-55 Corridor
    ("500 Veterans Pkwy, Romeoville, IL 60446", None, "I-55 Corridor"),
    ("1200 Frontage Rd, Bolingbrook, IL 60440", None, "I-55 Corridor"),

    # Western Kane (Aurora/Elgin area)
    ("700 Commerce Dr, Aurora, IL 60502", None, "Western Kane"),
    ("321 Kirk Rd, North Aurora, IL 60542", None, "Western Kane"),

    # O'Hare
    ("450 Busse Rd, Elk Grove Village, IL 60007", None, "O'Hare"),
    ("100 Supreme Dr, Bensenville, IL 60106", None, "O'Hare"),

    # Western Kane (Elgin)
    ("800 Tollway Dr, Elgin, IL 60123", None, "Western Kane"),

    # Chicago South
    ("999 Torrence Ave, Lansing, IL 60438", None, "Chicago South"),
    ("200 Joe Orr Rd, Chicago Heights, IL 60411", None, "Chicago South"),

    # Lake County
    ("150 Skokie Blvd, Libertyville, IL 60048", None, "Lake County"),

    # City hint override
    ("123 Unknown St", "Joliet", "I-80 Corridor"),
    ("456 Mystery Ave", "Elk Grove Village", "O'Hare"),

    # Out-of-state: Springfield OH matches Springfield IL (known limitation)
    ("742 Evergreen Terrace, Springfield, OH 45501", None, "Springfield"),

    # Truly unknown address -> None
    ("999 Fake Blvd, Topeka, KS 66601", None, None),
]


def run_tests():
    passed = 0
    failed = 0

    for address, city_hint, expected in TEST_CASES:
        result = map_address_to_submarket(address, city=city_hint)
        status = "PASS" if result == expected else "FAIL"

        if status == "FAIL":
            failed += 1
            label = f"  {status}  \"{address}\""
            if city_hint:
                label += f"  (city={city_hint})"
            label += f"  ->got '{result}', expected '{expected}'"
            print(label)
        else:
            passed += 1
            label = f"  {status}  "
            if city_hint:
                label += f"(city={city_hint}) ->"
            else:
                short = address[:45] + "..." if len(address) > 45 else address
                label += f"\"{short}\" ->"
            label += f"{result}"
            print(label)

    return passed, failed


if __name__ == "__main__":
    print("=" * 60)
    print("SUBMARKET MAPPER TEST")
    print("=" * 60)
    print()

    passed, failed = run_tests()

    print()
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    print()

    if failed:
        print("SOME TESTS FAILED")
        sys.exit(1)
    else:
        print("ALL TESTS PASSED")
        sys.exit(0)
