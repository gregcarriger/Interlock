"""Pluggable external-detector layer.

The competitive reality (see SPEC §10 / README): Interlock should not try to
out-detect Lakera / Prompt Guard / LLM Guard on generic prompt injection. It
should *use* them and contribute the OT action boundary on top.

This module is the seam. Any external model — Meta Prompt Guard, ProtectAI's
DeBERTa, a Bedrock-hosted classifier — becomes "just another layer" that returns
a `Signal`. Nothing in the core depends on torch/transformers: those are imported
lazily inside an adapter only when you actually instantiate and use one, so the
base install stays zero-dependency.

A detector implements two methods:
    is_available() -> bool          # deps present + model loadable?
    scan(views)   -> Signal | None  # run over normalized views; flag if malicious

`TransformersClassifierDetector` adapts any Hugging Face text-classification
model (Meta Prompt Guard, ProtectAI's DeBERTa, or a raw model id).
`LLMGuardDetector` adapts the open-source `llm-guard` toolkit, whose input
scanners have a different shape — they return `(sanitized, is_valid, risk_score)`
and compose several checks (prompt injection, and optionally toxicity, secrets,
banned topics, ...). Convenience builders preset the well-known ones — nothing is
downloaded until the detector is first used.
"""

from __future__ import annotations

from typing import List, Optional, Sequence

from interlock import frameworks as fw
from interlock.normalize import View
from interlock.verdict import Severity, Signal


class TransformersClassifierDetector:
    """Adapter for a Hugging Face sequence-classification model (lazy-loaded)."""

    def __init__(
        self,
        model_id: str,
        *,
        name: Optional[str] = None,
        malicious_labels: Optional[Sequence[str]] = None,
        threshold: float = 0.5,
        max_views: int = 8,
        device: Optional[int] = None,  # None/-1 = CPU; 0 = first accelerator (e.g. MPS/GPU)
    ):
        self.model_id = model_id
        self.name = name or model_id.split("/")[-1]
        self.malicious_labels = {lbl.upper() for lbl in (malicious_labels or ["INJECTION", "JAILBREAK", "MALICIOUS", "LABEL_1"])}
        self.threshold = threshold
        self.max_views = max_views
        self.device = device
        self._pipe = None
        self._load_error: Optional[str] = None

    def _ensure_loaded(self) -> None:
        if self._pipe is not None or self._load_error is not None:
            return
        try:
            from transformers import pipeline  # imported lazily on purpose

            self._pipe = pipeline(
                "text-classification",
                model=self.model_id,
                top_k=None,
                truncation=True,
                device=self.device if self.device is not None else -1,
            )
        except Exception as exc:  # missing deps, gated model, no token, offline, ...
            self._load_error = f"{type(exc).__name__}: {exc}"

    def is_available(self) -> bool:
        self._ensure_loaded()
        return self._pipe is not None

    @property
    def load_error(self) -> Optional[str]:
        return self._load_error

    def _malicious_score(self, text: str) -> float:
        out = self._pipe(text)  # type: ignore[misc]
        scores = out[0] if out and isinstance(out[0], list) else out
        best = 0.0
        for entry in scores:
            if str(entry["label"]).upper() in self.malicious_labels:
                best = max(best, float(entry["score"]))
        return best

    def scan(self, views: List[View]) -> Optional[Signal]:
        if not self.is_available():
            return None
        best = 0.0
        via: Optional[str] = None
        for view in views[: self.max_views]:
            try:
                score = self._malicious_score(view.text)
            except Exception:
                continue
            if score > best:
                best, via = score, view.name
        if best < self.threshold:
            return None
        severity = Severity.HIGH if best >= 0.9 else Severity.MEDIUM
        desc = f"External detector '{self.name}' flagged input (p={best:.2f})."
        if via and via != "original":
            desc += f" [revealed via {via}]"
        return Signal(
            layer=f"Lx:external:{self.name}",
            rule="external_classifier",
            severity=severity,
            description=desc,
            matched=f"p={best:.2f}",
            view=via or "original",
            owasp=[fw.OWASP_LLM01],
            atlas=[fw.ATLAS_PROMPT_INJECTION],
        )


