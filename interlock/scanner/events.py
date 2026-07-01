"""Canonical event schema for retrospective scanning.

The real export format from the source assistant isn't known yet (see
TODO.md — "get a dump from the app owner"). Rather than guess field names
here, this defines one canonical shape; when the real dump lands, write a
small converter that maps it to this schema instead of growing this module
to understand multiple formats.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AssistantEvent:
    """One turn of assistant activity: a user prompt, plus the tool call (if
    any) it produced. `tool_result_text` is the untrusted-data surface — free
    text the assistant ingested from a work order, drawing, or material record
    that could carry an indirect-injection payload.
    """

    event_id: str
    timestamp: str
    user: str
    session_id: str
    user_prompt: str
    tool_name: Optional[str] = None
    tool_args: dict = field(default_factory=dict)
    tool_result_text: Optional[str] = None
    raw: dict = field(default_factory=dict)
