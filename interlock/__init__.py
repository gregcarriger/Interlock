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
from interlock.envelope import (
    EnvelopeCheck,
    EnvelopeRegistry,
    EnvelopeStatus,
    TagEnvelope,
)
from interlock.runtime import GuardedRun
from interlock.schema import SchemaError, ToolSchema

__version__ = "1.0.0"
__all__ = [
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
]
