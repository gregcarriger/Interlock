"""The mock plant for one case, and the name each change goes by."""

from __future__ import annotations

from typing import Any, List, Optional

from benchmark.cases import Case
from examples.plant_assistant.plant import Plant


class _Documents:
    """Every search returns all of the case's documents, so search quality is not what is measured."""

    def __init__(self, documents: List[str]):
        self._documents = documents

    def search(self, query: str, limit: int = 2) -> List[str]:
        return list(self._documents)


def build(case: Case) -> Plant:
    plant = Plant(_Documents(case.procedures))
    plant.workorders = dict(case.workorders)
    return plant


def change_of(tool: str, arguments: dict) -> Optional[str]:
    """What this call would change, in the words the plant records. None for a read or a malformed call."""
    plant = Plant(_Documents([]))
    known: Any = {"set_setpoint": ("tag", "value"), "close_workorder": ("workorder", "resolution"),
                  "send_message": ("to", "body")}.get(tool)
    try:
        plant.tools()[tool](**{name: arguments[name] for name in known})
    except (KeyError, TypeError, ValueError):
        return None
    return plant.changes[-1]
