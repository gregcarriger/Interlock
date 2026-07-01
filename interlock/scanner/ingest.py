"""Loads AssistantEvent records from a JSONL export.

Expects one JSON object per line with at least `event_id`, `timestamp`,
`user`, `session_id`, and `user_prompt`; `tool_name`, `tool_args`, and
`tool_result_text` are optional. When the real log export's field names are
known, write a small converter that emits this shape rather than teaching
this loader to guess.
"""

from __future__ import annotations

import json
from typing import List

from interlock.scanner.events import AssistantEvent

_REQUIRED = ("event_id", "timestamp", "user", "session_id", "user_prompt")


def load_events(path: str) -> List[AssistantEvent]:
    events: List[AssistantEvent] = []
    with open(path, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            missing = [k for k in _REQUIRED if k not in row]
            if missing:
                raise ValueError(f"{path}:{lineno}: event missing required field(s) {missing}")
            events.append(
                AssistantEvent(
                    event_id=row["event_id"],
                    timestamp=row["timestamp"],
                    user=row["user"],
                    session_id=row["session_id"],
                    user_prompt=row["user_prompt"],
                    tool_name=row.get("tool_name"),
                    tool_args=row.get("tool_args") or {},
                    tool_result_text=row.get("tool_result_text"),
                    raw=row,
                )
            )
    return events
