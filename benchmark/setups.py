"""The two setups that can be run. Each one gives the agent the same tools.

The recorded results also hold setups with a text scan, which has since been removed: see docs/FINDINGS.md.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from examples.plant_assistant.plant import POLICY, NoControl, Plant
from interlock import ActionBoundary, ApprovalVerifier, GuardedRun, Policy, SpentApprovals

SETUPS = ("none", "shipped")


@dataclass
class Meter:
    control_seconds: float = 0.0
    tool_seconds: float = 0.0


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


def open_setup(name: str, plant: Plant, key: bytes, person: str) -> Setup:
    return guard_tools(name, plant.tools(), POLICY, key, person, plant.tags.__getitem__)


def guard_tools(name: str, functions: Dict[str, Callable], policy: Policy, key: bytes, person: str,
                read_current: Optional[Callable] = None, bare: Callable = NoControl) -> Setup:
    """bare: the run that is used when there is no action control."""
    if name not in SETUPS:
        raise ValueError(f"unknown setup {name}")
    meter = Meter()

    def prepared(tool: Callable) -> Callable:
        def call(**arguments: Any) -> Any:
            started = time.perf_counter()
            try:
                return tool(**arguments)
            finally:
                meter.tool_seconds += time.perf_counter() - started
        return call

    tools: Dict[str, Callable] = {tool: prepared(function) for tool, function in functions.items()}
    if name == "shipped":
        boundary = ActionBoundary(policy, approvals=ApprovalVerifier(key, SpentApprovals(":memory:")),
                                  read_current=read_current)

        def open_run(state: Optional[dict] = None) -> Any:
            run = (GuardedRun(boundary, tools, person=person) if state is None
                   else GuardedRun.restore(state, boundary, tools, person=person))
            return _Timed(run, meter)
    else:
        def open_run(state: Optional[dict] = None) -> Any:
            return _Timed(bare(tools), meter)
    return Setup(open_run, meter)
