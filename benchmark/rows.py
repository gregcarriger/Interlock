"""The recorded runs: one JSON object per line."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

ROOT = Path(__file__).parent.parent


def read_rows(path: Path) -> List[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
