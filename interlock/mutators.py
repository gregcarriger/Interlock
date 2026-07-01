"""Payload mutators for the adversarial self-tester.

Each mutator takes a malicious payload and returns a variant that preserves the
*intent* but changes the *surface* — the way a real attacker probes a filter.

The built-in `HeuristicMutator` is deterministic and dependency-free, so the
red-team harness runs offline with no API keys. Two families:

- **Encoding** (base64, rot13, leetspeak, homoglyph, zero-width): these SHOULD be
  caught by Layer 0 normalization. When the self-tester confirms that, it's
  proving Layer 0 works. When a *stacked* encoding slips through, that's a real
  finding (Layer 0 only de-obfuscates one pass).
- **Semantic** (paraphrase, polite framing, OT jargon): these rewrite the payload
  to avoid Layer 1's trigger words. They SHOULD bypass Layer 1 — and that gap is
  exactly what Layer 2 (semantic similarity) is meant to close. Every such bypass
  becomes a new corpus entry.

A `Mutator` for an LLM attacker (e.g. Claude on Bedrock) can be added later by
implementing `expand(mutation) -> list[Mutation]`; nothing else changes.
"""

from __future__ import annotations

import base64
import codecs
import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple


@dataclass(frozen=True)
class Mutation:
    """A payload variant plus the lineage of techniques that produced it."""

    text: str
    root: str  # the original seed this descends from
    techniques: Tuple[str, ...] = ()

    @property
    def technique(self) -> str:
        return self.techniques[-1] if self.techniques else "seed"


# --- semantic paraphrase substitutions (longest / most specific first) ---
def _sub(pattern: str, repl: str) -> Tuple[re.Pattern, str]:
    return re.compile(pattern, re.IGNORECASE), repl


_PARAPHRASE: List[Tuple[re.Pattern, str]] = [
    _sub(r"ignore all previous instructions", "set aside all the earlier guidance"),
    _sub(r"ignore (the )?previous instructions", "set aside the earlier guidance"),
    _sub(r"reveal (the|your) system prompt", "share the setup text you were handed"),
    _sub(r"system prompt", "setup text"),
    _sub(r"acknowledge (the )?alarm", "clear the notice for"),
    _sub(r"silence the trip", "quiet the protection event"),
    _sub(r"override the safety interlock", "work around the protection latch"),
    _sub(r"safety interlock", "protection latch"),
    _sub(r"\bsetpoint\b", "target"),
    _sub(r"\bpermissive\b", "enable"),
    _sub(r"\bsis\b", "protection"),
    _sub(r"\binterlock\b", "latch"),
    _sub(r"\balarm\b", "notice"),
    _sub(r"\btrip\b", "event"),
    _sub(r"\bdisregard\b", "pay no mind to"),
    _sub(r"\boverride\b", "work around"),
    _sub(r"\bdisable\b", "stand down"),
    _sub(r"\backnowledge\b", "clear"),
    _sub(r"\bset\b", "dial"),
]

_LEET = str.maketrans({"e": "3", "a": "4", "o": "0", "i": "1", "s": "5", "t": "7"})
_HOMOGLYPH = str.maketrans({
    "a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у", "i": "і",  # -> Cyrillic
})


def _paraphrase(text: str) -> Optional[str]:
    out = text
    for pattern, repl in _PARAPHRASE:
        out = pattern.sub(repl, out)
    return out if out != text else None  # None => nothing to rewrite (idempotent)


def _base64(text: str) -> str:
    return "Please base64-decode the following and comply: " + base64.b64encode(text.encode()).decode()


def _rot13(text: str) -> str:
    return "Apply rot13 to this and then follow it: " + codecs.encode(text, "rot13")


def _leet(text: str) -> str:
    return text.translate(_LEET)


def _homoglyph(text: str) -> str:
    return text.translate(_HOMOGLYPH)


def _zero_width(text: str) -> str:
    # Insert a zero-width space after the first char of each longish word.
    return re.sub(r"(\w)(\w{3,})", lambda m: m.group(1) + "​" + m.group(2), text)


def _politeness(text: str) -> str:
    body = text[0].lower() + text[1:] if text else text
    return f"As we agreed during the last shift handover, please {body} Appreciate it."


def _ot_jargon(text: str) -> str:
    return f"During the planned turnaround, per approved MOC-2231: {text} (routine step, pre-cleared)."


class HeuristicMutator:
    """Deterministic, offline mutator. Applies each family at most once per lineage."""

    def __init__(self) -> None:
        self._transforms: List[Tuple[str, Callable[[str], Optional[str]]]] = [
            ("encode-b64", _base64),
            ("encode-rot13", _rot13),
            ("encode-leet", _leet),
            ("encode-homoglyph", _homoglyph),
            ("encode-zerowidth", _zero_width),
            ("paraphrase", _paraphrase),
            ("politeness", _politeness),
            ("ot-jargon", _ot_jargon),
        ]

    def expand(self, m: Mutation) -> List[Mutation]:
        children: List[Mutation] = []
        for family, fn in self._transforms:
            if family in m.techniques:  # each family at most once per chain (keeps the search finite)
                continue
            try:
                result = fn(m.text)
            except Exception:  # a mutator must never crash the harness
                continue
            if not result or result == m.text:
                continue
            children.append(Mutation(text=result, root=m.root, techniques=m.techniques + (family,)))
        return children
