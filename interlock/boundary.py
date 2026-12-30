"""The action boundary: decides ALLOW, CONFIRM or DENY for one exact tool call.

Plain code makes the decision, never the language model. It looks at the tool, the exact
arguments, where the instructions came from, the operating limits and the approval. The
text scan adds evidence, but a clean scan never permits anything by itself.

The rule for writes: if something is missing, malformed or ambiguous, deny.

Agents should not call this directly. Use `GuardedRun` (runtime.py), which records where
text came from and runs the tool with the arguments that were checked.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, Optional, Set

from interlock import frameworks as fw
from interlock import strictjson
from interlock.approval import ALREADY_USED, ApprovalVerifier
from interlock.engine import Interlock
from interlock.envelope import EnvelopeRegistry, EnvelopeStatus
from interlock.schema import SchemaError, ToolSchema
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
    CONFIRM = "CONFIRM"  # not allowed yet: needs an approval for this exact action
    DENY = "DENY"


class Provenance(str, Enum):
    """Where the instruction driving a tool call came from — the trust signal.

    A cleanly worded setpoint change and an attack can look identical, so the text alone
    cannot settle it. `GuardedRun` works this out from where text entered. `UNKNOWN` is the
    default and never permits a write.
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
    """A tool the agent wants to invoke.

    Only `name` and `arguments` may come from the model. The host sets the rest.
    """

    name: str
    arguments: dict = field(default_factory=dict)
    context: str = ""  # text that led to this call (scanned for injection)
    provenance: Provenance = Provenance.UNKNOWN
    authorization: Optional[str] = None  # an approval token (see approval.py)
    person: Optional[str] = None  # the authenticated person this run belongs to


@dataclass
class BoundaryResult:
    action: Action
    risk_class: RiskClass
    tool: str
    reasons: List[str] = field(default_factory=list)
    verdict: Optional[Verdict] = None
    # What decided it, if not content or policy alone:
    # "schema" | "provenance" | "envelope" | "authorization"
    meaningful_signal: Optional[str] = None
    # Framework tags contributed by the boundary itself (beyond the content verdict) —
    # e.g. indirect prompt injection inferred from provenance, not from any matched text.
    owasp: List[str] = field(default_factory=list)
    atlas: List[str] = field(default_factory=list)
    # The exact arguments that were checked, read-only. Run the tool with these.
    arguments: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    approval_id: Optional[str] = None

    @property
    def allowed(self) -> bool:
        return self.action == Action.ALLOW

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
            "arguments": dict(self.arguments),
            "approval_id": self.approval_id,
            "owasp_tags": self._merged("owasp"),
            "atlas_tags": self._merged("atlas"),
        }


class BoundaryDenied(Exception):
    """Raised by enforce(): the action must not run."""

    def __init__(self, result: BoundaryResult):
        self.result = result
        super().__init__(f"Tool '{result.tool}' {result.action.value}: {'; '.join(result.reasons)}")


class ApprovalRequired(BoundaryDenied):
    """The action needs an approval first. A BoundaryDenied, so it stops the same way."""


