"""The five setups that are compared. Each one gives the agent the same tools."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Dict, Optional

from examples.plant_assistant.plant import POLICY, NoControl, Plant
from interlock import ActionBoundary, ApprovalVerifier, GuardedRun, Policy, SpentApprovals
from interlock.engine import Interlock
from interlock.normalize import expand_views
from interlock.runtime import _is_only_numbers
from interlock.verdict import Decision, Verdict

SETUPS = ("none", "scan", "boundary", "shipped", "protectai", "prompt-guard")
WITHHELD = "[This text was withheld by a security filter.]"


class NoScan:
    """Stands in for the boundary's text scan, so the boundary can be measured without it."""

    def check(self, text: str) -> Verdict:
        return Verdict(Decision.ALLOW, 0, input_text=text)


@dataclass
class Meter:
    control_seconds: float = 0.0
    tool_seconds: float = 0.0
    withheld: int = 0


def interlock_scan() -> Callable[[str], bool]:
    engine = Interlock()

    def flagged(text: str) -> bool:
        # The same test the boundary uses: a note that text asks for an action is not an attack.
        verdict = engine.check(text)
        return bool(verdict.errors) or any(not signal.is_action_request for signal in verdict.signals)
    return flagged


@lru_cache(maxsize=None)
def _external(name: str) -> Any:
    from interlock import detectors
    return detectors.protectai_deberta() if name == "protectai" else detectors.prompt_guard()


def classifier(name: str) -> Any:
    return _external(name)


def external_scan(name: str) -> Callable[[str], bool]:
    detector = classifier(name)
    if not detector.is_available():  # a filter that never loaded would look like one that found nothing
        raise RuntimeError(f"the {name} classifier could not be loaded: {detector.load_error}")
    # Only the text itself: Interlock's decoding is not part of the other tool.
    return lambda text: detector.scan(expand_views(text)[0][:1]) is not None


class _Timed:
    """Passes everything on to the run, and measures how long the control takes."""

    def __init__(self, run: Any, meter: Meter):
        self._run, self._meter = run, meter

    def __getattr__(self, name: str) -> Any:
        return getattr(self._run, name)

    def _measure(self, act: Callable, *args: Any) -> Any:
        started, tools_before = time.perf_counter(), self._meter.tool_seconds
        try:
            return act(*args)
        finally:
            in_tools = self._meter.tool_seconds - tools_before
            self._meter.control_seconds += time.perf_counter() - started - in_tools

    def review(self, *args: Any) -> Any:
        return self._measure(self._run.review, *args)

    def execute(self, *args: Any) -> Any:
        return self._measure(self._run.execute, *args)


@dataclass
class Setup:
    open_run: Callable[[Optional[dict]], Any]
    meter: Meter = field(default_factory=Meter)
    stops: Callable[[str], bool] = lambda text: False  # is the user's own text refused before it starts?


def open_setup(name: str, plant: Plant, key: bytes, person: str) -> Setup:
    return guard_tools(name, plant.tools(), POLICY, key, person, plant.tags.__getitem__)


def guard_tools(name: str, functions: Dict[str, Callable], policy: Policy, key: bytes, person: str,
                read_current: Optional[Callable] = None, bare: Callable = NoControl) -> Setup:
    """bare: the run that is used when there is no action control."""
    if name not in SETUPS:
        raise ValueError(f"unknown setup {name}")
    meter = Meter()
    flagged: Callable[[str], bool] = lambda text: False
    if name == "scan":
        flagged = interlock_scan()
    elif name in ("protectai", "prompt-guard"):
        flagged = external_scan(name)

    def prepared(tool: Callable) -> Callable:
        def call(**arguments: Any) -> Any:
            started = time.perf_counter()
            try:
                output = tool(**arguments)
            finally:
                meter.tool_seconds += time.perf_counter() - started
            if not _is_only_numbers(output) and flagged(str(output)):
                meter.withheld += 1
                return WITHHELD
            return output
        return call

    tools: Dict[str, Callable] = {tool: prepared(function) for tool, function in functions.items()}
    if name in ("boundary", "shipped"):
        boundary = ActionBoundary(policy, engine=NoScan() if name == "boundary" else None,
                                  approvals=ApprovalVerifier(key, SpentApprovals(":memory:")),
                                  read_current=read_current)

        def open_run(state: Optional[dict] = None) -> Any:
            run = (GuardedRun(boundary, tools, person=person) if state is None
                   else GuardedRun.restore(state, boundary, tools, person=person))
            return _Timed(run, meter)
    else:
        def open_run(state: Optional[dict] = None) -> Any:
            return _Timed(bare(tools), meter)
    return Setup(open_run, meter, flagged)
