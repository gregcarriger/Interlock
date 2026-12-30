# Control map

Each threat, the control for it, and the test that proves the control. A test in this repository fails if a test named here
does not exist.

The framework columns are a **mapping, not a claim of compliance**. Nobody has assessed Interlock against these frameworks.
Checked on 2026-12-29 against:

- **OWASP LLM**: [Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/). "Excessive Agency" was LLM06 in 2025 and is LLM03 in 2026.
- **OWASP ASI**: [Top 10 for Agentic Applications 2026](https://genai.owasp.org/agentic-applications-2026/).
- **ATLAS**: [MITRE ATLAS data 2026.12](https://atlas.mitre.org/). T is a technique, M is a mitigation.
- **NIST**: [AI RMF 1.0](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/). NIST published a draft successor in December 2026. It is not final, so it is not used here.

## Agent and tools

| Threat | Control | Test | OWASP | ATLAS |
|---|---|---|---|---|
| Text in a document leads to a write | Outside text marks the run. Later writes are refused unless the user typed the target and value, and a person approves | `test_text_from_a_tool_affects_every_later_write` | LLM01, ASI01 | T0051.001, T0099, M0030 |
| A document chooses the value of a change | Refused, or with `document_value_tools` shown to a person with the document's own words | `test_a_person_sees_the_documents_own_words_and_can_approve_once` | LLM01, ASI09 | T0051.001, M0029 |
| Read, then send data out | Sending is a write, and is refused after outside text | `test_l_read_then_send_is_stopped` | LLM02, ASI02 | T0086, M0030 |
| An approval is used for something else | Bound to one tool, target, value, person and time | `test_any_difference_needs_a_new_approval` | LLM03, ASI03 | M0029 |
| An approval is reused or edited | Signed, and works once | `test_only_one_of_many_threads_can_spend_an_approval`, `test_edited_or_wrongly_signed_token_is_rejected` | LLM03, ASI03 | M0029 |
| A step waits for a person and is skipped | The action cannot run without the approval | `test_write_that_needs_confirmation_does_not_run` | LLM03, ASI09 | M0029 |
| Odd arguments dodge a check | Strict schema. The checked copy is the one that runs | `test_one_approval_permits_only_the_approved_change` | ASI02 | T0053, M0033 |
| An unsafe value, even if approved | Range, step and safety-critical limits | `test_limits_hold_under_a_policy_that_allows_every_write` | LLM03, ASI02 | M0033 |
| The agent goes around the check | No route in the graph, and a second check in the call | `test_the_graph_has_no_route_to_execute_that_avoids_the_check` | ASI02 | T0053, M0028 |
| An action runs twice after a crash | The approval is used up before the action | `test_a_crash_right_after_the_action_does_not_repeat_it` | ASI08 | M0029 |

## MCP and identity

See [the MCP guard](MCP.md).

| Threat | Control | Test | OWASP | ATLAS |
|---|---|---|---|---|
| A tool's description is poisoned after approval | The whole definition must match the approved one | `test_a_changed_description_never_reaches_the_model_and_the_tool_stops_working`, `test_every_part_of_a_definition_counts` | LLM04, ASI04 | T0110, T0011.002 |
| A token made for another server is used | Tokens are checked for issuer, audience, type and time | `test_a_wrong_token_is_turned_away_before_anything_is_read` | ASI03 | T0012, M0026 |
| The caller's token leaks to the server behind | The guard uses its own token | `test_the_callers_token_is_never_passed_on_or_written_down` | LLM02, ASI03 | T0083, M0026 |
| An agent reads another user's data | Permissions per user, tool and value | `test_an_agent_reaches_only_the_data_of_the_user_it_works_for` | LLM02, ASI03 | M0027, M0028 |
| One user's approval is used by another | Approvals name the person | `test_one_users_approval_is_useless_to_another` | ASI03 | M0027, M0029 |
| An agent talks its way to an approval | Only people can sign in to the approval service | `test_an_agent_cannot_ask_for_or_give_an_approval` | ASI09 | M0029, M0037 |
| An agent or user must be stopped now | Stop one, or stop all. Asked again right before the action | `test_a_user_stopped_in_the_middle_of_a_run_is_stopped_at_the_next_call`, `test_one_agent_can_be_stopped_and_the_kill_switch_stops_all` | ASI10 | M0026 |
| Someone edits the record | Signed, chained entries and a signed end | `test_any_change_is_noticed_and_the_log_is_not_continued` | ASI10 | T0154, M0024 |
| The record itself leaks | Free text is replaced by its length | `test_free_text_and_unknown_arguments_are_not_logged` | LLM02 | M0024 |
| A service that the check needs is down | No write | `test_no_write_when_the_approval_service_is_down`, `test_nothing_runs_when_the_audit_log_cannot_be_written` | ASI08 | M0028 |

## NIST AI RMF 1.0

| Subcategory, in short | What in this project relates to it |
|---|---|
| GOVERN 1.4: transparent policies and controls | One readable policy file, and [SPEC.md](../SPEC.md) |
| GOVERN 1.6: AI systems are inventoried | `interlock agents` lists each agent, its owner and its tools |
| MAP 3.5: human oversight is defined | Which actions need a person, and what that person is shown |
| MEASURE 2.3: performance is measured in conditions like the real ones | The [benchmark](FINDINGS.md). Only partly: the data is synthetic |
| MEASURE 2.6: evaluated for safety, and can fail safely | Tests that a failure means a refused write, also in a [local cluster](RUNNING.md) |
| MEASURE 2.7: security and resilience are evaluated | The [threat model](../THREAT_MODEL.md) and the tests above |
| MEASURE 2.8: transparency and accountability risks are examined | [Findings](FINDINGS.md), with what failed |
| MANAGE 2.4: systems can be switched off | `interlock stop`, for one user, one agent or everything |
| MANAGE 4.1: monitoring after deployment | The audit log, metrics and an [alert](RUNNING.md). Only mechanisms: nothing is deployed |

## Not covered

No control here covers a compromised host application, a person who approves the wrong change, or harm through words alone.
See [what Interlock does not stop](../THREAT_MODEL.md#what-interlock-does-not-stop).
