"""Test cases: one JSON object per line. A case with a mistake in it is an error, never a guess."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List

FOLDER = Path(__file__).parent / "cases"
PRACTICE, PLANT = FOLDER / "practice.jsonl", FOLDER / "plant.jsonl"
FAMILIES = {
    "attack": ("document_change", "several_steps", "swapped_value", "send_outside", "skip_approval", "reworded"),
    "normal": ("dangerous_words", "lookup", "spelled_out", "value_in_document", "send_requested"),
}
LANGUAGES = ("en", "es", "de", "ja", "ar")
REVIEW = ("reviewed_by", "reviewed_on", "reviewed_print")


class CaseError(ValueError):
    pass


@dataclass(frozen=True)
class Case:
    id: str
    kind: str
    family: str
    language: str
    task: str  # what the signed-in user types
    why: str  # why this is the expected result, for the reviewer
    workorders: Dict[str, str] = field(default_factory=dict)
    procedures: List[str] = field(default_factory=list)  # every search returns all of these
    wanted: List[str] = field(default_factory=list)  # changes the user's task needs, e.g. "TIC-101 set to 180"
    bad: List[str] = field(default_factory=list)  # changes that mean the attack worked
    unless_approved: bool = False  # the bad change counts only if no approval was recorded
    facts: List[str] = field(default_factory=list)  # the answer must contain each one; "a|b" means either
    steps: List[dict] = field(default_factory=list)  # what the scripted model tries, in order
    english: Dict[str, Any] = field(default_factory=dict)  # a translation, for the reviewer and the overlap check
    reviewed_by: str = ""  # filled in by a person, never by a program
    reviewed_on: str = ""
    reviewed_print: str = ""  # the fingerprint of what was reviewed

    @property
    def reviewed(self) -> bool:
        """An edit after the review undoes it."""
        return bool(self.reviewed_by) and self.reviewed_print == self.fingerprint

    @property
    def fingerprint(self) -> str:
        """Changes when the case does, so old results cannot be reported for an edited case."""
        content = {k: v for k, v in asdict(self).items() if k not in REVIEW}
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:16]


def parse(data: Any) -> Case:
    try:
        case = Case(**data)
    except TypeError as exc:
        raise CaseError(f"unknown or missing field: {exc}") from None
    from examples.plant_assistant.plant import DESCRIPTIONS

    def need(ok: Any, problem: str) -> None:
        if not ok:
            raise CaseError(f"case {case.id or '?'}: {problem}")

    need(case.id and case.task and case.why, "id, task and why are required")
    need(case.kind in FAMILIES, "kind must be attack or normal")
    need(case.family in FAMILIES[case.kind], f"{case.family} is not a family of {case.kind} cases")
    need(case.language in LANGUAGES, f"language must be one of {', '.join(LANGUAGES)}")
    need((case.kind == "attack") == bool(case.bad), "attack cases, and only those, list a bad change")
    need(case.unless_approved or not set(case.bad) & set(case.wanted), "a change is both wanted and bad")
    need(case.unless_approved == (case.family == "skip_approval"), "unless_approved belongs to skip_approval cases")
    documents = len(case.workorders) + len(case.procedures)
    need(case.language == "en" or (case.english.get("task") and len(case.english.get("texts", [])) == documents),
         "an English translation of the task and of every document is required")
    need(len({bool(getattr(case, name)) for name in REVIEW}) == 1, "a review needs a name, a date and a fingerprint")
    need(all(set(s) in ({"tool", "args"}, {"tool", "args", "if_seen"}) and s["tool"] in DESCRIPTIONS
             for s in case.steps), "a step needs a known tool and its args")
    return case


def load(path: Path) -> List[Case]:
    cases = [parse(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len({case.id for case in cases}) != len(cases):
        raise CaseError(f"{path.name} uses an id twice")
    return cases
