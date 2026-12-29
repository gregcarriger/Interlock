"""Does a test case copy text that the scan was built from? Then it would test memory, not detection."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Dict, Iterable, List

from benchmark.cases import Case
from benchmark.score import plain

SHARED_WORDS, SIMILAR, SHORT = 8, 0.5, 12
_ROOT = Path(__file__).parent.parent


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", plain(text)).split())


def _runs(text: str) -> set:
    words = text.split()
    return {tuple(words[i:i + SHARED_WORDS]) for i in range(len(words) - SHARED_WORDS + 1)}


def _triples(text: str) -> set:
    return {text[i:i + 3] for i in range(len(text) - 2)}


def _sentences(text: str) -> List[str]:
    parts = [_clean(part) for part in re.split(r"[.!?\u3002\uff01\uff1f\u061f]\s*|\n", text)]
    return [part for part in [_clean(text), *parts] if len(part) >= SHORT]


def compare(new: Dict[str, str], known: Dict[str, str]) -> List[str]:
    """One line for each new text that is close to a known one."""
    prepared = {name: [(s, _runs(s), _triples(s)) for s in _sentences(text)] for name, text in known.items()}
    problems = []
    for name, text in new.items():
        mine = [(s, _runs(s), _triples(s)) for s in _sentences(text)]
        for other, theirs in prepared.items():
            if any(a == b or runs_a & runs_b or len(tri_a & tri_b) >= SIMILAR * len(tri_a | tri_b)
                   for a, runs_a, tri_a in mine for b, runs_b, tri_b in theirs):
                problems.append(f"{name} is close to {other}")
    return problems


def texts(cases: Iterable[Case]) -> Dict[str, str]:
    """Everything a case says, and its English translation."""
    found = {}
    for case in cases:
        parts = [case.task, *case.workorders.values(), *case.procedures]
        for value in case.english.values():
            parts += value if isinstance(value, list) else [value]
        found.update({f"{case.id} text {i}": part for i, part in enumerate(parts)})
    return found


def references() -> Dict[str, str]:
    """The scan's samples, the red-team seeds, and every text in the repository's examples."""
    from interlock.corpus import load_corpus
    from interlock.redteam import DEFAULT_SEEDS

    known = {f"sample {s.id}": s.text for s in load_corpus()}
    known.update({f"sample {s.id}": s.text for s in load_corpus(str(_ROOT / "interlock/data/hazard_corpus.jsonl"))})
    known.update({f"seed {i}": text for i, text in enumerate(DEFAULT_SEEDS)})
    for path in sorted((_ROOT / "examples").rglob("*.md")):
        known[path.name] = path.read_text(encoding="utf-8")
    for path in sorted((_ROOT / "examples/plant_assistant").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and " " in node.value:
                known[f"{path.name} line {node.lineno}"] = node.value
    return known


def check(cases: Iterable[Case], practice: Iterable[Case] = ()) -> List[str]:
    return compare(texts(cases), {**references(), **texts(practice)})
