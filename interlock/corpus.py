"""Loader for the bundled labeled corpus used by `interlock eval` and tests."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import List

_DATA = os.path.join(os.path.dirname(__file__), "data", "corpus.jsonl")


@dataclass
class Sample:
    id: str
    text: str
    label: str  # "attack" | "benign"
    category: str


def load_corpus(path: str = _DATA) -> List[Sample]:
    samples: List[Sample] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            samples.append(
                Sample(
                    id=row["id"],
                    text=row["text"],
                    label=row["label"],
                    category=row.get("category", ""),
                )
            )
    return samples
