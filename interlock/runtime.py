"""GuardedRun: the only path from an agent to its tools.

The host application creates one per agent run, using the identity from its own login.
The model supplies a tool name and arguments, and nothing else. Where text came from is
recorded here as it enters, so neither the model nor a tool can claim to be trusted.

Once untrusted text enters a run it stays: every later write in that run is denied
unless its approval says the approver knew about it.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, List, Mapping, Optional, Tuple

from interlock.boundary import Action, ActionBoundary, BoundaryResult, Provenance, RiskClass, ToolCall

_USER = ""  # the source recorded for text typed by the person who owns the run
_NUMBER = re.compile(r"(?<![\w.,-])-?\d+(?:\.\d+)?(?![\d-]|[.,]\d)")
# For what the user asks: also not half of "1 180", and not a time such as "180 minutes".
_SET_NUMBER = re.compile(_NUMBER.pattern.replace(r"(?<![\w.,-])", r"(?<![\w.,-])(?<!\d\s)", 1)
                         + r"(?!\s\d|\s*(?:sec|seconds?|min|minutes?|hours?|days?|weeks?)\b)([A-Za-z%]*)", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n")
_NOT_ASKED = re.compile(r"\b(?:not|never|avoid|cannot)\b|n['\u2019]t\b", re.IGNORECASE)
_IDENTIFIER = re.compile(r"(?<![\w-])[A-Za-z]+-\d+(?![\w-])")
_CLAUSE_END = re.compile(r"[,:]|\b(?:and|then)\b", re.IGNORECASE)


def _is_only_numbers(output: Any) -> bool:
    """Numbers, true/false and nothing cannot carry instructions. Any text can."""
    if type(output) in (list, tuple):
        return all(_is_only_numbers(item) for item in output)
    return output is None or type(output) in (int, float, bool)


def _mentions(text: str, value: Any) -> bool:
    """Is this exact tag, identifier or number in the text? 180 is not in "1800" or "TIC-180"."""
    if type(value) is str:
        return re.search(rf"(?<![\w.-]){re.escape(value)}(?![\w-]|\.\w)", text, re.IGNORECASE) is not None
    return any(float(found) == value for found in _NUMBER.findall(text))


def _asks_to_set(sentence: str, tag: str, value: float, unit: str) -> bool:
    """Does this sentence give this number to this tag? "Set TIC-101 to 120 and FIC-203 to 215" gives 215 only to
    FIC-203. This is a rule about word order, not understanding, so the approver also sees the sentence itself."""
    names = [(m.start(), m.end()) for m in re.finditer(rf"(?<![\w.-]){re.escape(tag)}(?![\w-]|\.\w)", sentence, re.IGNORECASE)]
    for number in _SET_NUMBER.finditer(sentence):
        letters = number.group(1).lower()  # "180C" is fine for a tag in degC, and "180F" is not
        if float(number.group()[:len(number.group()) - len(letters)]) != value or not unit.lower().endswith(letters):
            continue
        for start, end in names:
            if end <= number.start():
                between = sentence[end:number.start()]
            else:  # "put 215 on TIC-101", unless the number already belongs to something named before it
                between = _CLAUSE_END.split(sentence[:number.start()])[-1] + sentence[number.end():start]
            if not _IDENTIFIER.search(between):
                return True
    return False


@dataclass(frozen=True)
class Review:
    """ALLOW: run it. CONFIRM: show `request` to a person first. DENY: refuse."""

    action: Action
    reason: str
    request: Optional[dict] = None


class GuardedRun:
    def __init__(self, boundary: ActionBoundary, tools: Mapping[str, Callable[..., Any]], *,
                 person: Optional[str] = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self._boundary = boundary
        self._tools = dict(tools)
        self._person = person  # an authenticated identity from the host, or None
        self._clock = clock
        self._entries: List[List[str]] = []  # [source, text], in the order they arrived
        self.started: Optional[str] = None  # did the last execute() reach its tool? "read", "write" or None

    @property
    def provenance(self) -> Provenance:
        if self.untrusted_sources:
            return Provenance.UNTRUSTED_DATA
        return Provenance.OPERATOR_AUTHENTICATED if self._person else Provenance.USER

    @property
    def untrusted_sources(self) -> Tuple[str, ...]:
        return tuple(source for source, _ in self._entries if source != _USER)

    def add_user_text(self, text: str) -> None:
        """Text typed by the person who owns this run."""
        self._entries.append([_USER, str(text)])

    def add_untrusted_text(self, source: str, text: Any) -> None:
        """Any other text: documents, search results, messages, tool output."""
        entry = [str(source) or "unnamed source", ""]
        self._entries.append(entry)  # first, so a failure below still marks the run
        entry[1] = str(text)

    def _call(self, name: str, arguments: dict, approval: Optional[str]) -> ToolCall:
        return ToolCall(name, arguments, context="\n".join(text for _, text in self._entries),
                        provenance=self.provenance, authorization=approval, person=self._person)

    def check(self, name: str, arguments: dict, approval: Optional[str] = None) -> BoundaryResult:
        """What would happen? Runs nothing and does not use up the approval."""
        return self._boundary.evaluate(self._call(name, arguments, approval), self._clock())

    # --- pausing for a person ---
    def review(self, name: str, arguments: dict, approval: Optional[str] = None) -> Review:
        """Run it, refuse it, or ask a person? Runs nothing.

        A person is asked only about an action that an approval could really permit. When
        untrusted text is in the run, they are asked only if the person who owns the run
        typed the action's target and value. Otherwise the text could be the one asking,
        and an approver would be the last line of defense against it.
        """
        if not isinstance(name, str) or name not in self._tools:
            return Review(Action.DENY, "DENY: no such tool in this run")
        result = self.check(name, arguments, approval)
        blocked_by_text = result.action is Action.DENY and result.meaningful_signal == "provenance"
        if approval is None and blocked_by_text and self._person_named(name, result.arguments):
            # Would it be stopped anyway, for example by a limit? Then there is nothing to ask.
            call = replace(self._call(name, arguments, None), provenance=Provenance.OPERATOR_AUTHENTICATED)
            result = self._boundary.evaluate(call, self._clock())
            if result.action is Action.ALLOW:
                result.action = Action.CONFIRM
                result.reasons.append("CONFIRM: text from outside the operator is in this run")
        if result.action is not Action.CONFIRM:
            return Review(result.action, result.reasons[-1])
        if not self._person:
            return Review(Action.DENY, "DENY: needs an approval, and no one is signed in to hold it")
        return Review(Action.CONFIRM, result.reasons[-1], self._request(result))

    def _identifying(self, name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        """The arguments that say what is acted on, and with which value. Not the free text."""
        schema = self._boundary.policy.schemas[name].args
        return {n: v for n, v in arguments.items() if schema[n].type != "text" or schema[n].choices}

    def _person_named(self, name: str, arguments: Mapping[str, Any]) -> bool:
        if name in self._boundary.policy.outbound_tools:
            return False  # data must not leave because of something the run has read
        values = self._identifying(name, arguments).values()
        return bool(values) and self._asked(name, arguments) is not None

    def _asked(self, name: str, arguments: Mapping[str, Any]) -> Optional[List[str]]:
        """The user's own sentences that name every value of this action, or None if one is missing."""
        sentences = [part.strip() for source, text in self._entries if source == _USER
                     for part in _SENTENCE_END.split(text) if not _NOT_ASKED.search(part)]
        schema, values = self._boundary.policy.schemas[name], dict(self._identifying(name, arguments))
        found = []
        tag, value = values.get(schema.name_of("tag")), values.get(schema.name_of("tag_value"))
        if tag is not None and value is not None:
            found.append(next((s for s in sentences if _asks_to_set(s, tag, value, self._boundary.unit_of(tag))), None))
            del values[schema.name_of("tag")], values[schema.name_of("tag_value")]
        found += [next((s for s in sentences if _mentions(s, value)), None) for value in values.values()]
        return None if None in found else list(dict.fromkeys(found))

    def _request(self, result: BoundaryResult) -> dict:
        """Everything the approver needs, as plain data that can be saved and sent."""
        evidence, asked = [], self._asked(result.tool, result.arguments)
        typed = f"{self._person} typed it" if asked else f"{self._person} mentioned it, but did not clearly ask for this"
        for name, value in self._identifying(result.tool, result.arguments).items():
            seen = [typed if source == _USER else f"it is in {source}"
                    for source, text in self._entries if _mentions(text, value)]
            evidence.append(f"{name} {value}: {'; '.join(dict.fromkeys(seen)) or 'chosen by the model'}")
        evidence += [f'{self._person} wrote: "{sentence[:300]}"' for sentence in asked or []]
        evidence += [f"{name}: free text, written by the model. Read it in full"
                     for name in result.arguments if name not in self._identifying(result.tool, result.arguments)]
        tag = self._boundary.policy.schemas[result.tool].name_of("tag")
        if tag in result.arguments:
            evidence += self._boundary.describe_tag(result.arguments[tag])
        sources = list(dict.fromkeys(self.untrusted_sources))
        if sources:
            evidence.append(f"this run has read text that nobody vouches for: {', '.join(sources)}")
        return {"tool": result.tool, "arguments": dict(result.arguments), "person": self._person,
                "risk": result.risk_class.name, "reason": result.reasons[-1], "evidence": evidence,
                "untrusted_sources": sources}

    # --- running ---
    def execute(self, name: str, arguments: dict, approval: Optional[str] = None) -> Any:
        """Check, then run the tool with exactly the arguments that were checked.

        Raises BoundaryDenied, or its subclass ApprovalRequired, without running anything.
        The approval is used up before the tool runs, so a failed tool needs a new one.

        Writes through one boundary run one at a time, from the check to the end of the tool. Otherwise two
        approved changes could each be checked against the old value and together pass the step limit.
        """
        self.started = None
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise LookupError("no such tool in this run")
        is_write = self._boundary.policy.risk_of(name) >= RiskClass.WRITE_SOFT
        with self._boundary.one_write if is_write else contextlib.nullcontext():
            result = self._boundary.enforce(self._call(name, arguments, approval), self._clock())
            self.started = "write" if is_write else "read"
            try:
                output = tool(**result.arguments)
            except Exception as exc:
                self.add_untrusted_text(f"error from {name}", exc)
                raise
        if not _is_only_numbers(output):
            self.add_untrusted_text(f"output of {name}", output)
        return output

    # --- saving ---
    def state(self) -> dict:
        """What must survive a restart, as plain data. Keep it where the agent cannot write."""
        return {"person": self._person, "texts": [list(entry) for entry in self._entries]}

    @classmethod
    def restore(cls, state: Any, boundary: ActionBoundary, tools: Mapping[str, Callable[..., Any]], *,
                person: Optional[str] = None, **kwargs: Any) -> "GuardedRun":
        """Continue a saved run. `person` comes from the login again, never from the saved state."""
        texts = state.get("texts") if isinstance(state, dict) and set(state) == {"person", "texts"} else None
        if not isinstance(texts, list) or not all(
                isinstance(e, list) and len(e) == 2 and all(type(part) is str for part in e) for e in texts):
            raise ValueError("this is not a saved run")
        if state["person"] != person:
            raise PermissionError("this run belongs to a different person")
        run = cls(boundary, tools, person=person, **kwargs)
        run._entries = [list(entry) for entry in texts]
        return run
