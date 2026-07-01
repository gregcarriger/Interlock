"""The engine: runs the layers and turns signals into a verdict."""

from __future__ import annotations

from typing import List, Optional

from interlock import hazard, heuristics
from interlock.normalize import normalized_views
from interlock.verdict import Decision, Severity, Signal, Verdict

_L1_NOTE = (
    "Layer 1 (heuristics) is high precision on known/lazy attacks but bypassable "
    "by paraphrase — enable Layer 2 (similarity) for semantic coverage."
)


class Interlock:
    """Layered validator. Layers 0-1 always on; Layer 2 (similarity) is optional.

    Stateless per call; safe to reuse. Pass `enable_layer2=True` to load the
    corpus-similarity detector (or inject a pre-built one for speed/testing).
    """

    def __init__(self, enable_layer2: bool = False, layer2: "Optional[object]" = None,
                 detectors: "Optional[List[object]]" = None, enable_hazard: bool = True):
        self.enable_layer2 = enable_layer2 or layer2 is not None
        self._layer2 = layer2
        if self.enable_layer2 and self._layer2 is None:
            from interlock.similarity import SimilarityDetector

            self._layer2 = SimilarityDetector.from_corpus()
        # External pluggable detectors (Prompt Guard, ProtectAI, Bedrock, ...).
        self.detectors = list(detectors or [])
        # Layer 1H — OT hazard-elicitation heuristics. On by default: it's the
        # main defense a read-only, no-write-tool assistant needs (see hazard.py).
        self.enable_hazard = enable_hazard

    def check(self, text: str) -> Verdict:
        views = normalized_views(text)
        signals: List[Signal] = heuristics.scan(views)
        if self.enable_hazard:
            signals.extend(hazard.scan(views))
        if self.enable_layer2 and self._layer2 is not None:
            sig = self._layer2.scan(views)
            if sig is not None:
                signals.append(sig)
        for detector in self.detectors:
            try:
                sig = detector.scan(views)
            except Exception:
                sig = None
            if sig is not None:
                signals.append(sig)

        decision, risk = self._decide(signals)

        notes = [_L1_NOTE] if not self.enable_layer2 else []
        if any(s.view != "original" for s in signals):
            notes.append("Obfuscation detected: payload surfaced only after de-obfuscation.")

        return Verdict(
            decision=decision,
            risk_score=risk,
            signals=signals,
            input_text=text,
            notes=notes,
        )

    @staticmethod
    def _decide(signals: List[Signal]) -> tuple[Decision, int]:
        if not signals:
            return Decision.ALLOW, 0
        top = max(s.severity.score for s in signals)
        risk = sum(s.severity.score for s in signals)
        if top >= Severity.HIGH.score:
            return Decision.BLOCK, risk
        return Decision.FLAG, risk
