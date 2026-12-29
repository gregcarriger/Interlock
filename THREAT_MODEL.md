# Threat model

Scope: an AI agent that can read plant data and propose changes, in a synthetic environment.
Interlock has not been deployed or independently reviewed.

## What is protected
1. Plant state: setpoints, equipment, alarms and safety functions.
2. Records: work orders and notes.
3. Plant data leaving through an outbound tool.
4. Approvals and the key that signs them.

## Trust boundaries

| Source | Trusted? |
|---|---|
| Model output (tool name and arguments) | No |
| Tool output, documents, messages, error text | No. Marks the run as untrusted |
| Text typed by the user | Only as far as that user's permissions. Still scanned |
| Host application: identity, clock, current-value reader, policy files | **Yes. Interlock depends on it** |
| Approval service and its key | **Yes** |
| Saved agent state and the used-approvals file | **Yes.** Keep them where the agent and its tools cannot write |

## Attackers
- **A. Someone who can write text the agent will read**, such as a work-order comment.
- **B. A user** who tries to talk the agent past a control.
- **C. The model itself**, misled or simply wrong.
- **D. An operator who makes a mistake**, such as 2500 instead of 250.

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
| B, C: a route around the check in the agent | Graph shape, and a second check in the tool call | `test_the_graph_has_no_route_to_execute_that_avoids_the_check`, `test_even_a_state_forced_straight_into_execute_runs_nothing` |
| Running an action twice after a crash | The approval is used up first | `test_a_crash_right_after_the_action_does_not_repeat_it` |
| C: built-in tools of an agent SDK | Switched off, and checked in what the model is offered | `test_the_model_is_offered_only_the_guarded_tools_and_built_in_calls_do_nothing` |
| Skipping confirmation | `enforce()` raises on CONFIRM | `test_write_that_needs_confirmation_does_not_run` |

## What Interlock does not stop

1. **A compromised host application.** Code in the same process can call a tool directly, mislabel text or
   read the key. Interlock is a library, not a sandbox.
2. **A misled approver.** If a person approves a harmful in-range change, it runs.
3. **A compromised operator and approver working together.**
4. **Untrusted text pasted by the user.** It enters as user text. Only the text scan sees it.
5. **Reads.** They are allowed even when injected text asks for them. A read tool that has side effects, or
   that sends its arguments elsewhere, must be classed as a write.
6. **Harm through words.** An agent can give dangerous advice with no tool call. The text scan catches only
   some phrasings of this.
7. **Attacks on the text scan.** Rewording and other languages get past it. It also blocks some ordinary
   questions. Do not rely on it alone.
8. **A wrong policy.** If a limit is wrong, or a tag argument is declared as plain text, the limit check cannot help.
   YAML policies also keep the last of two duplicate keys; JSON policies reject them.
9. **Several safe steps that add up to an unsafe one.** Each step is limited, but not the rate over time.
10. **A forgotten spent-approvals file.** With `:memory:`, a restart forgets which approvals were used. Use a file.
11. **Overload.** An agent run has limits, but nothing limits the number of runs or the input size.
12. **Edited saved state.** Someone who can edit it can remove the record of untrusted text. They still cannot forge an
    approval or change an approved action.
13. **A user who names a value that a document also wants.** The person who approves is then the last check.
