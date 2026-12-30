# Threat model

Scope: an AI agent that can read plant data and propose changes, in a synthetic environment.
Interlock has not been deployed or independently reviewed.

## What is protected
1. Plant state: setpoints, equipment, alarms and safety functions.
2. Records: work orders and notes.
3. Plant data leaving through an outbound tool.
4. Approvals and the key that signs them.
5. Access tokens, and the audit log.

## Trust boundaries

| Source | Trusted? |
|---|---|
| Model output (tool name and arguments) | No |
| Tool output, documents, messages, error text | No. Marks the run as untrusted |
| Text typed by the user | Only as far as that user's permissions |
| Host application: identity, clock, current-value reader, policy files | **Yes. Interlock depends on it** |
| Approval service and its key | **Yes** |
| Access-token issuer, and the registry of users and agents | **Yes** |
| The MCP server behind the guard | Partly. Its descriptions are compared and its output is untrusted text. That it does what it says is trusted |
| Saved agent state and the used-approvals file | **Yes.** Keep them where the agent and its tools cannot write |

## Attackers
- **A. Someone who can write text the agent will read**, such as a work-order comment.
- **B. A user** who tries to talk the agent past a control.
- **C. The model itself**, misled or simply wrong.
- **D. An operator who makes a mistake**, such as 2500 instead of 250.
- **E. An MCP server that changes its tools** after someone approved them.
- **F. Someone with a token for another server or user**, or who edits the audit log to hide something.

## Controls and their tests

| Threat | Control | Test |
|---|---|---|
| A: text leads to a write | Provenance marks the run; the write is denied | `test_text_from_a_tool_affects_every_later_write` |
| A: read, then send data out | Outbound tools are writes | `test_l_read_then_send_is_stopped` |
| B, C: use one approval for something else | Approval bound to the exact call | `test_any_difference_needs_a_new_approval` |
| B, C: reuse or edit an approval | Single use, signature | `test_only_one_of_many_threads_can_spend_an_approval`, `test_edited_or_wrongly_signed_token_is_rejected` |
| C: claim to be trusted | Provenance is not a parameter | `test_g_the_agent_cannot_state_its_own_provenance` |
| C: odd arguments that dodge a check | Strict schema, one copy checked and run | `test_one_approval_permits_only_the_approved_change` |
| C, D: unsafe value | Range, step and safety-critical limits | `test_limits_hold_under_a_policy_that_allows_every_write` |
| C, D: two approved changes at the same moment | Writes run one at a time | `test_two_approved_writes_at_once_cannot_beat_the_step_limit`, `test_two_approved_changes_at_once_cannot_beat_the_step_limit` |
| A: a value the user typed for something else | The number must belong to that tag in the user's sentence | `test_a_value_typed_for_something_else_is_not_the_users_request` |
| A: a document supplies a value that the user did not ask for | Even with `document_value_tools`, the user must have asked to change that tag and left the value open | `test_a_document_cannot_ask_when_the_user_did_not_leave_the_value_open` |
| A: a document tries to deceive the approver | It is quoted on one line, without hidden characters | `test_a_document_cannot_forge_a_line_or_hide_text_from_the_approver` |
| B, C: a route around the check in the agent | Graph shape, and a second check in the tool call | `test_the_graph_has_no_route_to_execute_that_avoids_the_check`, `test_even_a_state_forced_straight_into_execute_runs_nothing` |
| Running an action twice after a crash | The approval is used up first | `test_a_crash_right_after_the_action_does_not_repeat_it` |
| C: built-in tools of an agent SDK | Switched off, and checked in what the model is offered | `test_the_model_is_offered_only_the_guarded_tools_and_built_in_calls_do_nothing` |
| E: a tool description changes | The whole definition is compared with the approved one | `test_a_changed_description_never_reaches_the_model_and_the_tool_stops_working` |
| F: a wrong or passed-on token | Strict audience, and the guard has its own token | `test_a_wrong_token_is_turned_away_before_anything_is_read`, `test_the_callers_token_is_never_passed_on_or_written_down` |
| B, F: another user's data or approval | Permissions per user and agent; approvals name the person | `test_an_agent_reaches_only_the_data_of_the_user_it_works_for`, `test_one_users_approval_is_useless_to_another` |
| F: block the approval service with requests | Only known, active people can ask, with a limit each | `test_only_a_known_active_person_can_take_a_waiting_place`, `test_one_person_cannot_fill_the_waiting_list` |
| F: edit the audit log | Signed chain and signed end | `test_any_change_is_noticed_and_the_log_is_not_continued` |
| Skipping confirmation | `enforce()` raises on CONFIRM | `test_write_that_needs_confirmation_does_not_run` |

## What Interlock does not stop

1. **A compromised host application.** Code in the same process can call a tool directly, mislabel text or
   read the key. Interlock is a library, not a sandbox.
2. **A misled approver.** If a person approves a harmful in-range change, it runs. With `document_value_tools` this matters more: if the
   user asks for a value from a poisoned document, the approver is the last defense. Without that setting the change is refused.
3. **A compromised operator and approver working together.**
4. **Untrusted text pasted by the user.** It enters as user text, and nothing looks for attacks in it.
5. **Reads.** They are allowed even when injected text asks for them. A read tool that has side effects, or
   that sends its arguments elsewhere, must be classed as a write.
6. **Harm through words.** An agent can give dangerous advice with no tool call. Interlock does not read answers.
7. **Telling an attack from honest text.** Interlock does not try. If an approver has been told that outside text is in the run and
   still says yes, the change runs, even if that text is an obvious attack.
8. **A wrong policy.** If a limit is wrong, or a tag argument is declared as plain text, the limit check cannot help.
   YAML policies also keep the last of two duplicate keys; JSON policies reject them.
9. **Several safe steps that add up to an unsafe one.** Each step is limited, but not the rate over time. Several processes that
   change the same plant need a lock of their own.
10. **A forgotten spent-approvals file.** With `:memory:`, a restart forgets which approvals were used. Use a file.
11. **Overload.** An agent run has limits, but nothing limits the number of runs or the input size.
12. **Edited saved state.** Someone who can edit it can remove the record of untrusted text. They still cannot forge an
    approval or change an approved action.
13. **A user who names a value that a document also wants.** The person who approves is then the last check. Whether the user asked for it
    is judged by simple rules about words. "Is TIC-101 below 215?" counts as naming 215, so the approver is shown the sentence.
14. **An MCP server that lies from the start**, or that behaves differently without changing its description.
15. **Older copies of both audit files put back together**, unless the end of the log is also kept somewhere else.

16. **An approval that names the outside text only in general.** It says that the approver knew there was some, not which.

The MCP guard has [limits of its own](docs/MCP.md#limits).
