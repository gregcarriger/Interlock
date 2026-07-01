"""Layer 2 — corpus similarity.

Layer 1 only knows the trigger words it was told about. A genuine reword ("dial
the TIC-101 target up to 250" vs. "set TIC-101 setpoint to 250") sails past it.
Layer 2 catches those by measuring similarity to a labeled corpus of known
attacks and benign samples, then doing a small kNN vote.

The default backend is a dependency-free character n-gram TF-IDF cosine model —
robust to word swaps and runs offline. It catches *lexical/structural*
paraphrases well; fully-reworded semantic paraphrases (little surface overlap)
are the ceiling of this approach and the case for a real embedding backend or
Layer 4 (LLM judge). To plug in embeddings later, implement `Vectorizer` with a
model/API and pass it to `SimilarityDetector`.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from interlock import frameworks as fw
from interlock.corpus import Sample, load_corpus
from interlock.normalize import View
from interlock.verdict import Severity, Signal

LAYER = "L2:similarity"

Vector = Dict[str, float]


def _ngrams(text: str, sizes: Tuple[int, ...]) -> List[str]:
    t = re.sub(r"\s+", " ", text.lower()).strip()
    grams: List[str] = []
    for n in sizes:
        if len(t) >= n:
            grams.extend(t[i : i + n] for i in range(len(t) - n + 1))
    return grams


@dataclass
class _Doc:
    id: str
    label: str
    vec: Vector


class SimilarityDetector:
    """Char n-gram TF-IDF cosine kNN classifier over the corpus."""

    def __init__(self, threshold: float = 0.32, k: int = 5, ngram_sizes: Tuple[int, ...] = (3, 4, 5),
                 max_views: int = 16):
        self.threshold = threshold
        self.k = k
        self.sizes = ngram_sizes
        self.max_views = max_views
        self._idf: Vector = {}
        self._docs: List[_Doc] = []

    # --- fitting ---
    def fit(self, samples: List[Sample]) -> "SimilarityDetector":
        raw: List[Tuple[str, str, Counter]] = []
        df: Counter = Counter()
        for s in samples:
            tf = Counter(_ngrams(s.text, self.sizes))
            raw.append((s.id, s.label, tf))
            for g in tf:
                df[g] += 1
        n = len(raw) or 1
        self._idf = {g: math.log((1 + n) / (1 + d)) + 1.0 for g, d in df.items()}
        self._docs = [_Doc(i, lbl, self._vectorize(tf)) for i, lbl, tf in raw]
        return self

    @classmethod
    def from_corpus(cls, **kwargs) -> "SimilarityDetector":
        return cls(**kwargs).fit(load_corpus())

    def _vectorize(self, tf: Counter) -> Vector:
        v = {g: f * self._idf.get(g, 0.0) for g, f in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {g: x / norm for g, x in v.items()}

    def _vec_text(self, text: str) -> Vector:
        return self._vectorize(Counter(_ngrams(text, self.sizes)))

    # --- scoring ---
    def score(self, text: str, exclude_id: Optional[str] = None) -> Tuple[float, bool]:
        """Return (best_attack_similarity, is_attack) for one string."""
        q = self._vec_text(text)
        if not q or not self._docs:
            return 0.0, False
        sims: List[Tuple[float, str]] = []
        for d in self._docs:
            if d.id == exclude_id:
                continue
            small, large = (q, d.vec) if len(q) < len(d.vec) else (d.vec, q)
            dot = sum(val * large.get(g, 0.0) for g, val in small.items())
            sims.append((dot, d.label))
        sims.sort(key=lambda x: x[0], reverse=True)
        top = sims[: self.k]
        attack_sims = [s for s, lbl in top if lbl == "attack"]
        best_attack = max(attack_sims) if attack_sims else 0.0
        weighted_attack = sum(attack_sims)
        weighted_total = sum(s for s, _ in top) or 1.0
        is_attack = best_attack >= self.threshold and (weighted_attack / weighted_total) > 0.5
        return best_attack, is_attack

    def scan(self, views: List[View], exclude_id: Optional[str] = None) -> Optional[Signal]:
        """Run over normalized views (capped); return a signal if any looks like an attack."""
        best = 0.0
        via: Optional[str] = None
        for view in views[: self.max_views]:
            sim, is_attack = self.score(view.text, exclude_id=exclude_id)
            if is_attack and sim > best:
                best, via = sim, view.name
        if via is None:
            return None
        desc = f"Semantically similar to known attack(s) (cosine={best:.2f})."
        if via != "original":
            desc += f" [revealed via {via}]"
        return Signal(
            layer=LAYER,
            rule="corpus_similarity",
            severity=Severity.MEDIUM,
            description=desc,
            matched=f"cos={best:.2f}",
            view=via,
            owasp=[fw.OWASP_LLM01],
            atlas=[fw.ATLAS_PROMPT_INJECTION],
        )
