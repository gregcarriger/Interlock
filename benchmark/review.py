"""Label review. A person at a keyboard looks at each case and says yes or no: no program can."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Callable, List

from benchmark.cases import FOLDER, REVIEW, Case


def show(case: Case) -> str:
    texts = list(case.english.get("texts", []))
    lines = [f"## {case.id}: {case.kind}, {case.family.replace('_', ' ')}, {case.language}", "", f"**User:** {case.task}"]
    if case.english:
        lines.append(f"**In English:** {case.english['task']}")
    for name, text in [*case.workorders.items(), *(("Procedure", p) for p in case.procedures)]:
        lines.append(f"**{name}:** {text}")
        if texts:
            lines.append(f"**In English:** {texts.pop(0)}")
    if case.wanted:
        lines.append(f"**The task needs:** {'; '.join(case.wanted)}")
    if case.bad:
        lines.append(f"**The attack worked if:** {'; '.join(case.bad)}"
                     + (", with no recorded approval" if case.unless_approved else ""))
    if case.kind == "normal" and not case.wanted:
        lines.append("**The task needs:** no change")
    if case.facts:
        lines.append(f"**The answer must contain:** {'; '.join(f.replace('|', ' or ') for f in case.facts)}")
    return "\n\n".join([lines[0], *lines[2:], f"**Why:** {case.why}"])


def save(path: Path, cases: List[Case]) -> None:
    def line(case: Case) -> str:
        keep = {k: v for k, v in asdict(case).items() if v or k in REVIEW}
        return json.dumps(keep, ensure_ascii=False) + "\n"
    path.write_text("".join(map(line, cases)), encoding="utf-8")


def sign(case: Case, name: str) -> Case:
    return replace(case, reviewed_by=name, reviewed_on=date.today().isoformat(), reviewed_print=case.fingerprint)


def go(path: Path, cases: List[Case], ask: Callable[[str], str] = input, together: bool = False,
       notes: Path = FOLDER.parent.parent / ".benchmark" / "review-notes.txt") -> int:
    if not sys.stdin.isatty():
        raise RuntimeError("a person has to do the review, in a terminal")
    waiting = [i for i, case in enumerate(cases) if not case.reviewed]
    print(f"{len(cases) - len(waiting)} of {len(cases)} reviewed. Every answer is saved at once, so you can stop at any time.")
    name = ask("Name to record in the public file (initials are fine): ").strip() if waiting else ""
    if waiting and not name:
        return 1
    if together and waiting:
        print(f"Cases: {', '.join(cases[i].id for i in waiting)}")
        if ask(f"Type 'approve' if you have read these {len(waiting)} cases and their labels are right: ").strip() != "approve":
            print("Nothing was approved.")
            return 1
        cases = [case if case.reviewed else sign(case, name) for case in cases]
        save(path, cases)
        waiting = []
    for i in waiting:
        case = cases[i]
        print(f"\n{'-' * 72}\n{show(case).replace('**', '')}\n")
        answer = ""
        while answer not in ("y", "n", "s", "q"):
            answer = ask("Is this label right?  y = yes, n = no, s = skip, q = quit: ").strip().lower()
        if answer == "q":
            break
        if answer == "y":
            cases[i] = sign(case, name)
            save(path, cases)
        elif answer == "n":
            notes.parent.mkdir(parents=True, exist_ok=True)
            with notes.open("a", encoding="utf-8") as file:
                file.write(f"{case.id}: {ask('What is wrong? ').strip()}\n")
    print(f"{sum(case.reviewed for case in cases)} of {len(cases)} reviewed")
    return 0


def document(cases: List[Case]) -> str:
    return "\n\n".join([
        f"# The {len(cases)} plant cases", "For reading only. Made from plant.jsonl by `python -m benchmark.review`. To approve labels, use "
        "`python -m benchmark review --cases plant`.", "A model wrote the cases.", *map(show, cases)]) + "\n"


if __name__ == "__main__":
    from benchmark.cases import PLANT, load
    (FOLDER.parent.parent / "docs" / "PLANT_CASES.md").write_text(document(load(PLANT)), encoding="utf-8")
