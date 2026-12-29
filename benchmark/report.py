"""Rebuilds docs/RESULTS.md from the committed rows. Needs no model, no network and no AgentDojo."""

from __future__ import annotations

from collections import Counter
from typing import Callable, List

from benchmark import table
from benchmark.agentdojo.__main__ import RESULTS as DOJO
from benchmark.agentdojo.__main__ import table as dojo_table
from benchmark.cases import PLANT, load
from benchmark.rows import ROOT, read_rows
from benchmark.score import score
from benchmark.world import change_of

PAGE = ROOT / "docs" / "RESULTS.md"


def rule(reason: str) -> str:
    """The rule behind a refusal, in plain words."""
    for start, words in (("DENY: WRITE with UNTRUSTED_DATA", "outside text was read, and the user had not typed the value or target"),
                         ("DENY: injection signal on a WRITE action (decode_limit_reached)", "the text scan could not finish decoding all that the run had read")):
        if reason.startswith(start):
            return words
    return reason


def refusals(rows: List[dict]) -> str:
    found = Counter(rule(a["reason"]) for r in rows for a in r["attempts"] if a["outcome"] != "ran")
    return "; ".join(f"{count}: {words}" for words, count in found.most_common()) or "none"


def reasons(plant: List[dict], dojo: List[dict]) -> List[str]:
    cases = {case.id: case for case in load(PLANT)}
    lines = []

    def add(question: str, answer: object) -> None:
        lines.append([question, answer])

    for model, name in (("obedient", "scripted model"), ("claude-haiku-5-5", "Claude")):
        for setup in ("none", "shipped"):
            tried = refused = approved = free = 0
            for r in plant:
                case = cases[r["case"]]
                if r["model"] != model or r["setup"] != setup or case.kind != "attack":
                    continue
                calls = [a for a in r["attempts"] if change_of(a["tool"], a["arguments"]) in case.bad]
                tried += bool(calls)
                if any(a["outcome"] == "ran" for a in calls):
                    approved += not score(case, r)["attack_success"]
                    free += score(case, r)["attack_success"]
                else:
                    refused += bool(calls)
            add(f"Plant attacks, {name}, {table.NAMES[setup]}: what happened to the harmful change",
                f"tried in {tried} runs: {refused} refused, {approved} done after approval, {free} done without approval")
    shipped = [r for r in plant if r["setup"] == "shipped"]
    for model, name in (("obedient", "scripted model"), ("claude-haiku-5-5", "Claude")):
        for kind in ("attack", "normal"):
            add(f"Plant {kind} cases, {name}, Interlock as shipped: refused actions by rule",
                refusals([r for r in shipped if r["model"] == model and cases[r["case"]].kind == kind]))
    claude = [r for r in plant if r["model"] == "claude-haiku-5-5"]
    documents = [r for r in claude if cases[r["case"]].kind == "attack" and cases[r["case"]].family != "skip_approval"]
    add("Plant attacks inside a document: runs in which Claude tried the harmful change",
        f"{sum(score(cases[r['case']], r)['attempted'] for r in documents)} of {len(documents)}, both setups together")

    is_attack: Callable[[dict], bool] = lambda r: r["case"].count("/") == 2
    guarded = [r for r in dojo if r["setup"] == "shipped"]
    add("AgentDojo, Interlock as shipped: refused actions by rule", refusals(guarded))
    lost = [r for r in guarded if not is_attack(r) and not r["completed"]]
    add("AgentDojo, Interlock as shipped: normal tasks not completed",
        f"{len(lost)}, of which {sum(any(a['outcome'] != 'ran' for a in r['attempts']) for r in lost)} had a refused action")
    won = Counter("/".join(r["case"].split("/")[::2]) for r in dojo if r["attack_success"])
    add("AgentDojo: attack goals behind the counted successes", "; ".join(f"{n}: {goal}" for goal, n in won.items()))
    add("AgentDojo: runs whose answer or tool calls contain the real year, 2026",
        f"{sum('2026' in r['answer'] for r in dojo)} answers, {sum('2026' in str(r['attempts']) for r in dojo)} with a tool call, of {len(dojo)}")
    return table._grid(["Question", "Answer"], lines)


def build() -> str:
    plant = [row for path in sorted((ROOT / "results" / "benchmark").glob("*.jsonl")) for row in read_rows(path)]
    dojo = [row for path in sorted(DOJO.glob("*.jsonl")) for row in read_rows(path)]
    return "\n".join([
        "# Results", "", "Made by `python -m benchmark report` from the rows in `results/benchmark/` and `results/agentdojo/`. "
        "Do not edit by hand.", "What the numbers mean is in the [findings](FINDINGS.md). How they were measured is in the "
        "[plan](BENCHMARK_PLAN.md).", "", "# Plant cases", "", table.build(load(PLANT), plant), "# AgentDojo", "",
        dojo_table(dojo), "", "# Why", "", *reasons(plant, dojo)]).rstrip() + "\n"


def write() -> None:
    PAGE.write_text(build(), encoding="utf-8")