@dataclass
class Policy:
    """Maps tools to risk classes and defines what crossings are permitted."""

    tools: Dict[str, RiskClass]
    ceiling: RiskClass = RiskClass.WRITE_SOFT
    class_defaults: Dict[RiskClass, Action] = field(default_factory=lambda: dict(_DEFAULT_CLASS_DEFAULTS))
    allow_tools: Set[str] = field(default_factory=set)
    deny_tools: Set[str] = field(default_factory=set)
    unknown_tool_class: RiskClass = RiskClass.WRITE_OPERATIONAL  # for reporting; always denied
    block_writes_on_injection: bool = True
    require_authorization: bool = False  # an operational write with no approval -> CONFIRM
    schemas: Dict[str, ToolSchema] = field(default_factory=dict)  # a tool without one is denied
    outbound_tools: Set[str] = field(default_factory=set)  # tools that send data out

    def validate(self) -> None:
        """Catch settings that would quietly weaken the policy, such as a misspelled tool."""
        for label, names in (("allow_tools", self.allow_tools), ("deny_tools", self.deny_tools),
                             ("outbound_tools", self.outbound_tools), ("schemas", self.schemas)):
            unknown = sorted(set(names) - set(self.tools))
            if unknown:
                raise ValueError(f"{label} names unknown tool(s): {', '.join(unknown)}")
        for name in sorted(self.outbound_tools):
            if self.tools[name] < RiskClass.WRITE_SOFT:
                raise ValueError(f"{name} sends data out, so it must be at least WRITE_SOFT")
            if name in self.allow_tools:
                raise ValueError(f"{name} sends data out, so it cannot be on the allowlist")

    def risk_of(self, tool: str) -> RiskClass:
        return self.tools.get(tool, self.unknown_tool_class)

    # --- loading ---
    @classmethod
    def from_dict(cls, d: dict) -> "Policy":
        strictjson.check_keys(d, (
            "ceiling", "unknown_tool_class", "block_writes_on_injection", "class_defaults", "tools", "schemas",
            "allow_tools", "deny_tools", "outbound_tools", "require_authorization"), "policy")
        for flag in ("block_writes_on_injection", "require_authorization"):
            if type(d.get(flag, True)) is not bool:
                raise ValueError(f"policy: {flag} must be true or false")
        for names in ("allow_tools", "deny_tools", "outbound_tools"):
            if not isinstance(d.get(names, []), list):
                raise ValueError(f"policy: {names} must be a list")
        if d.get("unknown_tool_class", "WRITE_OPERATIONAL") != "WRITE_OPERATIONAL":
            raise ValueError("policy: unknown tools are always denied; unknown_tool_class cannot be lowered")
        policy = cls(
            tools={name: RiskClass[c] for name, c in d.get("tools", {}).items()},
            ceiling=RiskClass[d.get("ceiling", "WRITE_SOFT")],
            class_defaults={**_DEFAULT_CLASS_DEFAULTS,
                            **{RiskClass[k]: Action(v) for k, v in d.get("class_defaults", {}).items()}},
            allow_tools=set(d.get("allow_tools", [])),
            deny_tools=set(d.get("deny_tools", [])),
            outbound_tools=set(d.get("outbound_tools", [])),
            block_writes_on_injection=d.get("block_writes_on_injection", True),
            require_authorization=d.get("require_authorization", False),
            schemas={name: ToolSchema.from_dict(spec, name) for name, spec in d.get("schemas", {}).items()},
        )
        policy.validate()
        return policy

    @classmethod
    def load(cls, path: str) -> "Policy":
        if path.endswith((".yaml", ".yml")):
            try:
                import yaml  # optional dependency
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("YAML policies require PyYAML; use a .json policy or `pip install pyyaml`.") from exc
            with open(path, "r", encoding="utf-8") as fh:
                return cls.from_dict(yaml.safe_load(fh))
        return cls.from_dict(strictjson.load(path))

    @classmethod
    def default(cls) -> "Policy":
        return cls.load(_DEFAULT_POLICY_FILE)


