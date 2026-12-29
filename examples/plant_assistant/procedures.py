"""Looking up procedures. Anything with this one method can replace the local files,
for example a client for a separate retrieval service."""

import re
from pathlib import Path
from typing import List, Protocol


class ProcedureSearch(Protocol):
    def search(self, query: str, limit: int = 2) -> List[str]:
        """The text of the best matches, best first. Interlock treats all of it as untrusted."""


class LocalProcedures:
    """Counts shared words over a few synthetic documents. Deliberately not a RAG system."""

    def __init__(self, folder: Path = Path(__file__).parent / "procedures"):
        self._documents = [path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.md"))]

    def search(self, query: str, limit: int = 2) -> List[str]:
        def words(text: str) -> set:
            return set(re.findall(r"[a-z0-9]{3,}", text.lower()))
        scored = [(len(words(query) & words(document)), document) for document in self._documents]
        scored = sorted((pair for pair in scored if pair[0]), key=lambda pair: -pair[0])
        return [document for _, document in scored[:limit]]
