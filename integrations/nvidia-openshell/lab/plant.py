"""The synthetic plant from examples/, which also prints what reached it. This is the evidence that does not come from the guard.

Each line is JSON: the tool, the trace id that came with the call, and the state of the plant afterwards. The first line is
the state at the start. No token and no free text is printed.
"""

import json
import os
import sys
from datetime import datetime, timezone

if __name__ == "__main__":
    sys.path.insert(0, os.environ.get("LAB_APP", "/app"))

import uvicorn  # noqa: E402
from opentelemetry import trace  # noqa: E402

from examples.plant_assistant.plant import Plant  # noqa: E402
from examples.plant_mcp.server import plant_app  # noqa: E402
from interlock.adapters.serve import setting  # noqa: E402


class ObservedPlant(Plant):
    def __init__(self, show=lambda line: print(line, flush=True)):
        super().__init__()
        self._show = show
        self._observe("start")

    def _observe(self, tool: str) -> None:
        span = trace.get_current_span().get_span_context()
        self._show(json.dumps({
            "component": "synthetic-plant", "time": datetime.now(timezone.utc).isoformat(), "tool": tool,
            "trace_id": trace.format_trace_id(span.trace_id) if span.is_valid else None,
            "tags": self.tags, "changes": self.changes}))

    def tools(self) -> dict:
        def observed(name, function):
            def run(**arguments):
                try:
                    return function(**arguments)
                finally:
                    self._observe(name)
            return run
        return {name: observed(name, function) for name, function in super().tools().items()}


if __name__ == "__main__":
    address = setting("SERVER_URL")
    uvicorn.run(plant_app(ObservedPlant(), address, setting("SERVER_TOKEN")),
                host=os.environ.get("INTERLOCK_LISTEN", "127.0.0.1"), port=int(setting("PORT")), access_log=False)
