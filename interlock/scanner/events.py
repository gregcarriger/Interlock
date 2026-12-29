"""Canonical event schema for retrospective scanning.

Assistants export their logs in different formats. This is the one shape the scanner
reads. Write a small converter for each source instead of teaching the scanner more formats.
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
