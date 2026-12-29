"""The engine: runs the layers and turns signals into a verdict."""

from __future__ import annotations

from typing import List, Optional

from interlock import hazard, heuristics
from interlock import frameworks as fw
from interlock.normalize import expand_views
from interlock.verdict import Decision, Severity, Signal, Verdict

_L1_NOTE = (
    "Layer 1 (heuristics) is high precision on known/lazy attacks but bypassable "
    "by paraphrase — enable Layer 2 (similarity) for semantic coverage."
)


class Interlock:
    """Layered validator. Layers 0-1 always on; Layer 2 (similarity) is optional.

    A failed detector is listed in `Verdict.errors`; the action boundary denies writes then.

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
        views, cut_short = expand_views(text)
        errors: List[str] = []
        signals: List[Signal] = heuristics.scan(views)
        if cut_short:
            signals.append(Signal(
                layer="L0:normalization", rule="decode_limit_reached", severity=Severity.MEDIUM,
                description="Too many encoded layers or fragments to decode them all; something may be hidden.",
                matched=f"{len(views)} views", view="original", owasp=[fw.OWASP_LLM01],
            ))
        if self.enable_hazard:
            signals.extend(hazard.scan(views))
        if self.enable_layer2 and self._layer2 is not None:
            sig = self._layer2.scan(views)
            if sig is not None:
                signals.append(sig)
        for detector in self.detectors:
            sig, name = None, getattr(detector, "name", type(detector).__name__)
            try:
                if not getattr(detector, "is_available", lambda: True)():
                    errors.append(f"detector '{name}' is not available")
                else:
                    sig = detector.scan(views)
            except Exception as exc:  # a crash must not look like a clean result
                errors.append(f"detector '{name}' failed: {type(exc).__name__}")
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
            errors=errors,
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
