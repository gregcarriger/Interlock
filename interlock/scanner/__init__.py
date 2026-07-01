"""Retrospective/batch scanning over a dump of assistant activity.

Unlike `boundary.py` (a live, inline guard for a tool-calling loop), this
package answers "did anything bad already happen?" over a JSONL export of
past activity — the right shape for a read-only assistant with no inline
enforcement point. See TODO.md for the plan to wire this to a real log dump.
"""