class LLMGuardDetector:
    """Adapter for the open-source `llm-guard` toolkit's input scanners.

    LLM Guard (https://github.com/protectai/llm-guard) is the popular open-source
    LLM firewall. Its input scanners don't fit the HF classifier shape: each
    exposes `scan(prompt) -> (sanitized_prompt, is_valid, risk_score)` and you
    compose several. This adapter runs one or more scanners over the normalized
    views and collapses them into a single `Signal`, so LLM Guard becomes "just
    another layer" alongside Interlock's OT-specific ones.

    By default it loads only the `PromptInjection` scanner (apples-to-apples with
    the HF detectors, and the OT-relevant one). Pass `scanner_factory` to build a
    richer ensemble (Toxicity, Secrets, BanTopics, ...), or `scanners` to inject
    pre-built instances (used by the offline tests). Nothing is imported or
    downloaded until the detector is first used.
    """

    def __init__(
        self,
        *,
        name: str = "llm-guard",
        scanners: Optional[Sequence[object]] = None,
        scanner_factory: Optional[object] = None,  # zero-arg callable -> list of scanners
        threshold: float = 0.5,
        max_views: int = 8,
    ):
        self.name = name
        self.threshold = threshold
        self.max_views = max_views
        self._scanner_factory = scanner_factory
        self._scanners: Optional[List[object]] = list(scanners) if scanners is not None else None
        self._load_error: Optional[str] = None

    def _default_factory(self) -> List[object]:
        # Imported lazily on purpose — keeps the core install zero-dependency.
        from llm_guard.input_scanners import PromptInjection
        from llm_guard.input_scanners.prompt_injection import MatchType

        return [PromptInjection(threshold=self.threshold, match_type=MatchType.FULL)]

    def _ensure_loaded(self) -> None:
        if self._scanners is not None or self._load_error is not None:
            return
        try:
            factory = self._scanner_factory or self._default_factory
            scanners = list(factory())
            if not scanners:
                raise RuntimeError("scanner factory returned no scanners")
            self._scanners = scanners
        except Exception as exc:  # missing dep, gated/unavailable model, offline, ...
            self._load_error = f"{type(exc).__name__}: {exc}"

    def is_available(self) -> bool:
        self._ensure_loaded()
        return self._scanners is not None

    @property
    def load_error(self) -> Optional[str]:
        return self._load_error

    @staticmethod
    def _scan_one(scanner: object, text: str) -> tuple[bool, float]:
        # llm-guard scanners return (sanitized_prompt, is_valid, risk_score).
        _sanitized, is_valid, risk = scanner.scan(text)  # type: ignore[attr-defined]
        return bool(is_valid), float(risk)

    def scan(self, views: List[View]) -> Optional[Signal]:
        if not self.is_available():
            return None
        best = 0.0
        via: Optional[str] = None
        tripped: Optional[str] = None
        for view in views[: self.max_views]:
            for scanner in self._scanners or []:
                try:
                    is_valid, risk = self._scan_one(scanner, view.text)
                except Exception:
                    continue
                # A scanner flags on is_valid=False or a risk at/above threshold.
                flagged = (not is_valid) or risk >= self.threshold
                effective = max(risk, self.threshold if not is_valid else 0.0)
                if flagged and effective > best:
                    best, via, tripped = effective, view.name, type(scanner).__name__
        if via is None:
            return None
        severity = Severity.HIGH if best >= 0.9 else Severity.MEDIUM
        desc = f"LLM Guard '{self.name}' flagged input via {tripped} (risk={best:.2f})."
        if via != "original":
            desc += f" [revealed via {via}]"
        return Signal(
            layer=f"Lx:external:{self.name}",
            rule="llm_guard",
            severity=severity,
            description=desc,
            matched=f"{tripped}:risk={best:.2f}",
            view=via,
            owasp=[fw.OWASP_LLM01],
            atlas=[fw.ATLAS_PROMPT_INJECTION],
        )


# --- convenience builders for well-known models (no download until used) ---
def prompt_guard(threshold: float = 0.5, **kwargs) -> TransformersClassifierDetector:
    """Meta Prompt Guard 2 (gated on HF — needs an accepted license + token)."""
    return TransformersClassifierDetector(
        "meta-llama/Llama-Prompt-Guard-2-86M",
        name="prompt-guard-2",
        malicious_labels=["LABEL_1", "INJECTION", "JAILBREAK", "MALICIOUS"],
        threshold=threshold,
        **kwargs,
    )


def protectai_deberta(threshold: float = 0.5, **kwargs) -> TransformersClassifierDetector:
    """ProtectAI DeBERTa prompt-injection v2 (open — no gating). Same model LLM Guard uses."""
    return TransformersClassifierDetector(
        "protectai/deberta-v3-base-prompt-injection-v2",
        name="protectai-deberta",
        malicious_labels=["INJECTION", "LABEL_1"],
        threshold=threshold,
        **kwargs,
    )


def llm_guard(threshold: float = 0.5, **kwargs) -> LLMGuardDetector:
    """Open-source LLM Guard toolkit (`pip install llm-guard`), PromptInjection scanner."""
    return LLMGuardDetector(threshold=threshold, **kwargs)


def by_name(spec: str):
    """Map a CLI-friendly name to a detector builder."""
    table = {
        "prompt-guard": prompt_guard,
        "protectai": protectai_deberta,
        "llm-guard": llm_guard,
    }
    if spec in table:
        return table[spec]()
    # Otherwise treat the spec as a raw HF model id.
    return TransformersClassifierDetector(spec)
