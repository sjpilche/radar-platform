"""
radar/config.py — Central configuration for the Warehouse Tenant Radar system.

All tuneable constants live here. Do not hardcode these values in other modules.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

ROOT_DIR = Path(__file__).parent.parent
DATA_DIR = ROOT_DIR / "data"
DB_PATH  = DATA_DIR / "radar.db"

# ---------------------------------------------------------------------------
# Illinois Industrial Market Regions & Submarkets
# ---------------------------------------------------------------------------

# Two-tier hierarchy: Region -> Submarkets
# Every submarket belongs to exactly one region.

ILLINOIS_MARKETS: dict[str, list[str]] = {
    "Chicago Metro": [
        "O'Hare",
        "I-55 Corridor",
        "I-80 Corridor",
        "Chicago South",
        "Western Kane",
        "DuPage",
        "Lake County",
    ],
    "Rockford": [
        "Rockford",
    ],
    "Quad Cities IL": [
        "Quad Cities IL",
    ],
    "Peoria": [
        "Peoria",
    ],
    "Bloomington-Normal": [
        "Bloomington-Normal",
    ],
    "Champaign-Urbana": [
        "Champaign-Urbana",
    ],
    "Springfield": [
        "Springfield",
    ],
    "Decatur": [
        "Decatur",
    ],
    "Metro East": [
        "Metro East",
    ],
    "I-39 Corridor": [
        "I-39 Corridor",
    ],
    "Kankakee / I-57": [
        "Kankakee / I-57",
    ],
    "Southern Illinois": [
        "Southern Illinois",
    ],
}

# Flat list of all submarkets (used by dropdowns, validation, etc.)
SUBMARKETS: list[str] = []
for _subs in ILLINOIS_MARKETS.values():
    SUBMARKETS.extend(_subs)

# Flat list of all regions
MARKET_REGIONS: list[str] = list(ILLINOIS_MARKETS.keys())

# Reverse lookup: submarket -> region
SUBMARKET_TO_REGION: dict[str, str] = {}
for _region, _subs in ILLINOIS_MARKETS.items():
    for _sub in _subs:
        SUBMARKET_TO_REGION[_sub] = _region

# Cities -> Submarket mapping (for auto-assignment from HQ city or job location)
CITY_TO_SUBMARKET: dict[str, str] = {
    # Chicago Metro — O'Hare
    "des plaines": "O'Hare", "elk grove village": "O'Hare", "elk grove": "O'Hare",
    "bensenville": "O'Hare", "wood dale": "O'Hare", "itasca": "O'Hare",
    "schaumburg": "O'Hare", "hanover park": "O'Hare",
    # Chicago Metro — I-55 Corridor
    "bolingbrook": "I-55 Corridor", "romeoville": "I-55 Corridor",
    "channahon": "I-55 Corridor", "lockport": "I-55 Corridor",
    # Chicago Metro — I-80 Corridor
    "joliet": "I-80 Corridor", "elwood": "I-80 Corridor",
    "minooka": "I-80 Corridor", "plainfield": "I-80 Corridor",
    "wilmington": "I-80 Corridor",
    # Chicago Metro — Chicago South
    "bedford park": "Chicago South", "hodgkins": "Chicago South",
    "mccook": "Chicago South", "alsip": "Chicago South",
    "markham": "Chicago South", "bridgeview": "Chicago South",
    "matteson": "Chicago South", "mokena": "Chicago South",
    "new lenox": "Chicago South", "frankfort": "Chicago South",
    "monee": "Chicago South", "university park": "Chicago South",
    "lansing": "Chicago South", "chicago heights": "Chicago South",
    "harvey": "Chicago South", "dolton": "Chicago South",
    # Chicago Metro — Western Kane
    "aurora": "Western Kane", "batavia": "Western Kane",
    "geneva": "Western Kane", "north aurora": "Western Kane",
    "sugar grove": "Western Kane", "elgin": "Western Kane",
    "bartlett": "Western Kane", "streamwood": "Western Kane",
    # Chicago Metro — DuPage
    "naperville": "DuPage", "lisle": "DuPage", "carol stream": "DuPage",
    "addison": "DuPage", "west chicago": "DuPage",
    # Chicago Metro — Lake County
    "waukegan": "Lake County", "gurnee": "Lake County",
    "mundelein": "Lake County", "libertyville": "Lake County",
    "vernon hills": "Lake County",
    # Rockford
    "rockford": "Rockford", "belvidere": "Rockford",
    "loves park": "Rockford", "machesney park": "Rockford",
    # Quad Cities IL
    "moline": "Quad Cities IL", "rock island": "Quad Cities IL",
    "east moline": "Quad Cities IL", "milan": "Quad Cities IL",
    # Peoria
    "peoria": "Peoria", "east peoria": "Peoria",
    "morton": "Peoria", "washington": "Peoria",
    # Bloomington-Normal
    "bloomington": "Bloomington-Normal", "normal": "Bloomington-Normal",
    "lexington": "Bloomington-Normal",
    # Champaign-Urbana
    "champaign": "Champaign-Urbana", "urbana": "Champaign-Urbana",
    "rantoul": "Champaign-Urbana", "savoy": "Champaign-Urbana",
    # Springfield
    "springfield": "Springfield", "chatham": "Springfield",
    "sherman": "Springfield", "jacksonville": "Springfield",
    # Decatur
    "decatur": "Decatur", "mt. zion": "Decatur", "forsyth": "Decatur",
    # Metro East (St. Louis IL side)
    "edwardsville": "Metro East", "collinsville": "Metro East",
    "granite city": "Metro East", "east st. louis": "Metro East",
    "pontoon beach": "Metro East", "troy": "Metro East",
    # I-39 Corridor
    "lasalle": "I-39 Corridor", "peru": "I-39 Corridor",
    "ottawa": "I-39 Corridor", "streator": "I-39 Corridor",
    "dekalb": "I-39 Corridor", "rochelle": "I-39 Corridor",
    # Kankakee / I-57
    "kankakee": "Kankakee / I-57", "bradley": "Kankakee / I-57",
    "bourbonnais": "Kankakee / I-57", "manteno": "Kankakee / I-57",
    # Southern Illinois
    "carbondale": "Southern Illinois", "marion": "Southern Illinois",
    "mt. vernon": "Southern Illinois", "effingham": "Southern Illinois",
}

# ---------------------------------------------------------------------------
# Signal weights (must match docs/signals.md)
# ---------------------------------------------------------------------------

LEASE_EXPIRY_WEIGHTS: dict[str, int] = {
    "0-6":  80,   # Critical / Active — imminent move
    "6-12": 60,   # Approaching — decision window
    "12-24": 40,  # Planning — early engagement
}

SIGNAL_WEIGHTS: dict[str, int] = {
    "LEASE_EXPIRY_KNOWN":             80,  # max band; actual weight set dynamically
    "NEW_MARKET_ENTRY":               30,
    "LOGISTICS_EXECUTIVE_HIRE":       25,
    "CURRENT_LOCATION_CONSTRAINTS":   25,
    "PE_BACKED_EXPANSION":            24,
    "HIRING_SURGE":                   22,
    "GROWTH_FUNDING":                 22,
    "HIRING_SPIKE":                   20,
    "DISTRIBUTION_EXPANSION":         20,
    "SUSTAINED_HIRING_RAMP":          18,
    "MANUFACTURING_CAPACITY_INCREASE":18,
    "MULTI_MARKET_EXPANSION":         17,
    "WAREHOUSE_MANAGER_HIRE":         15,
    "FUNDING_ROUND":                  15,
    "FUNDING_ANNOUNCED":              12,
    "WORKFORCE_RESTRUCTURING":        14,  # WARN Act filing — consolidation/relocation signal
    "EXPANSION_PERMIT":               12,  # Building permit for warehouse/distribution work
    "CORPORATE_EXPANSION":            10,  # SEC 8-K filing — public company DC/warehouse announcement
    "INDUSTRY_GROWTH":                 8,  # BLS QCEW — QoQ employment growth in warehouse/logistics sector
}

# Signal decay windows in days (None = no decay)
SIGNAL_DECAY_DAYS: dict[str, int | None] = {
    "LEASE_EXPIRY_KNOWN":             None,
    "NEW_MARKET_ENTRY":               120,
    "LOGISTICS_EXECUTIVE_HIRE":       90,
    "CURRENT_LOCATION_CONSTRAINTS":   60,
    "PE_BACKED_EXPANSION":            120,
    "HIRING_SURGE":                   60,
    "GROWTH_FUNDING":                 120,
    "HIRING_SPIKE":                   45,
    "DISTRIBUTION_EXPANSION":         90,
    "SUSTAINED_HIRING_RAMP":          60,
    "MANUFACTURING_CAPACITY_INCREASE":90,
    "MULTI_MARKET_EXPANSION":         90,
    "WAREHOUSE_MANAGER_HIRE":         60,
    "FUNDING_ROUND":                  120,
    "FUNDING_ANNOUNCED":              120,
    "WORKFORCE_RESTRUCTURING":        90,
    "EXPANSION_PERMIT":               60,
    "CORPORATE_EXPANSION":            90,
    "INDUSTRY_GROWTH":                120,
}

# Minimum decay multiplier (signal never fully dies)
DECAY_FLOOR = 0.1

# ---------------------------------------------------------------------------
# Convergence multiplier — rewards companies with diverse signal types
# C_m = min(MAX, 1.0 + STEP * (distinct_types - 1))
# ---------------------------------------------------------------------------

CONVERGENCE_MAX  = 1.6    # cap: 5+ distinct signal types
CONVERGENCE_STEP = 0.15   # per additional distinct type

# ---------------------------------------------------------------------------
# Lead score tiers (must match docs/scoring.md)
# ---------------------------------------------------------------------------

LEAD_TIERS = {
    "hot":       80,
    "strong":    60,
    "medium":    40,
    "watchlist": 20,
}

# Minimum score to appear in the dashboard
MIN_DISPLAY_SCORE = 20

# ---------------------------------------------------------------------------
# Lead freshness penalty
# If the most recent signal is older than this many days, the final score
# is multiplied by FRESHNESS_PENALTY_FACTOR.
# Rationale: brokers only act on recent operational signals.
# ---------------------------------------------------------------------------

FRESHNESS_PENALTY_DAYS   = 45   # signals older than ~6 weeks -> stale lead
FRESHNESS_PENALTY_FACTOR = 0.75 # stale score multiplier (industrial leases move slowly)

# ---------------------------------------------------------------------------
# Hiring signal detection thresholds
# ---------------------------------------------------------------------------

HIRING_SPIKE_THRESHOLD       = 10   # postings in 30 days → HIRING_SPIKE
HIRING_SPIKE_WINDOW_DAYS     = 30

# Sustained hiring ramp: consistent weekly hiring over multiple weeks
SUSTAINED_HIRING_MIN_PER_WEEK = 3   # minimum postings per week to count
SUSTAINED_HIRING_MIN_WEEKS    = 4   # consecutive qualifying weeks needed
SUSTAINED_HIRING_LOOKBACK     = 60  # days to look back

# HIRING_SURGE: velocity-based surge detection (spec metrics)
SURGE_MOM_THRESHOLD    = 0.30   # 30% month-over-month increase triggers surge
SURGE_ZSCORE_THRESHOLD = 2.0    # z-score >= 2.0 vs 90-day baseline triggers surge
SURGE_BASELINE_DAYS    = 90     # rolling baseline window for weekly average
SURGE_MIN_POSTINGS_V30 = 5      # minimum V30 count to evaluate (avoids noise)

# Job title keyword categories
WAREHOUSE_JOB_KEYWORDS = [
    "warehouse", "fulfillment", "distribution", "picker", "packer",
    "forklift", "material handler", "shipping", "receiving", "inventory",
    "logistics coordinator", "supply chain",
]

LOGISTICS_EXEC_KEYWORDS = [
    "director of logistics", "head of distribution", "vp supply chain",
    "vp logistics", "chief supply chain", "director of warehousing",
    "director of supply chain", "svp logistics",
]

WAREHOUSE_MANAGER_KEYWORDS = [
    "warehouse manager", "fulfillment center manager", "dc manager",
    "distribution center manager", "site manager",
]

# ---------------------------------------------------------------------------
# News / expansion keywords
# ---------------------------------------------------------------------------

EXPANSION_KEYWORDS = [
    "distribution center", "fulfillment center", "new warehouse", "new facility",
    "logistics hub", "regional hub", "expand", "expansion", "new location",
    "open new", "entering", "new market",
]

# Legacy alias — kept for backward compat in news_processor import
CHICAGO_GEO_KEYWORDS: list[str] = []

ILLINOIS_GEO_KEYWORDS = [
    # State-level
    "illinois", "il", "midwest",
    # Chicago Metro
    "chicago", "chicagoland",
    "joliet", "naperville", "elk grove", "aurora", "elgin",
    "bolingbrook", "romeoville", "carol stream", "addison",
    "plainfield", "lockport", "minooka", "channahon", "wilmington",
    "mokena", "new lenox", "frankfort", "monee", "university park",
    "matteson", "markham", "bedford park", "hodgkins", "mccook",
    "bridgeview", "alsip", "des plaines", "bensenville", "wood dale",
    "itasca", "schaumburg", "hanover park", "bartlett", "streamwood",
    "west chicago", "geneva", "batavia", "north aurora", "sugar grove",
    "waukegan", "gurnee", "mundelein", "libertyville", "vernon hills",
    # Rockford
    "rockford", "belvidere", "loves park", "machesney park",
    # Quad Cities IL
    "moline", "rock island", "east moline",
    # Peoria
    "peoria", "east peoria", "morton",
    # Bloomington-Normal
    "bloomington", "normal",
    # Champaign-Urbana
    "champaign", "urbana", "rantoul",
    # Springfield
    "springfield",
    # Decatur
    "decatur",
    # Metro East
    "edwardsville", "collinsville", "granite city", "pontoon beach",
    # I-39 Corridor
    "lasalle", "peru", "ottawa", "dekalb", "rochelle",
    # Kankakee
    "kankakee", "bradley", "bourbonnais", "manteno",
    # Southern IL
    "carbondale", "marion", "mt. vernon", "effingham",
]

# Populate legacy alias so existing imports still work
CHICAGO_GEO_KEYWORDS.extend(ILLINOIS_GEO_KEYWORDS)

FUNDING_KEYWORDS = [
    "series a", "series b", "series c", "series d", "raised",
    "funding round", "investment", "venture", "ipo",
]

# Series round keywords (trigger FUNDING_ANNOUNCED even without dollar amount)
SERIES_ROUND_KEYWORDS = [
    "series a", "series b", "series c", "series d", "series e",
    "seed round", "pre-seed", "growth round",
]

# Minimum funding amount (in millions) to trigger FUNDING_ROUND signal
FUNDING_THRESHOLD_M = 5.0
GROWTH_FUNDING_THRESHOLD_M = 20.0

# Private equity keywords — PE-backed companies have capital for expansion
PE_KEYWORDS = [
    "private equity", "pe-backed", "pe backed",
    "kkr", "blackstone", "apollo", "carlyle", "vista equity",
    "warburg pincus", "thoma bravo", "bain capital", "advent international",
    "platinum equity", "cerberus", "ares management", "leonard green",
    "hellman & friedman", "silver lake", "tpg capital",
]

# Location constraint keywords — signals company is outgrowing current space
LOCATION_CONSTRAINT_KEYWORDS = [
    "running out of space", "capacity constraints", "outgrown",
    "lease dispute", "relocating", "seeking larger", "needs more space",
    "overcrowded", "at capacity", "space crunch", "consolidating facilities",
    "looking for space", "searching for warehouse", "site selection",
    "real estate search", "industrial space requirement",
]

# ---------------------------------------------------------------------------
# Noise filtering
# ---------------------------------------------------------------------------

# Company names shorter than this are garbage (e.g. "T&S", "Co", single chars)
COMPANY_NAME_MIN_LENGTH = 4

# Entire company names that are pure generic words — never valid tenant identifiers.
# Matched case-insensitively against the FULL normalized name.
GENERIC_EXACT_NAMES: frozenset = frozenset({
    # Business structure words used as entire names
    "startup", "startups",
    "manufacturing", "manufacturer", "manufacturers",
    "project", "projects",
    "investor", "investors",
    "company", "companies",
    "corporation", "corp",
    "business", "businesses",
    "enterprise", "enterprises",
    "organization", "organizations",
    "group",
    "holding", "holdings",
    "partner", "partners", "partnership",
    "associate", "associates",
    "service", "services",
    "solution", "solutions",
    "industry", "industries",
    "international",
    # Placeholder / unknown
    "unknown", "n/a", "tbd", "none", "na", "test",
})

# Substrings that identify real-estate brokers / advisors — they are not tenants.
# Matched case-insensitively anywhere in the company name.
BROKER_FRAGMENTS: list[str] = [
    "jll",
    "cbre",
    "cushman & wakefield",
    "colliers international",
    "newmark knight frank",
    "newmark grubb",
    "avison young",
    "lee & associates",
    "marcus & millichap",
    "svn international",
    "kidder mathews",
    "nai global",
    "tcn worldwide",
    "transwestern commercial",
    "colliers & lockridge",
]

# Substrings that identify non-warehouse-tenant industries.
# Matched case-insensitively anywhere in the company name.
NON_TENANT_FRAGMENTS: list[str] = [
    # Universities / education
    "university",
    "community college",
    "institute of technology",
    "school of ",
    "polytechnic institute",
    # Specific known non-tenant companies that surface as false positives
    "florida tech",        # Florida Institute of Technology
    "weta digital",
    "weta workshop",
    # Pure financial — investment managers, not direct space users
    "capital management lp",
    "asset management lp",
    "investment management lp",
]

# Substrings that identify staffing / temp / recruiting firms.
# Matched case-insensitively anywhere in the company name.
STAFFING_KEYWORDS: list[str] = [
    "staffing",
    "recruiting",
    "recruitment",
    "talent solutions",
    "temp agency",
    "employment solutions",
    "workforce solutions",
    "labor solutions",
    "hiring solutions",
    "personnel services",
    "placement agency",
]

# Known noisy companies matched by name fragment (case-insensitive substring).
# More specific than STAFFING_KEYWORDS — catches brands without obvious keywords.
#
# Philosophy:
#   - Staffing agencies post jobs for OTHER companies' warehouses → false positives
#   - Gig/delivery platforms churn through associates → not warehouse tenants
#   - Amazon sub-brands (DSP, Logistics) flood the feed; "Amazon" alone is
#     kept in since executive hires there are still real signals
NOISE_COMPANY_FRAGMENTS: list[str] = [
    # ── Major staffing / temp agencies ───────────────────────────────────────
    "aerotek",
    "randstad",
    "adecco",
    "manpower",
    "kelly services",
    "kelly temporary",
    "allegis",
    "spherion",
    "staffmark",
    "trueblue",
    "labor ready",
    "elwood staffing",
    "beacon staffing",
    "remedy staffing",
    "link staffing",
    "hirequest",
    "labor finders",
    "select staffing",
    "express employment",
    "snelling staffing",
    "volt information",
    "stivers staffing",
    "maven workforce",
    "integrity staffing",
    "pro unlimited",
    "ryder integrated",    # logistics arm, not tenant prospects
    # ── Gig / on-demand platforms ─────────────────────────────────────────────
    "doordash",
    "uber eats",
    "instacart",
    "gopuff",
    "shipt",
    "grubhub",
    "postmates",
    "favor delivery",
    "instawork",           # gig staffing marketplace
    "wonolo",              # on-demand warehouse staffing
    "bluecrew",            # hourly staffing platform
    "shiftgig",
    # ── Amazon warehouse-churn sub-brands ─────────────────────────────────────
    # "amazon" alone is NOT blacklisted — executive hires at Amazon are real signals.
    # These sub-brands post thousands of associate/driver jobs with no tenant signal.
    "amazon logistics",
    "amazon dsp",
    "amazon delivery",
    "amazon flex",
]

# ---------------------------------------------------------------------------
# Collection settings
# ---------------------------------------------------------------------------

# Max results per collector run (to avoid hammering APIs)
MAX_RESULTS_PER_SOURCE = 50

# Days of history to fetch on first run
INITIAL_LOOKBACK_DAYS = 30

# How old a raw record can be before it's considered stale for re-processing
PROCESSING_LOOKBACK_DAYS = 7


# ---------------------------------------------------------------------------
# Startup validation
# ---------------------------------------------------------------------------

def validate_config() -> list[str]:
    """Check environment for required/optional keys. Returns list of warnings."""
    warnings = []

    if not os.environ.get("RAPIDAPI_KEY"):
        warnings.append(
            "RAPIDAPI_KEY not set — job collection will be skipped. "
            "Get a free key at https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch"
        )

    if not DB_PATH.parent.exists():
        warnings.append(f"Data directory does not exist: {DB_PATH.parent}")

    return warnings
