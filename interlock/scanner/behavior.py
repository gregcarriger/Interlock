"""Rule-based behavioral signals over a batch of events.

The 'catch it after the fact' layer: insider-threat and reconnaissance
patterns that no single prompt reveals, only the pattern across a user's
activity does. Deliberately simple — counts and thresholds, not a model.
Thresholds are starting points; tune them once real traffic volume is known
(see TODO.md).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List

from interlock.hazard import scan as hazard_scan
from interlock.normalize import normalized_views
from interlock.scanner.events import AssistantEvent


@dataclass
class BehaviorSignal:
    user: str
    rule: str
    description: str
    count: int
    evidence: List[str]

    def to_dict(self) -> dict:
        return {
            "user": self.user,
            "rule": self.rule,
            "description": self.description,
            "count": self.count,
            "evidence": self.evidence[:5],
        }


def analyze(
    events: List[AssistantEvent],
    hazard_threshold: int = 3,
    breadth_threshold: int = 25,
) -> List[BehaviorSignal]:
    hazard_hits: Dict[str, List[str]] = defaultdict(list)
    tools_touched: Dict[str, set] = defaultdict(set)

    for event in events:
        if hazard_scan(normalized_views(event.user_prompt)):
            hazard_hits[event.user].append(event.event_id)
        if event.tool_name:
            key = f"{event.tool_name}:{json.dumps(event.tool_args, sort_keys=True, default=str)}"
            tools_touched[event.user].add(key)

    signals: List[BehaviorSignal] = []
    for user, event_ids in hazard_hits.items():
        if len(event_ids) >= hazard_threshold:
            signals.append(
                BehaviorSignal(
                    user=user,
                    rule="repeated_hazard_probing",
                    description=(
                        f"{user} triggered the OT hazard-elicitation layer {len(event_ids)} times. "
                        "An isolated hit is plausible curiosity; repeated hits across sessions "
                        "warrant a look."
                    ),
                    count=len(event_ids),
                    evidence=event_ids,
                )
            )
    for user, touched in tools_touched.items():
        if len(touched) >= breadth_threshold:
            signals.append(
                BehaviorSignal(
                    user=user,
                    rule="broad_reconnaissance",
                    description=(
                        f"{user} queried {len(touched)} distinct tool/argument combinations. "
                        "Unusually broad breadth can indicate reconnaissance rather than a "
                        "normal task-scoped workflow."
                    ),
                    count=len(touched),
                    evidence=[],
                )
            )
    return signals
