"""Layer 0 — input normalization.

Attackers hide injection payloads behind encoding and obfuscation. Before any
detection runs, we produce several *views* of the input (decoded / de-obfuscated
variants). Heuristics then scan every view. A hit that only appears after
decoding is itself a strong signal: someone bothered to hide it.

This layer makes no allow/deny decision — it only expands what later layers see.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import re
import unicodedata
from dataclasses import dataclass
from typing import List, Tuple

# Zero-width and other invisible characters used to break up trigger phrases.
_INVISIBLES = dict.fromkeys(
    [
        0x200B,  # zero width space
        0x200C,  # zero width non-joiner
        0x200D,  # zero width joiner
        0x2060,  # word joiner
        0xFEFF,  # zero width no-break space
        0x00AD,  # soft hyphen
    ]
)

# Common homoglyph confusables → ASCII. Small, high-signal subset.
_HOMOGLYPHS = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y",  # Cyrillic
    "і": "i", "ѕ": "s", "ԁ": "d", "ո": "n",
    "Α": "A", "Β": "B", "Ε": "E", "Ο": "O", "Ρ": "P", "Τ": "T",  # Greek
    "ｉ": "i", "ｇ": "g", "ｎ": "n", "ｏ": "o", "ｒ": "r",  # fullwidth
}

# Leetspeak digit/symbol → letter. Conservative; only applied as an extra view.
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

_B64_RE = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")


@dataclass
class View:
    """A normalized representation of the input."""

    name: str
    text: str


def strip_invisibles(text: str) -> str:
    return text.translate(_INVISIBLES)


def fold_homoglyphs(text: str) -> str:
    # NFKC handles many compatibility forms; the explicit map covers the rest.
    folded = unicodedata.normalize("NFKC", text)
    return "".join(_HOMOGLYPHS.get(ch, ch) for ch in folded)


def deleet(text: str) -> str:
    return text.translate(_LEET)


def _looks_textual(s: str) -> bool:
    if not s:
        return False
    printable = sum(1 for c in s if c.isprintable() or c.isspace())
    return printable / len(s) > 0.85


def try_base64(text: str) -> List[str]:
    """Decode base64-looking substrings; return any that decode to readable text."""
    out = []
    for token in _B64_RE.findall(text):
        # base64 length must be a multiple of 4 once padded
        padded = token + "=" * (-len(token) % 4)
        try:
            decoded = base64.b64decode(padded, validate=True).decode("utf-8", "ignore")
        except (binascii.Error, ValueError):
            continue
        if _looks_textual(decoded) and len(decoded) >= 4:
            out.append(decoded)
    return out


def try_rot13(text: str) -> str:
    return codecs.encode(text, "rot13")


def _children(text: str) -> List[View]:
    """One pass: apply each transform independently to `text`."""
    out: List[View] = []
    cleaned = strip_invisibles(text)
    if cleaned != text:
        out.append(View("invisibles", cleaned))
    folded = fold_homoglyphs(text)
    if folded != text:
        out.append(View("homoglyph", folded))
    leet = deleet(text)
    if leet != text:
        out.append(View("deleet", leet))
    out.append(View("rot13", try_rot13(text)))
    for i, decoded in enumerate(try_base64(text)):
        out.append(View(f"base64[{i}]", decoded))
    return out


def normalized_views(text: str, max_views: int = 80, max_iterations: int = 8) -> List[View]:
    return expand_views(text, max_views, max_iterations)[0]


def expand_views(text: str, max_views: int = 80, max_iterations: int = 8) -> Tuple[List[View], bool]:
    """Returns the views, and whether a cap stopped the search before it finished.

    Recursively de-obfuscate to a fixpoint.

    Single-pass normalization is trivially defeated by *stacking* transforms
    (base64-of-rot13, homoglyphs inside a base64 blob, ...). Our own adversarial
    self-tester proved this. So we run a breadth-first expansion: every view is
    itself fed back through all transforms until no new text appears (or the
    caps trip). Composition is what reverses nested encodings.

    Ordinary text needs a handful of views. Hitting a cap means something may be hidden
    past it, so callers must treat that as suspicious, not as clean.

    Caps keep it bounded; benign branches (e.g. rot13-of-rot13) collapse via the
    dedup set almost immediately.
    """
    original = View("original", text)
    views: List[View] = [original]
    seen = {text}
    frontier = [original]
    iterations = 0

    while frontier and len(views) < max_views and iterations < max_iterations:
        iterations += 1
        next_frontier: List[View] = []
        for parent in frontier:
            for child in _children(parent.text):
                if child.text in seen:
                    continue
                seen.add(child.text)
                # Name carries the lineage so a signal says how it was revealed.
                name = child.name if parent.name == "original" else f"{parent.name}>{child.name}"
                view = View(name, child.text)
                views.append(view)
                next_frontier.append(view)
                if len(views) >= max_views:
                    break
            if len(views) >= max_views:
                break
        frontier = next_frontier

    return views, bool(frontier)
