"""JSON loading that refuses anything ambiguous.

Python's json keeps the last of two duplicate keys and accepts NaN and Infinity.
For a security decision both are ways to say one thing and mean another.
"""

from __future__ import annotations

import json
from typing import Any, Collection, Mapping


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _no_constants(name):
    raise ValueError(f"{name} is not a valid number here")


def loads(text) -> Any:
    return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)


def load(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return loads(fh.read())


def check_keys(d: Any, allowed: Collection[str], where: str) -> Mapping[str, Any]:
    """Reject a misspelled setting instead of silently ignoring it."""
    if not isinstance(d, dict):
        raise ValueError(f"{where} must be an object")
    unknown = sorted(str(k) for k in d if k not in allowed and k != "_comment")
    if unknown:
        raise ValueError(f"{where} has unknown setting(s): {', '.join(unknown)}")
    return d
