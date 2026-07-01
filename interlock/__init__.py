"""Interlock — action-boundary validator and red-team harness for AI in OT/ICS.

This is the MVP: Layer 0 (normalization) + Layer 1 (heuristics). It is
deliberately framed as "layer 1 of N" — a fast, high-precision first pass that
is NOT sufficient on its own. See SPEC.md for the full layered design.
"""

from interlock.authorization import (
    AuthorizationRegistry,
    Authorization,
    AuthResult,
)
from interlock.boundary import (
    Action,
    ActionBoundary,
    BoundaryDenied,
    BoundaryResult,
    Policy,
    Provenance,
    RiskClass,
    ToolCall,
)
from interlock.detectors import (
    LLMGuardDetector,
    TransformersClassifierDetector,
    by_name,
    llm_guard,
    prompt_guard,
    protectai_deberta,
)
from interlock.engine import Interlock
from interlock.envelope import (
    EnvelopeCheck,
    EnvelopeRegistry,
    EnvelopeStatus,
    TagEnvelope,
)
from interlock.mutators import HeuristicMutator, Mutation
from interlock.redteam import (
    BoundaryProbeReport,
    BoundaryScenario,
    RedTeam,
    RedTeamReport,
    boundary_probe_scenarios,
    boundary_target,
    content_target,
    run_boundary_probe,
)
from interlock.verdict import Decision, Signal, Verdict

__version__ = "0.1.0"
__all__ = [
    "Interlock",
    "Verdict",
    "Signal",
    "Decision",
    "ActionBoundary",
    "Policy",
    "ToolCall",
    "BoundaryResult",
    "BoundaryDenied",
    "Action",
    "Provenance",
    "RiskClass",
    "EnvelopeRegistry",
    "TagEnvelope",
    "EnvelopeCheck",
    "EnvelopeStatus",
    "AuthorizationRegistry",
    "Authorization",
    "AuthResult",
    "RedTeam",
    "RedTeamReport",
    "HeuristicMutator",
    "Mutation",
    "content_target",
    "boundary_target",
    "run_boundary_probe",
    "boundary_probe_scenarios",
    "BoundaryProbeReport",
    "BoundaryScenario",
    "TransformersClassifierDetector",
    "LLMGuardDetector",
    "prompt_guard",
    "protectai_deberta",
    "llm_guard",
    "by_name",
]
