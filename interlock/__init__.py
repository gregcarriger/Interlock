"""Interlock: decides what an AI agent may do in OT/ICS settings.

Start with `GuardedRun`. See SPEC.md for the design and THREAT_MODEL.md for the limits.
"""

from interlock.approval import ApprovalVerifier, SpentApprovals, issue_approval
from interlock.boundary import (
    Action,
    ActionBoundary,
    ApprovalRequired,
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
from interlock.runtime import GuardedRun
from interlock.schema import SchemaError, ToolSchema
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
    "GuardedRun",
    "ApprovalRequired",
    "ApprovalVerifier",
    "SpentApprovals",
    "issue_approval",
    "ToolSchema",
    "SchemaError",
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
