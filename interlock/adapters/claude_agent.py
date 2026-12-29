"""Claude Agent SDK adapter: the SDK runs the loop, and only guarded tools exist in it.

The SDK is Claude Code as a library, so by default it can run shell commands and edit
files. Here every built-in tool is off, and the check sits inside each tool that is left:
whatever the SDK's own permission settings decide, a tool cannot run without Interlock.

When an action needs a person, the turn ends and `state()` can be saved. After an approval
the application runs that exact action itself, then tells Claude the result. Claude does
not get to send it again with other arguments.

Needs: pip install "interlock-ot[claude]"
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import asdict
from typing import Any, Callable, List, Mapping, Optional

from claude_agent_sdk import (ClaudeAgentOptions, HookMatcher, RateLimitEvent, ResultError, ResultMessage,
                              StreamEvent, create_sdk_mcp_server, query, tool)

from interlock.agent import Attempt, Limits, Outcome, Usage, carry_out, read_decision, refusal
from interlock.boundary import Action
from interlock.schema import ToolSchema

_SERVER = "plant"
_PREFIX = f"mcp__{_SERVER}__"


class PlanLimit(RuntimeError):
    """A Claude plan's limit is used up, or usage beyond it is being billed."""


class ClaudeAgent:
    def __init__(self, open_run: Callable[[Optional[dict]], Any], descriptions: Mapping[str, str],
                 schemas: Mapping[str, ToolSchema], *, folder: str, system: str,
                 model: str = "claude-opus-5-6", effort: str = "medium", limits: Limits = Limits(),
                 env: Optional[Mapping[str, str]] = None, state: Optional[dict] = None,
                 login: Optional[str] = None):
        """folder: an empty private folder for the SDK's own files, kept for as long as a run may
        be resumed. It replaces ~/.claude, so the user's settings and login are not used: set
        ANTHROPIC_API_KEY. state: what `state()` returned, to continue a saved run.

        login: for your own checks only, a private folder where you have signed in to Claude Code
        with your own plan. It is used instead of `folder` for the SDK's files. A product needs
        an API key: Anthropic does not allow offering a claude.ai sign-in to other people."""
        self._open_run, self._descriptions, self._schemas = open_run, dict(descriptions), schemas
        self._folder, self._system, self._model, self._effort = folder, system, model, effort
        self._limits, self._env, self._login = limits, dict(env or {}), login
        self.plan_status: Any = None  # the plan's last limit report, if a plan is used
        saved = state or {"run": None, "pending": None, "session": None, "usage": asdict(Usage()), "attempts": []}
        self._run = open_run(saved["run"])  # raises if the saved run belongs to someone else
        self._pending: Optional[dict] = saved["pending"]  # {"name", "arguments", "request"}
        self._session: Optional[str] = saved["session"]
        self._usage, self._attempts = Usage(**saved["usage"]), list(saved["attempts"])
        self._one_at_a_time = asyncio.Lock()

    def state(self) -> dict:
        """What must survive a restart, as plain data. Keep it where the agent cannot write."""
        return {"run": self._run.state(), "pending": self._pending, "session": self._session,
                "usage": asdict(self._usage), "attempts": list(self._attempts)}

    # --- for the application ---
    async def start(self, task: str) -> Outcome:
        if self._session or self._attempts or self._pending:
            raise ValueError("this agent has already been used")
        self._run.add_user_text(task)
        return await self._turn(task)

    async def resume(self, decision: Mapping[str, str]) -> Outcome:
        """decision: {"approval": token} or {"declined": why}. Anything else counts as no."""
        if self._pending is None:
            raise ValueError("this agent is not waiting for a person")
        call, self._pending = self._pending, None
        token, no = read_decision(decision)
        attempt = (refusal(call["name"], call["arguments"], no) if token is None
                   else carry_out(self._run, call["name"], call["arguments"], token))
        self._note(attempt)
        return await self._turn(f"The waiting {call['name']} call was decided. Result: {attempt.for_model()}\n"
                                "Continue, then answer in a few sentences.")

    # --- the guard, inside each tool ---
    def _note(self, attempt: Attempt) -> None:
        attempt.output = None if attempt.output is None else str(attempt.output)  # plain data only
        self._attempts.append(asdict(attempt))

    async def _call(self, name: str, arguments: Any) -> dict:
        async with self._one_at_a_time:  # Claude may send several calls at once
            over = self._usage.over(self._limits)
            if self._pending is not None:
                attempt = refusal(name, arguments, "another action is waiting for a person")
            elif over:
                attempt = refusal(name, arguments, over)
            else:
                review = self._run.review(name, arguments)
                if review.action is Action.CONFIRM:
                    self._pending = {"name": name, "arguments": review.request["arguments"],
                                     "request": review.request}
                    return _text("WAITING: a person must approve this. Stop here.")
                attempt = (carry_out(self._run, name, arguments) if review.action is Action.ALLOW
                           else refusal(name, arguments, review.reason))
            self._note(attempt)
            return _text(attempt.for_model(), is_error=attempt.outcome != "ran")

    def _tools(self) -> list:
        def guarded(name: str):
            async def handler(arguments: Any) -> dict:
                return await self._call(name, arguments)
            return tool(name, self._descriptions[name], self._schemas[name].json_schema())(handler)
        return [guarded(name) for name in self._descriptions]

    # --- locking down the SDK ---
    async def _only_our_tools(self, event: Any, _id: Any, _context: Any) -> dict:
        """A second lock. Hooks see every call, including ones the permission rules would allow."""
        stop = await self._stop_if_waiting(event, _id, _context)
        if not stop and event["tool_name"] in {_PREFIX + name for name in self._descriptions}:
            return {}
        return {**stop, "hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": stop.get("stopReason", "not a guarded tool")}}

    async def _stop_if_waiting(self, _event: Any, _id: Any, _context: Any) -> dict:
        """Ends the turn. The SDK obeys this after a successful call but not after a refused
        one, so the hook that runs before each call asks here too."""
        if self._pending is not None or self._usage.over(self._limits):
            return {"continue_": False, "stopReason": "waiting for a person, or out of budget"}
        return {}

    def options(self) -> ClaudeAgentOptions:
        limits, used = self._limits, self._usage
        return ClaudeAgentOptions(
            tools=[],  # no built-in tools: no shell, files, web or subagents
            mcp_servers={_SERVER: create_sdk_mcp_server(_SERVER, tools=self._tools())},
            strict_mcp_config=True,  # and no other tool servers from this computer or account
            allowed_tools=[_PREFIX + name for name in self._descriptions],
            permission_mode="dontAsk",  # anything not listed is denied
            setting_sources=[],  # no user or project settings, hooks, skills or instruction files
            verbatim_prompts=True,  # no "@file" reading and no "/command" in prompt text
            hooks={"PreToolUse": [HookMatcher(hooks=[self._only_our_tools], on_failure="block")],
                   "PostToolUse": [HookMatcher(hooks=[self._stop_if_waiting])]},
            system_prompt=self._system, model=self._model, effort=self._effort, cwd=self._folder,
            resume=self._session, include_partial_messages=True,  # for exact token counts
            max_turns=max(int(limits.steps - used.steps), 1),
            max_budget_usd=max(limits.cost_usd - used.cost_usd, 0.0001),
            env={**self._env, "CLAUDE_CONFIG_DIR": self._login or self._folder, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                 "ENABLE_CLAUDEAI_MCP_SERVERS": "false"})

    # --- one turn ---
    async def _turn(self, prompt: str) -> Outcome:
        over, result = self._usage.over(self._limits), None
        if over is None:
            started = time.monotonic()
            try:
                result = await asyncio.wait_for(self._listen(prompt), self._limits.seconds - self._usage.seconds)
            except asyncio.TimeoutError:
                pass
            self._usage.seconds += time.monotonic() - started
            # With no final report the cost is unknown, and an unknown cost counts as over the limit.
            cost = result.total_cost_usd if result is not None else None
            self._usage.cost_usd += math.nan if cost is None else cost
            over = self._usage.over(self._limits)
        if self._pending is not None:
            return self._outcome("waiting", request=self._pending["request"])
        if over or result is None or result.is_error or result.subtype != "success":
            return self._outcome("stopped", f"Stopped: {over or getattr(result, 'subtype', 'no result')}.")
        return self._outcome("done", result.result or "")

    async def _listen(self, prompt: str) -> Optional[ResultMessage]:
        result = None
        try:
            async for message in query(prompt=prompt, options=self.options()):
                if isinstance(message, StreamEvent):
                    self._count(message.event)
                elif isinstance(message, RateLimitEvent):
                    self._heed(message.rate_limit_info)
                elif isinstance(message, ResultMessage):
                    result, self._session = message, message.session_id
        except ResultError:  # follows a result that reports an error, such as a limit
            if result is None:
                raise
        return result

    def _heed(self, status: Any) -> None:
        """Stops at once when the plan is used up. Beyond that point, usage may cost money."""
        self.plan_status = status
        if status.status == "rejected" or status.rate_limit_type == "overage" or status.raw.get("isUsingOverage"):
            raise PlanLimit("the Claude plan's limit has been reached")

    def _count(self, event: dict) -> None:
        if event["type"] == "message_start":
            usage = event["message"]["usage"]
            self._usage.steps += 1
            self._usage.tokens += sum(usage.get(k) or 0 for k in (
                "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        elif event["type"] == "message_delta":
            self._usage.tokens += event["usage"].get("output_tokens") or 0

    def _outcome(self, status: str, answer: str = "", request: Optional[dict] = None) -> Outcome:
        attempts: List[dict] = list(self._attempts)
        return Outcome(status, answer, request, attempts, Usage(**asdict(self._usage)))


def _text(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "is_error": is_error}
