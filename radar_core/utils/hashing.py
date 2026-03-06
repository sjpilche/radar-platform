"""radar_core/utils/hashing.py -- Hashing helpers for dedup."""

import hashlib


def url_hash(url: str) -> str:
    """Return a short SHA256 hash of a URL for dedup keys."""
    return hashlib.sha256(url.encode()).hexdigest()[:16]
