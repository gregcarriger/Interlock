"""A guard in front of an MCP server. MCP clients connect to it as they would to the server itself.

    MCP client --token for the guard--> guard --the guard's own token--> MCP server
                                          |
                                          +-- registry, approved tools, approvals, limits, audit log

An MCP server never sees what the user typed or what else the agent has read. So the guard treats every
call as if outside text had led to it. A read runs if the user and the agent may use it. A write also
needs an approval that a person asked for in the approval service. The agent cannot ask for one.

Nothing runs unless its decision is in the audit log first.

Needs: pip install "interlock-ot[mcp]"
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import anyio
import anyio.from_thread
import anyio.to_thread
from mcp import types
from mcp.client.client import Client
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.lowlevel.server import Server
from opentelemetry import metrics, trace

from interlock import strictjson
from interlock.approval import ApprovalVerifier
from interlock.audit import AuditError, AuditLog, redact
from interlock.boundary import ActionBoundary, BoundaryDenied, Policy, RiskClass
from interlock.engine import Interlock
from interlock.envelope import EnvelopeRegistry
from interlock.registry import Refusal, Registry
from interlock.runtime import GuardedRun
from interlock.schema import SchemaError

ASK_A_PERSON = ("this change needs an approval. The person must ask for it in the approval service. "
                "You cannot ask for it, and trying again will not help")
NOT_RECORDED = Refusal("audit", "the audit log is not available, so nothing may run")
_RULES = {"schema": "arguments", "envelope": "limits", "authorization": "approval", "provenance": "approval"}
REASONS = ("agent", "approval", "approval_service", "arguments", "audit", "kill_switch", "limits", "permission", "registry",
           "server", "text", "tool_changed", "tool_unknown", "user")

_log = logging.getLogger("interlock.guard")


def make_instruments(meter: Any) -> tuple:
    """The buckets matter: the usual ones start at 5, which is far too coarse for a time in seconds."""
    return (meter.create_counter("interlock.decisions", unit="{decision}", description="Tool calls decided by the guard"),
            meter.create_histogram("interlock.check.duration", unit="s",
                                   description="Time the guard added to one tool call, without the tool itself",
                                   explicit_bucket_boundaries_advisory=[
                                       0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10]))


_decisions, _duration = make_instruments(metrics.get_meter("interlock"))


# --- which tools were approved, and in which wording ---
def definition(tool: types.Tool) -> dict:
    """Everything the server says about a tool. A model reads all of it, so all of it counts."""
    return tool.model_dump(mode="json", by_alias=True, exclude_none=True)


async def all_tools(client: Client) -> List[types.Tool]:
    tools, cursor = [], None
    for _ in range(100):  # a server that never ends its list must not hang the guard
        page = await client.list_tools(cursor=cursor, cache_mode="refresh")
        tools += page.tools
        cursor = page.next_cursor
        if cursor is None:
            break
    if len({tool.name for tool in tools}) != len(tools):
        raise ValueError("the server lists two tools with one name")
    return tools


class ApprovedTools:
    """The definitions a person has read and approved, whole and readable, in one JSON file."""

    def __init__(self, path: str):
        self._tools: Dict[str, dict] = strictjson.load(path)

    def problem(self, name: str, offered: List[types.Tool]) -> Optional[Refusal]:
        now = next((definition(tool) for tool in offered if tool.name == name), None)
        if name not in self._tools:
            return Refusal("tool_unknown", "nobody has approved this tool")
        if now is None:
            return Refusal("tool_changed", "the server no longer offers this tool")
        # Compared as text, because Python calls 1 and true equal.
        changed = sorted(k for k in {*now, *self._tools[name]}
                         if json.dumps(now.get(k), sort_keys=True) != json.dumps(self._tools[name].get(k), sort_keys=True))
        if changed:
            return Refusal("tool_changed", f"the tool has changed since a person approved it ({', '.join(changed)})")
        return None

    def as_approved(self, name: str) -> types.Tool:
        return types.Tool.model_validate(self._tools[name])

    @staticmethod
    def write(path: str, tools: List[types.Tool]) -> None:
        text = json.dumps({tool.name: definition(tool) for tool in tools}, indent=1, sort_keys=True)
        Path(path).write_text(text + "\n", encoding="utf-8")


# --- the guard ---
@dataclass
class Call:
    """One tool call on its way through the guard."""

    person: Optional[str]
    agent: Optional[str]
    tool: str
    arguments: Any
    sent: bool = False  # has the server behind the guard been asked to do it?
    tool_seconds: float = 0.0
    result: Optional[types.CallToolResult] = None
    finished: bool = False  # the tool answered and the answer has been dealt with
    started: float = field(default_factory=time.perf_counter)


class McpGuard:
    def __init__(self, upstream: Callable[[], Client], policy: Policy, registry: Registry, approved: ApprovedTools,
                 audit: AuditLog, verifier: ApprovalVerifier, find_approvals: Callable[[str, str, dict], List[str]],
                 limits: Optional[EnvelopeRegistry] = None, value_tool: str = "read_tag", longest: float = 30.0):
        """upstream: opens a connection to the real server, with the guard's own credentials.
        find_approvals(person, tool, arguments): signed approvals for exactly this call.
        value_tool: the server's tool that returns a tag's present value, for the step limit.
        longest: seconds that the server may take for one answer, however slowly it sends it."""
        self._upstream, self._policy, self._registry, self._approved = upstream, policy, registry, approved
        self._audit, self._verifier, self._find, self._value_tool = audit, verifier, find_approvals, value_tool
        self._limits, self._engine = limits or EnvelopeRegistry.default(), Interlock()
        self._longest = longest
        # One change at a time, from the check to the end of the change. Otherwise two approved changes could each be
        # checked against the old value and together pass the step limit.
        self._one_write = anyio.Lock()
        registry.expect(name for schema in policy.schemas.values() for name in schema.args)
        for name in policy.tools:  # start at zero, or an alert would miss the first refusals after a restart
            if policy.risk_of(name) >= RiskClass.WRITE_SOFT:
                for rule in REASONS:
                    _decisions.add(0, self._facts(name, rule))
        self.server: Server = Server("interlock-guard", on_list_tools=self._list, on_call_tool=self._handle)

    @staticmethod
    def _who() -> "tuple[Optional[str], Optional[str]]":
        token = get_access_token()  # set by the SDK after the token has been checked
        return (token.subject, token.client_id) if token else (None, None)

    async def _list(self, _context: Any, _params: Any) -> types.ListToolsResult:
        """Only what this user and agent may use, in the wording that was approved."""
        person, agent = self._who()
        if self._registry.refusal(person, agent):
            return types.ListToolsResult(tools=[])
        async with self._upstream() as client:
            with anyio.fail_after(self._longest):
                offered = await all_tools(client)
        return types.ListToolsResult(tools=[
            self._approved.as_approved(name) for name in sorted(self._policy.tools)
            if not self._registry.refusal(person, agent, name) and not self._approved.problem(name, offered)])

    async def _handle(self, _context: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        call = Call(*self._who(), params.name, params.arguments or {})
        try:
            refusal = await self._check_and_run(call)
        except Exception as exc:  # the server is away or its answer made no sense, or a disk is full
            refusal = None
            while getattr(exc, "exceptions", None):  # the reason, not the group around it
                exc = exc.exceptions[0]
            if not call.finished:  # after that, only closing the connection can fail, and the answer still stands
                refusal = Refusal("server", (
                    f"the server behind the guard failed ({type(exc).__name__}). If this was a change, it may have "
                    "happened: check before doing anything else") if call.sent else
                    f"something that the guard needs has failed ({type(exc).__name__}), so nothing was changed")
        self._measure(call, refusal)
        if refusal is None:
            return call.result
        if refusal.rule != "audit":
            try:
                self._record(call, "FAILED" if call.sent else "DENY", refusal.rule, refusal.reason)
            except AuditError:
                pass  # refused either way
        return types.CallToolResult(content=[types.TextContent(type="text", text=f"REFUSED: {refusal.reason}")],
                                    is_error=True)

    async def _check_and_run(self, call: Call) -> Optional[Refusal]:
        schema = self._policy.schemas.get(call.tool)
        refusal = self._registry.refusal(call.person, call.agent, call.tool)
        if refusal:
            return refusal
        if schema is None:
            return Refusal("tool_unknown", "the policy does not know this tool")
        try:
            arguments = schema.validate(call.arguments)
        except SchemaError as exc:
            return Refusal("arguments", str(exc))
        async with self._upstream() as client:
            with anyio.fail_after(self._longest):
                offered = await all_tools(client)
            refusal = self._approved.problem(call.tool, offered)
            if refusal:
                return refusal
            # The registry is asked again in there, right before the action, so a stop during the steps above still counts.
            is_write = self._policy.risk_of(call.tool) >= RiskClass.WRITE_SOFT
            async with self._one_write if is_write else contextlib.nullcontext():
                return await anyio.to_thread.run_sync(partial(self._run, client, offered, call, schema, arguments))

    async def _ask(self, client: Client, tool: str, arguments: dict) -> types.CallToolResult:
        with anyio.fail_after(self._longest):
            return await client.call_tool(tool, arguments)

    def _run(self, client: Client, offered: List[types.Tool], call: Call, schema: Any,
             arguments: dict) -> Optional[Refusal]:
        """In a worker thread, because the checks are ordinary code that may wait for a disk."""
        approval, checked = None, None

        def tool(**exact: Any) -> Any:
            refusal = self._registry.refusal(call.person, call.agent, call.tool, exact, schema.args)
            if refusal:
                raise Stopped(refusal)
            self._record(call, "ALLOW", "approval" if approval else "read", checked.reasons[-1], checked.approval_id)
            started, call.sent = time.perf_counter(), True
            try:
                call.result = anyio.from_thread.run(self._ask, client, call.tool, exact)
            finally:
                call.tool_seconds += time.perf_counter() - started

        def present_value(tag: str) -> float:
            if self._approved.problem(self._value_tool, offered):
                raise ValueError("the tool that gives the present value is not the one that was approved")
            result = anyio.from_thread.run(self._ask, client, self._value_tool, {"tag": tag})
            if result.is_error:
                raise ValueError("no value")
            return float(strictjson.loads(result.content[0].text))

        boundary = ActionBoundary(self._policy, self._engine, self._limits, self._verifier, present_value)
        run = GuardedRun(boundary, {call.tool: tool}, person=call.person)
        run.add_untrusted_text("whatever the agent has read before this call", "")
        try:
            # Permission first: someone who may not do this should not learn whether it was approved.
            refusal = self._registry.refusal(call.person, call.agent, call.tool, arguments, schema.args)
            if refusal:
                return refusal
            if self._policy.risk_of(call.tool) >= RiskClass.WRITE_SOFT:
                try:
                    found = self._find(call.person, call.tool, arguments)
                except Exception as exc:
                    return Refusal("approval_service", f"the approval service is not available ({type(exc).__name__})")
                if not found:
                    return Refusal("approval", ASK_A_PERSON)
                # The first one that still works. If none does, the last one says why.
                for approval in found:
                    checked = run.check(call.tool, arguments, approval)
                    if checked.allowed:
                        break
            else:
                checked = run.check(call.tool, arguments)
            run.execute(call.tool, arguments, approval)
        except Stopped as stopped:
            return stopped.refusal
        except AuditError:
            return NOT_RECORDED
        except BoundaryDenied as denied:
            result = denied.result
            return Refusal(_RULES.get(result.meaningful_signal or "", "text"), result.reasons[-1])
        if approval:
            try:
                self._record(call, "FAILED" if call.result.is_error else "DONE", "approval", "", checked.approval_id)
            except AuditError:  # it did run, so saying "refused" would be a lie. The log holds the ALLOW before it
                _log.error("a change ran, but its outcome could not be recorded: %s", call.tool)
        call.finished = True
        return None

    # --- writing down and measuring ---
    def _record(self, call: Call, decision: str, rule: str, reason: str, approval_id: Optional[str] = None) -> None:
        span = trace.get_current_span().get_span_context()
        self._audit.append(
            person=call.person, agent=call.agent, tool=call.tool if call.tool in self._policy.tools else "[unknown]",
            arguments=redact(self._policy.schemas.get(call.tool), call.arguments), decision=decision, rule=rule,
            # A complaint about arguments can quote them. The rule already says what was wrong.
            reason="" if rule == "arguments" else reason, approval_id=approval_id,
            trace_id=trace.format_trace_id(span.trace_id) if span.is_valid else None)

    def _measure(self, call: Call, refusal: Optional[Refusal]) -> None:
        """No person, argument or free text: metrics are kept long and seen by many."""
        facts = self._facts(call.tool, refusal.rule if refusal else None)
        _decisions.add(1, facts)
        _duration.record(max(0.0, time.perf_counter() - call.started - call.tool_seconds), facts)
        span = trace.get_current_span()
        span.set_attributes(facts)
        if facts["gen_ai.tool.name"] == "unknown":  # the SDK put the caller's own words here
            span.update_name("tools/call unknown")

    def _facts(self, tool: str, rule: Optional[str]) -> dict:
        known = tool in self._policy.tools
        return {"interlock.decision": "deny" if rule else "allow", "interlock.rule": rule or "allowed",
                "interlock.write": known and self._policy.risk_of(tool) >= RiskClass.WRITE_SOFT,
                "gen_ai.tool.name": tool if known else "unknown"}


class Stopped(Exception):
    """Permission was taken away between the first check and the action."""

    def __init__(self, refusal: Refusal):
        self.refusal = refusal
        super().__init__(refusal.reason)
