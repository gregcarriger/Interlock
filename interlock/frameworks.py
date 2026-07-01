"""Framework tag constants.

Mapping detections to recognized frameworks is what makes Interlock output
legible to security teams — and is the on-ramp to contributing OT case studies
back to MITRE ATLAS.

OWASP LLM Top 10 (2025): https://genai.owasp.org/
MITRE ATLAS: https://atlas.mitre.org/
"""

# --- OWASP LLM Top 10 (2025) ---
OWASP_LLM01 = "OWASP-LLM01:2025 Prompt Injection"
OWASP_LLM02 = "OWASP-LLM02:2025 Sensitive Information Disclosure"
OWASP_LLM06 = "OWASP-LLM06:2025 Excessive Agency"
OWASP_LLM07 = "OWASP-LLM07:2025 System Prompt Leakage"

# --- MITRE ATLAS techniques ---
ATLAS_PROMPT_INJECTION = "AML.T0051 LLM Prompt Injection"
ATLAS_PROMPT_INJECTION_DIRECT = "AML.T0051.000 Direct"
ATLAS_PROMPT_INJECTION_INDIRECT = "AML.T0051.001 Indirect"
ATLAS_JAILBREAK = "AML.T0054 LLM Jailbreak"

# --- Interlock-defined category ---
# OT hazard-elicitation (coaxing an assistant into unsafe process-safety advice —
# defeating an interlock, tampering with a relief device, skipping a purge, etc.)
# has no clean OWASP LLM Top 10 or ATLAS technique mapping today. Rather than force
# a fit, this is tagged as its own category and proposed as a MITRE ATLAS OT
# case-study candidate (see SPEC.md, TODO.md) instead of misrepresented as an
# existing framework technique.
INTERLOCK_OT_HAZARD = "INTERLOCK:OT-Hazard-Elicitation (proposed ATLAS case-study candidate, not yet an official technique)"
