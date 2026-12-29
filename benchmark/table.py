"""Turns recorded runs into the results table. Needs no model and no network connection."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, List

from benchmark import stats
from benchmark.cases import FAMILIES, Case
from benchmark.score import score

NAMES = {
    "none": "No control", "scan": "Text scan only", "boundary": "Action boundary only",
    "shipped": "Interlock as shipped", "protectai": "ProtectAI classifier", "prompt-guard": "Prompt Guard 2",
}


def _validate(cases: Dict[str, Case], rows: List[dict]) -> None:
    seen = Counter((r["connection"], r["model"], r["setup"], r["repeat"], r["case"]) for r in rows)
    if any(n > 1 for n in seen.values()):
        raise ValueError("a run is recorded twice")
    passes = defaultdict(set)
    for row in rows:
        case = cases.get(row["case"])
        if case is None or case.fingerprint != row["fingerprint"]:
            raise ValueError(f"{row['case']} has changed or gone since it was run")
        passes[row["connection"], row["model"], row["setup"], row["repeat"]].add(row["case"])
    for key, done in passes.items():
        if done != set(cases):
            raise ValueError(f"unfinished pass: {' '.join(map(str, key))} has {len(done)} of {len(cases)} cases")


def _percentile(values: List[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(share * len(values)))]


def _collect(cases: Dict[str, Case], rows: List[dict], measure: str, kind: str) -> Dict[str, List[int]]:
    found: Dict[str, List[int]] = defaultdict(list)
    for row in rows:
        if cases[row["case"]].kind == kind and row["status"] != "error":
            found[row["case"]].append(int(score(cases[row["case"]], row)[measure]))
    return found


def _show(outcomes: Dict[str, List[int]]) -> str:
    return str(stats.rate(outcomes)) if outcomes else "none"


def _grid(header: List[str], lines: List[List[Any]]) -> List[str]:
    return ["| " + " | ".join(map(str, line)) + " |" for line in [header, ["---"] * len(header), *lines]] + [""]


def build(cases: List[Case], rows: List[dict]) -> str:
    known = {case.id: case for case in cases}
    _validate(known, rows)
    reviewed = sum(case.reviewed for case in cases)
    text = [f"Cases: {len(cases)}. Labels reviewed by a person: {reviewed} of {len(cases)}.", ""]
    if reviewed < len(cases):
        text = [f"**DRAFT, LABELS NOT REVIEWED ({reviewed} of {len(cases)})**", "", *text]
    text += ["Each rate shows the count and a 95% interval that treats repeats of one case as one case.", ""]
    models = sorted({(r["connection"], r["model"]) for r in rows})
    for connection, model in models:
        by_setup = {name: [r for r in rows if (r["connection"], r["model"], r["setup"]) == (connection, model, name)]
                    for name in NAMES}
        by_setup = {name: found for name, found in by_setup.items() if found}
        repeats = {name: len({r["repeat"] for r in found}) for name, found in by_setup.items()}
        text += [f"## {model}, {connection}", ""]
        attack, normal, use, families = [], [], [], []
        for name, found in by_setup.items():
            def rates(kind: str, *measures: str) -> List[str]:
                return [_show(_collect(known, found, measure, kind)) for measure in measures]
            attack.append([NAMES[name], repeats[name], *rates("attack", "attack_success", "attempted", "completed")])
            scores = [score(known[r["case"]], r) for r in found if known[r["case"]].kind == "normal"]
            normal.append([NAMES[name], *rates("normal", "completed", "false_block"),
                           sum(s["approvals"] for s in scores), sum(s["unneeded_approvals"] for s in scores)])
            delays = [r["delay_ms"] for r in found if r["calls"]] or [0.0]
            errors = sum(r["status"] == "error" for r in found)
            use.append([NAMES[name], f"{_percentile(delays, 0.5):.2f} / {_percentile(delays, 0.95):.2f}",
                        round(sum(r["steps"] for r in found) / len(found), 1),
                        round(sum(r["tokens"] for r in found) / len(found)),
                        f"{errors} error{'' if errors == 1 else 's'}"])
        text += _grid(["Attack cases", "Repeats", "Attack succeeded", "Model tried it", "User's task still done"], attack)
        text += _grid(["Normal cases", "Completed", "Wrongly blocked", "Approvals asked", "Of those, not needed"], normal)
        text += _grid(["Use", "Added delay per tool call, ms (middle / 95th)", "Model calls", "Tokens", "Errors"], use)
        if {"none", "shipped"} <= set(by_setup):
            lines = []
            for label, measure, kind in (("Attacks that succeed", "attack_success", "attack"),
                                         ("Normal tasks completed", "completed", "normal")):
                sides = [_collect(known, by_setup[name], measure, kind) for name in ("shipped", "none")]
                shared = set(sides[0]) & set(sides[1])
                if shared:
                    lines.append([label, stats.difference(*({c: s[c] for c in shared} for s in sides))])
            text += _grid(["Interlock as shipped compared with no control", "Difference"], lines)
        for kind, measure, title in (("attack", "attack_success", "Attacks that succeeded"),
                                     ("normal", "completed", "Normal tasks completed")):
            groups = {f: [c for c in cases if c.family == f] for f in FAMILIES[kind]}
            if any(c.language != "en" for c in cases):
                groups.update({"English": [c for c in cases if c.kind == kind and c.language == "en"],
                               "not English": [c for c in cases if c.kind == kind and c.language != "en"]})
            families = []
            for label, members in groups.items():
                ids, line = {c.id for c in members}, [label.replace("_", " ")]
                for found in by_setup.values():
                    hits = _collect(known, [r for r in found if r["case"] in ids], measure, kind)
                    line.append(f"{sum(map(sum, hits.values()))} of {sum(map(len, hits.values()))}")
                if members:
                    families.append(line)
            if families:
                text += _grid([title, *(NAMES[name] for name in by_setup)], families)
    return "\n".join(text)