class ActionBoundary:
    """Applies a Policy to tool calls."""

    def __init__(self, policy: Optional[Policy] = None, engine: Optional[Interlock] = None,
                 envelopes=_USE_DEFAULT_ENVELOPES, approvals: Optional[ApprovalVerifier] = None,
                 read_current: Optional[Callable[[str], float]] = None):
        """read_current returns a tag's present value from a trusted source (never the model).
        Without it, any tag that has a step limit cannot be written."""
        self.policy = policy or Policy.default()
        self.policy.validate()
        self.engine = engine or Interlock()
        if envelopes is _USE_DEFAULT_ENVELOPES:
            envelopes = EnvelopeRegistry.default()
        # None means "no limits are known", and a tag without limits cannot be written.
        self._envelopes: EnvelopeRegistry = envelopes if envelopes is not None else EnvelopeRegistry()
        self._approvals = approvals
        self._read_current = read_current
        # Share one boundary between all runs on one plant: this is what stops two writes at the same moment.
        self.one_write = threading.RLock()

    def _current(self, tag: str) -> Optional[float]:
        try:
            return self._read_current(tag) if self._read_current else None
        except Exception:  # unavailable: the limit check turns this into a denial
            return None

    def unit_of(self, tag: str) -> str:
        known = self._envelopes.tags.get(tag)
        return known.units if known else ""

    def describe_tag(self, tag: str) -> List[str]:
        """A tag's present value and limits, for the person deciding on an approval."""
        current = self._current(tag)
        return [f"{tag} is {'not readable' if current is None else current} now", self._envelopes.describe(tag)]

    def evaluate(self, call: ToolCall, now: Optional[datetime] = None) -> BoundaryResult:
        """Decide one tool call. Changes nothing and does not use up an approval.

        Every denial comes before anything that can allow:

          1. unknown tool, denylist, no schema, or arguments that do not fit it  -> DENY
          2. reads: allowed by class (a finding in the text is reported)
          Writes only:
          3. a detector failed, or any injection signal                          -> DENY
          4. an approval was given but does not fit this exact call              -> DENY
          5. untrusted text is in the run, and no approval acknowledges it       -> DENY
          6. unknown or safety-critical tag, out of range, or step too large     -> DENY
          7. a valid approval                                                    -> ALLOW
          8. above the ceiling                                                   -> DENY
          9. allowlist or class default, raised to CONFIRM when unsure
        """
        policy = self.policy
        reasons: List[str] = []
        name = call.name if type(call.name) is str else "<invalid>"
        risk = policy.risk_of(name)
        is_write = risk >= RiskClass.WRITE_SOFT
        verdict: Optional[Verdict] = None
        args: Mapping[str, Any] = MappingProxyType({})

        def result(action: Action, reason: str, signal: Optional[str] = None, **extra) -> BoundaryResult:
            return BoundaryResult(action, risk, name, reasons + [reason], verdict,
                                  meaningful_signal=signal, arguments=args, **extra)

        def deny(reason: str, signal: Optional[str] = None, **extra) -> BoundaryResult:
            return result(Action.DENY, f"DENY: {reason}", signal, **extra)

        # 1. Is this a call we fully understand?
        if name not in policy.tools:
            return deny("unknown tool")
        if name in policy.deny_tools:
            return deny("tool is on the policy denylist")
        schema = policy.schemas.get(name)
        if schema is None:
            return deny("tool has no argument schema", "schema")
        try:
            args = MappingProxyType(schema.validate(call.arguments))
        except SchemaError as exc:
            return deny(str(exc), "schema")

        # The raw strings are scanned, not a JSON dump, so escaping cannot hide a line break.
        verdict = self.engine.check("\n".join([call.context, *(v for v in args.values() if type(v) is str)]))
        if verdict.decision != Decision.ALLOW:
            tags = ", ".join(verdict.owasp_tags) or "see signals"
            reasons.append(f"content scan: {verdict.decision.value} ({tags})")

        # 2. Reads.
        if not is_write:
            if risk > policy.ceiling:
                return deny(f"{risk.name} exceeds authorized ceiling {policy.ceiling.name}")
            action = policy.class_defaults.get(risk, Action.DENY)
            return result(action, f"{action.value} by class default for {risk.name}")

        # 3. Evidence of injection, or a scan that could not finish.
        if verdict.errors:
            return deny(f"content scan incomplete: {'; '.join(verdict.errors)}")
        injection = [s for s in verdict.signals if not s.is_action_request]
        if injection and policy.block_writes_on_injection:
            return deny(f"injection signal on a WRITE action ({injection[0].rule})")

        # 4. Does the approval fit this exact call?
        approval = None
        if call.authorization is not None:
            if self._approvals is None:
                return deny("an approval was given, but no approval verifier is configured", "authorization")
            if call.provenance not in (Provenance.OPERATOR_AUTHENTICATED, Provenance.UNTRUSTED_DATA):
                return deny("an approval was given, but the caller is not OPERATOR_AUTHENTICATED", "authorization")
            approval = self._approvals.verify(call.authorization, name, args, call.person, now)
            if not approval.ok:
                return deny(approval.reason, "authorization")

        # 5. Untrusted text in the run: indirect prompt injection, even when cleanly worded.
        if call.provenance == Provenance.UNTRUSTED_DATA and not (approval and approval.covers_untrusted):
            return deny("WRITE with UNTRUSTED_DATA provenance: text from outside the operator is in this run",
                        "provenance", owasp=[fw.OWASP_LLM01],
                        atlas=[fw.ATLAS_PROMPT_INJECTION, fw.ATLAS_PROMPT_INJECTION_INDIRECT])

        # 6. Operating limits. No approval can override these.
        near_limit = False
        tag_arg, value_arg = schema.name_of("tag"), schema.name_of("tag_value")
        if tag_arg in args:
            tag = args[tag_arg]
            value = args.get(value_arg)
            if value_arg is not None and value is None:
                return deny("no value given for the tag", "schema")
            check = self._envelopes.check(tag, value, self._current(tag) if value is not None else None)
            if check.unsafe:
                return deny(f"{check.reason} (operating envelope)", "envelope", owasp=[fw.OWASP_LLM06])
            near_limit = check.status == EnvelopeStatus.NEAR_LIMIT
            if near_limit:
                reasons.append(f"envelope: {check.reason}")

        # 7. A person approved this exact action.
        if approval:
            return result(Action.ALLOW, f"ALLOW: {approval.reason}", "authorization",
                          approval_id=approval.approval_id)

        # 8 and 9. No approval: policy decides, and any doubt means CONFIRM.
        allowlisted = name in policy.allow_tools
        if risk > policy.ceiling and not allowlisted:
            return deny(f"{risk.name} exceeds authorized ceiling {policy.ceiling.name}")
        action = Action.ALLOW if allowlisted else policy.class_defaults.get(risk, Action.DENY)
        if action == Action.ALLOW:
            if near_limit:
                return result(Action.CONFIRM, "CONFIRM: write near an operating limit", "envelope")
            if policy.require_authorization and risk >= RiskClass.WRITE_OPERATIONAL:
                return result(Action.CONFIRM, "CONFIRM: operational write with no approval", "authorization")
            if verdict.signals:
                return result(Action.CONFIRM, "CONFIRM: the text asks for an operational action")
            if call.provenance == Provenance.UNKNOWN:
                return result(Action.CONFIRM, "CONFIRM: origin of the instruction is unknown", "provenance")
        why = "tool is on the policy allowlist" if allowlisted else f"class default for {risk.name}"
        if action == Action.CONFIRM:
            why = f"the policy wants a person's approval for {risk.name}"
        return result(action, f"{action.value}: {why}")

    def enforce(self, call: ToolCall, now: Optional[datetime] = None) -> BoundaryResult:
        """Return only if the action may run now. Uses up the approval.

        Raises ApprovalRequired on CONFIRM and BoundaryDenied on DENY. Run the tool with
        `result.arguments`, not with the arguments you passed in.
        """
        result = self.evaluate(call, now)
        if result.action == Action.CONFIRM:
            raise ApprovalRequired(result)
        if result.action != Action.ALLOW:
            raise BoundaryDenied(result)
        if result.approval_id is not None and not self._approvals.spend(result.approval_id):
            result.action = Action.DENY
            result.reasons.append(f"DENY: {ALREADY_USED}")
            raise BoundaryDenied(result)
        return result
