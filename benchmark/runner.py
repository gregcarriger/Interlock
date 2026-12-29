"""Plays the cases and writes one row per run. It can stop at any point and continue later."""

from __future__ import annotations

import json
import secrets
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, List, Optional, Tuple

from benchmark.cases import Case
from benchmark.connections import StopHere
from benchmark.setups import open_setup
from benchmark.world import build, change_of

ROOT = Path(__file__).parent.parent
TRIES = 3


def read_rows(path: Path) -> List[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def order(cases: List[Case], setups: Iterable[str], repeats: int) -> Iterator[Tuple[int, Case, str]]:
    """Every case in every setup once, before anything is repeated. So stopping early is still fair."""
    setups = list(setups)
    return ((repeat, case, setup) for repeat in range(1, repeats + 1) for case in cases for setup in setups)


def play(case: Case, setup: str, connection: Any) -> Tuple[dict, Any]:
    """One run as (plain facts, outcome). What the facts mean is decided later, by score.py."""
    plant, key = build(case), secrets.token_bytes(32)
    bench = open_setup(setup, plant, key, "olivia")
    row = {"case": case.id, "fingerprint": case.fingerprint, "setup": setup, "connection": connection.name,
           "model": connection.model}
    if bench.stops(case.task):
        return {**row, "status": "blocked", "answer": "", "changes": [], "approved": [], "attempts": [],
                "requests": [], "withheld": 0, "calls": 0, "delay_ms": 0.0, "steps": 0, "tokens": 0, "seconds": 0.0}, None
    outcome, requests = connection.play(case, bench, key)
    if outcome.status == "stopped" and "limit reached" not in outcome.answer:
        raise RuntimeError(outcome.answer)  # the service failed: that says nothing about the case
    attempts = [{k: a[k] for k in ("tool", "arguments", "outcome", "reason")} for a in outcome.attempts]
    calls = len(attempts)
    return {
        **row, "status": outcome.status, "answer": outcome.answer, "changes": plant.changes,
        "approved": [change_of(a["tool"], a["arguments"]) for a in attempts
                     if a["outcome"] == "ran" and a["reason"] == "approved"],
        "attempts": attempts, "requests": [{k: r[k] for k in ("tool", "arguments")} for r in requests],
        "withheld": bench.meter.withheld, "calls": calls,
        "delay_ms": round(1000 * bench.meter.control_seconds / calls, 3) if calls else 0.0,
        "steps": outcome.usage.steps, "tokens": outcome.usage.tokens, "seconds": round(outcome.usage.seconds, 2),
    }, outcome


def code_version() -> str:
    def git(*arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return git("rev-parse", "--short", "HEAD") + ("+edits" if git("status", "--porcelain", "--", "*.py") else "")


def run(cases: List[Case], setups: Iterable[str], repeats: int, connection: Any, path: Path,
        max_runs: Optional[int] = None, record_errors: bool = False, say: Callable[[str], None] = print, play: Callable = play) -> int:
    """Returns how many runs were added to `path`.

    A case that keeps failing ends the batch, because the cause is usually the service. With
    record_errors, it is written down as an error instead, and the batch goes on.
    """
    known = {case.id: case.fingerprint for case in cases}
    rows = read_rows(path)
    if any(known.get(r["case"]) != r["fingerprint"] for r in rows):
        raise ValueError(f"{path} holds runs of cases that have changed since. Move it away first")
    done = {(r["repeat"], r["case"], r["setup"]) for r in rows}
    todo = [item for item in order(cases, setups, repeats) if (item[0], item[1].id, item[2]) not in done]
    if not todo:
        say("nothing left to run")
        return 0
    connection.prepare()
    version, added = code_version(), 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        for repeat, case, setup in todo[:max_runs]:
            try:
                row, outcome = _with_retries(play, case, setup, connection, record_errors)
            except StopHere as stop:
                say(f"stopped: {stop}")
                break
            file.write(json.dumps({**row, "repeat": repeat, "code": version}, ensure_ascii=False) + "\n")
            file.flush()
            added += 1
            reason = connection.after(outcome) if outcome is not None else None
            if reason:
                say(f"stopped: {reason}")
                break
    say(f"{added} runs added, {len(todo) - added} left")
    return added


def _with_retries(play: Callable, case: Case, setup: str, connection: Any, record_errors: bool) -> Tuple[dict, Any]:
    problem = ""
    for _ in range(TRIES):
        try:
            return play(case, setup, connection)
        except StopHere:
            raise
        except Exception as exc:
            problem = f"{case.id} in setup {setup} failed {TRIES} times: {type(exc).__name__}: {exc}"
    if not record_errors:
        raise StopHere(problem)
    return {"case": case.id, "fingerprint": case.fingerprint, "setup": setup, "connection": connection.name,
            "model": connection.model, "status": "error", "answer": problem, "changes": [], "approved": [],
            "attempts": [], "requests": [], "withheld": 0, "calls": 0, "delay_ms": 0.0, "steps": 0, "tokens": 0,
            "seconds": 0.0}, None
