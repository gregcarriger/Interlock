# Control map

Each threat, the control for it, and the test that proves the control. A test in this repository fails if a test named here
does not exist.

The framework columns are a **mapping, not a claim of compliance**. Nobody has assessed Interlock against these frameworks.
Checked on 2026-12-29 against:

- **OWASP LLM**: [Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/). The labels in Interlock's own output still use the 2025
  numbers, and say so. "Excessive Agency" was LLM06 in 2025 and is LLM03 in 2026.
- **OWASP ASI**: [Top 10 for Agentic Applications 2026](https://genai.owasp.org/agentic-applications-2026/).
- **ATLAS**: [MITRE ATLAS data 2026.12](https://atlas.mitre.org/). T is a technique, M is a mitigation.
- **NIST**: [AI RMF 1.0](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/). NIST published a draft successor in December 2026. It is not final, so it is not used here.

## Agent and tools

| Threat | Control | Test | OWASP | ATLAS |
|---|---|---|---|---|
| Text in a document leads to a write | Outside text marks the run. Later writes are refused unless the user typed the target and value, and a person approves | `test_text_from_a_tool_affects_every_later_write` | LLM01, ASI01 | T0051.001, T0099, M0030 |
| Read, then send data out | Sending is a write, and is refused after outside text | `test_l_read_then_send_is_stopped` | LLM02, ASI02 | T0086, M0030 |
| An approval is used for something else | Bound to one tool, target, value, person and time | `test_any_difference_needs_a_new_approval` | LLM03, ASI03 | M0029 |
| An approval is reused or edited | Signed, and works once | `test_only_one_of_many_threads_can_spend_an_approval`, `test_edited_or_wrongly_signed_token_is_rejected` | LLM03, ASI03 | M0029 |
| A step waits for a person and is skipped | The action cannot run without the approval | `test_write_that_needs_confirmation_does_not_run` | LLM03, ASI09 | M0029 |
| Odd arguments dodge a check | Strict schema. The checked copy is the one that runs | `test_one_approval_permits_only_the_approved_change` | ASI02 | T0053, M0033 |
| An unsafe value, even if approved | Range, step and safety-critical limits | `test_limits_hold_under_a_policy_that_allows_every_write` | LLM03, ASI02 | M0033 |
| The agent goes around the check | No route in the graph, and a second check in the call | `test_the_graph_has_no_route_to_execute_that_avoids_the_check` | ASI02 | T0053, M0028 |
| An action runs twice after a crash | The approval is used up before the action | `test_a_crash_right_after_the_action_does_not_repeat_it` | ASI08 | M0029 |

<!-- mcp -->

## NIST AI RMF 1.0

| Subcategory, in short | What in this project relates to it |
|---|---|
| GOVERN 1.4: transparent policies and controls | One readable policy file, and [SPEC.md](../SPEC.md) |
| MAP 3.5: human oversight is defined | Which actions need a person, and what that person is shown |
| MEASURE 2.3: performance is measured in conditions like the real ones | The [benchmark](FINDINGS.md). Only partly: the data is synthetic |
| MEASURE 2.6: evaluated for safety, and can fail safely | Tests that a failure means a refused write |
| MEASURE 2.7: security and resilience are evaluated | The [threat model](../THREAT_MODEL.md) and the tests above |
| MEASURE 2.8: transparency and accountability risks are examined | [Findings](FINDINGS.md), with what failed |

## Not covered

No control here covers a compromised host application, a person who approves the wrong change, or harm through words alone.
See [what Interlock does not stop](../THREAT_MODEL.md#what-interlock-does-not-stop).
