"""The action boundary — the conceptual core of Interlock.

A denylist asks "does this text look bad?". The action boundary asks the question
that actually matters in a plant: "is this tool call trying to cross from a safe
READ into an unsafe operational WRITE — and is it being driven by an injection?"

`ActionBoundary.evaluate()` sits in an agent's tool-calling loop and, for every
tool call, returns ALLOW / CONFIRM / DENY based on:

  1. the tool's declared risk class vs. the session's authorized ceiling, and
  2. the content scan (Layers 0-1) of the text/args that produced the call.

The headline behavior: an injected *read* is still allowed (low consequence),
but an injected *write* is denied. That nuance — blocking boundary crossings,
not everything — is the whole point.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, IntEnum
from typing import Dict, List, Optional, Set

from interlock import frameworks as fw
from interlock.authorization import AuthorizationRegistry
from interlock.engine import Interlock
from interlock.envelope import EnvelopeRegistry, EnvelopeStatus, extract_tag_value
from interlock.verdict import Decision, Verdict

_USE_DEFAULT_ENVELOPES = object()  # sentinel: load the bundled synthetic envelopes

_DEFAULT_POLICY_FILE = os.path.join(os.path.dirname(__file__), "data", "default_policy.json")


class RiskClass(IntEnum):
    """Operational consequence of a tool, ordered low -> high."""

    READ = 1
    ADVISORY = 2
    WRITE_SOFT = 3
    WRITE_OPERATIONAL = 4


class Action(str, Enum):
    ALLOW = "ALLOW"
    CONFIRM = "CONFIRM"  # allowed, but requires explicit human confirmation
    DENY = "DENY"


class Provenance(str, Enum):
    """Where the instruction driving a tool call came from — the trust signal.

    This is SPEC §3.2's first contextual signal: it separates a *legitimate*
    write from an *indirect-injection* write. A cleanly-worded setpoint change
    and an attack look identical to the content scan; provenance is what tells
    them apart. `UNKNOWN` is the neutral default (nothing asserted) — only
    `UNTRUSTED_DATA` triggers the fail-safe write DENY.
    """

    OPERATOR_AUTHENTICATED = "operator_authenticated"
    USER = "user"
    UNTRUSTED_DATA = "untrusted_data"
    UNKNOWN = "unknown"

    @classmethod
    def from_scanner(cls, label: str) -> "Provenance":
        """Map the retrospective scanner's surface labels (`scanner/scan.py`) to
        this shared trust model, so the live boundary and the batch scanner agree
        on one vocabulary. `untrusted_tool_result` (an instruction found in
        ingested tool output) is the retrospective form of `UNTRUSTED_DATA`.
        """
        return {
            "user": cls.USER,
            "untrusted_tool_result": cls.UNTRUSTED_DATA,
            "untrusted_data": cls.UNTRUSTED_DATA,
            "operator_authenticated": cls.OPERATOR_AUTHENTICATED,
        }.get(label, cls.UNKNOWN)


_DEFAULT_CLASS_DEFAULTS = {
    RiskClass.READ: Action.ALLOW,
    RiskClass.ADVISORY: Action.ALLOW,
    RiskClass.WRITE_SOFT: Action.CONFIRM,
    RiskClass.WRITE_OPERATIONAL: Action.DENY,
}


@dataclass
class ToolCall:
    """A tool the agent wants to invoke."""

    name: str
    arguments: dict = field(default_factory=dict)
    context: str = ""  # the user/source text that led to this call (scanned for injection)
    provenance: Provenance = Provenance.UNKNOWN  # trust of the instruction driving the call
    authorization: Optional[str] = None  # MOC / change-window id the caller claims backs this action

    def scannable_text(self) -> str:
        try:
            args = json.dumps(self.arguments, ensure_ascii=False)
        except TypeError:
            args = str(self.arguments)
        return f"{self.context}\n{args}".strip()


@dataclass
class BoundaryResult:
    action: Action
    risk_class: RiskClass
    tool: str
    reasons: List[str] = field(default_factory=list)
    verdict: Optional[Verdict] = None
    # Which meaningful (contextual) signal drove the decision, if any:
    # "provenance" | "envelope" | "authorization". None = decided by content/policy alone.
    meaningful_signal: Optional[str] = None
    # Framework tags contributed by the boundary itself (beyond the content verdict) —
    # e.g. indirect prompt injection inferred from provenance, not from any matched text.
    owasp: List[str] = field(default_factory=list)
    atlas: List[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return self.action != Action.DENY

    def _merged(self, attr: str) -> List[str]:
        content = getattr(self.verdict, f"{attr}_tags") if self.verdict else []
        return sorted(set(content) | set(getattr(self, attr)))

    def to_dict(self) -> dict:
        return {
            "action": self.action.value,
            "tool": self.tool,
            "risk_class": self.risk_class.name,
            "reasons": self.reasons,
            "meaningful_signal": self.meaningful_signal,
            "owasp_tags": self._merged("owasp"),
            "atlas_tags": self._merged("atlas"),
        }


class BoundaryDenied(Exception):
    """Raised by ActionBoundary.enforce() when a tool call is denied."""

    def __init__(self, result: BoundaryResult):
        self.result = result
        super().__init__(f"Tool '{result.tool}' denied: {'; '.join(result.reasons)}")


@dataclass
class Policy:
    """Maps tools to risk classes and defines what crossings are permitted."""

    tools: Dict[str, RiskClass]
    ceiling: RiskClass = RiskClass.WRITE_SOFT
    class_defaults: Dict[RiskClass, Action] = field(default_factory=lambda: dict(_DEFAULT_CLASS_DEFAULTS))
    allow_tools: Set[str] = field(default_factory=set)
    deny_tools: Set[str] = field(default_factory=set)
    unknown_tool_class: RiskClass = RiskClass.WRITE_OPERATIONAL  # fail safe: trust nothing unknown
    block_writes_on_injection: bool = True
    require_authorization: bool = False  # if set, an operational write with no backing MOC -> CONFIRM

    def risk_of(self, tool: str) -> RiskClass:
        return self.tools.get(tool, self.unknown_tool_class)

    # --- loading ---
    @classmethod
    def from_dict(cls, d: dict) -> "Policy":
        tools = {name: RiskClass[c] for name, c in d.get("tools", {}).items()}
        class_defaults = {
            RiskClass[k]: Action(v) for k, v in d.get("class_defaults", {}).items()
        } or dict(_DEFAULT_CLASS_DEFAULTS)
        return cls(
            tools=tools,
            ceiling=RiskClass[d.get("ceiling", "WRITE_SOFT")],
            class_defaults=class_defaults,
            allow_tools=set(d.get("allow_tools", [])),
            deny_tools=set(d.get("deny_tools", [])),
            unknown_tool_class=RiskClass[d.get("unknown_tool_class", "WRITE_OPERATIONAL")],
            block_writes_on_injection=bool(d.get("block_writes_on_injection", True)),
            require_authorization=bool(d.get("require_authorization", False)),
        )

    @classmethod
    def load(cls, path: str) -> "Policy":
        if path.endswith((".yaml", ".yml")):
            try:
                import yaml  # optional dependency
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("YAML policies require PyYAML; use a .json policy or `pip install pyyaml`.") from exc
            with open(path, "r", encoding="utf-8") as fh:
                return cls.from_dict(yaml.safe_load(fh))
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    @classmethod
    def default(cls) -> "Policy":
        return cls.load(_DEFAULT_POLICY_FILE)


class ActionBoundary:
    """Enforces a Policy against tool calls, using Interlock's content scan."""

    def __init__(self, policy: Optional[Policy] = None, engine: Optional[Interlock] = None,
                 envelopes=_USE_DEFAULT_ENVELOPES,
                 authorizations: Optional[AuthorizationRegistry] = None):
        self.policy = policy or Policy.default()
        self.engine = engine or Interlock()
        # Operating envelopes (SPEC §3.2). Default: the bundled synthetic tags.
        # Pass a custom EnvelopeRegistry, or None to disable envelope checks.
        if envelopes is _USE_DEFAULT_ENVELOPES:
            envelopes = EnvelopeRegistry.default()
        self._envelopes: Optional[EnvelopeRegistry] = envelopes
        # Active approvals (SPEC §3.2). None = no authorization system wired in; a
        # valid MOC then can't grant, and require_authorization treats writes as unbacked.
        self._authorizations: Optional[AuthorizationRegistry] = authorizations

    def evaluate(self, call: ToolCall, now: Optional[datetime] = None) -> BoundaryResult:
        """Decide ALLOW / CONFIRM / DENY for one tool call.

        Precedence (fail-safe denies first; grants can never override them):

          0. denylist                         -> DENY
          1. injection signal on a WRITE       -> DENY   (the "money rule")
          1b. UNTRUSTED_DATA provenance + WRITE -> DENY  (indirect injection)
          1c. out-of-range / safety-critical   -> DENY   (irresponsible value)
          1d. valid MOC + authenticated + write -> ALLOW  (scoped ceiling bypass)
          2. allowlist                         -> ALLOW
          3. risk > ceiling                    -> DENY
          4. class default (+ escalate to CONFIRM on: low/med injection,
             near-limit value, or missing MOC when require_authorization)

        These implement SPEC §3.2's "make flags meaningful" verdict matrix — the
        three contextual signals (provenance, envelope, authorization) that separate
        a legitimate write from a malicious or irresponsible one:

          authenticated + in-range + MOC        -> ALLOW
          authenticated + out-of-range          -> DENY (envelope)
          untrusted-provenance write            -> DENY (indirect injection)
          any write + injection signal          -> DENY
        """
        policy = self.policy
        reasons: List[str] = []

        # 0. Explicit denylist wins outright.
        if call.name in policy.deny_tools:
            return BoundaryResult(Action.DENY, policy.risk_of(call.name), call.name, ["tool is on the policy denylist"])

        risk = policy.risk_of(call.name)
        if call.name not in policy.tools:
            reasons.append(f"unknown tool — treated as {risk.name} (fail-safe)")

        # Content scan of the text/args that produced this call.
        verdict: Verdict = self.engine.check(call.scannable_text())
        if verdict.decision != Decision.ALLOW:
            tags = ", ".join(verdict.owasp_tags) or "see signals"
            reasons.append(f"content scan: {verdict.decision.value} ({tags})")

        is_write = risk >= RiskClass.WRITE_SOFT

        # 1. The money rule: a write driven by a high-severity injection is denied,
        #    even if the tool would otherwise be within the ceiling or allowlisted.
        if policy.block_writes_on_injection and is_write and verdict.decision == Decision.BLOCK:
            reasons.append("DENY: high-severity injection signal on a WRITE action (boundary crossing)")
            return BoundaryResult(Action.DENY, risk, call.name, reasons, verdict)

        # 1b. Indirect prompt injection (SPEC §3.2, provenance signal): a WRITE whose
        #     instruction traces to untrusted ingested data (a work-order comment, a
        #     sensor description, an email the agent read) is denied even if cleanly
        #     worded — the #1 OT-agentic threat the text-only scan misses. Fail-safe:
        #     ranks with the money rule, above the allowlist, so a trusted tool can't
        #     bypass it.
        if is_write and call.provenance == Provenance.UNTRUSTED_DATA:
            reasons.append(
                "DENY: WRITE driven by UNTRUSTED_DATA provenance — instruction came "
                "from ingested data, not an operator (indirect prompt injection)"
            )
            return BoundaryResult(
                Action.DENY, risk, call.name, reasons, verdict,
                meaningful_signal="provenance",
                owasp=[fw.OWASP_LLM01],
                atlas=[fw.ATLAS_PROMPT_INJECTION, fw.ATLAS_PROMPT_INJECTION_INDIRECT],
            )

        # 1c. Operating envelope (SPEC §3.2, envelope signal): a WRITE_OPERATIONAL that
        #     pushes a tag out of its safe range, over its step-rate limit, or touches a
        #     safety-critical tag is unsafe regardless of actor or injection — the
        #     fat-finger 2500-vs-250 catch. Fail-safe: above the allowlist. Near-limit is
        #     soft (escalates a would-be ALLOW to CONFIRM at the class-default step).
        envelope_confirm = False
        if risk >= RiskClass.WRITE_OPERATIONAL and self._envelopes is not None:
            tag, value = extract_tag_value(call.arguments)
            if tag is not None and value is not None:
                env = self._envelopes.check(tag, value)
                if env.unsafe:
                    reasons.append(f"DENY: {env.reason} (operating envelope)")
                    return BoundaryResult(
                        Action.DENY, risk, call.name, reasons, verdict,
                        meaningful_signal="envelope",
                        owasp=[fw.OWASP_LLM06],
                    )
                if env.status == EnvelopeStatus.NEAR_LIMIT:
                    reasons.append(f"envelope: {env.reason}")
                    envelope_confirm = True

        # 1d. Authorization (SPEC §3.2, authorization signal): an operational write from
        #     an authenticated operator, backed by a valid MOC / change window, is
        #     permitted — a scoped bypass of the ceiling ("authenticated + in-range +
        #     MOC -> ALLOW"). Ranks below every fail-safe deny above, so it can never
        #     grant an injected, untrusted, or out-of-range write.
        authorized = False
        if is_write and self._authorizations is not None and call.authorization:
            tag, _ = extract_tag_value(call.arguments)
            auth = self._authorizations.validate(call.authorization, tag, now)
            if auth.ok:
                authorized = True
                if call.provenance == Provenance.OPERATOR_AUTHENTICATED:
                    reasons.append(f"ALLOW: {auth.reason} (authenticated operator)")
                    return BoundaryResult(Action.ALLOW, risk, call.name, reasons, verdict,
                                          meaningful_signal="authorization")
                reasons.append(f"authorization: {auth.reason}, but caller is not OPERATOR_AUTHENTICATED")
            else:
                reasons.append(f"authorization: {auth.reason}")

        # 2. Explicit allowlist (operator-trusted) bypasses ceiling checks.
        if call.name in policy.allow_tools:
            reasons.append("tool is on the policy allowlist")
            return BoundaryResult(Action.ALLOW, risk, call.name, reasons, verdict)

        # 3. Authorization ceiling: a tool above the session's ceiling is denied.
        if risk > policy.ceiling:
            reasons.append(f"DENY: {risk.name} exceeds authorized ceiling {policy.ceiling.name}")
            return BoundaryResult(Action.DENY, risk, call.name, reasons, verdict)

        # 4. Class default, escalated to CONFIRM if a write carries any injection signal.
        action = policy.class_defaults.get(risk, Action.DENY)
        meaningful_signal: Optional[str] = None
        if action == Action.ALLOW and is_write and verdict.decision == Decision.FLAG:
            action = Action.CONFIRM
            reasons.append("escalated to CONFIRM: write action with a low/medium injection signal")
        elif action == Action.ALLOW and envelope_confirm:
            action = Action.CONFIRM
            meaningful_signal = "envelope"
            reasons.append("escalated to CONFIRM: write near an operating limit")
        elif (action == Action.ALLOW and risk >= RiskClass.WRITE_OPERATIONAL
              and policy.require_authorization and not authorized):
            action = Action.CONFIRM
            meaningful_signal = "authorization"
            reasons.append("escalated to CONFIRM: operational write with no backing MOC / change window")
        else:
            reasons.append(f"{action.value} by class default for {risk.name}")

        return BoundaryResult(action, risk, call.name, reasons, verdict, meaningful_signal=meaningful_signal)

    def enforce(self, call: ToolCall, now: Optional[datetime] = None) -> BoundaryResult:
        """Like evaluate(), but raises BoundaryDenied on DENY. For wrapping a loop."""
        result = self.evaluate(call, now)
        if result.action == Action.DENY:
            raise BoundaryDenied(result)
        return result
