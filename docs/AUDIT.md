# Self-audit, December 2026

The first version of Interlock allowed actions it should have stopped. This is the list, with what changed.
Tests are in `tests/test_audit_regressions.py` unless noted. They were committed before the fixes and failed then.

**Later the same month the text scan was removed**, so rows h, j, k, p, t, u and x are history and their tests are gone. The
[findings](FINDINGS.md) say why.

**Root cause.** When the old code could not read an argument, it skipped the limit check. A valid approval then
allowed the call before later checks ran. Now anything unreadable is denied, and approvals come after every denial.

| | Found | Status |
|---|---|---|
| a | An approval for one tag also allowed other tools, such as `override_safety` | Fixed: bound to the exact call |
| b | An unsafe value was missed beside a safe one | Fixed: strict schema |
| c | `NaN`, `"2500 degC"`, nested or renamed values skipped the limits | Fixed: strict schema |
| d | `pic-305` dodged the safety-critical rule for `PIC-305` | Fixed: exact names |
| e | The step limit was never applied | Fixed: trusted reader, denied if unavailable |
| f | A call needing confirmation still ran | Fixed: `enforce()` raises |
| g | The caller could state its own provenance | Fixed for agents using `GuardedRun` (`test_runtime.py`). The host is trusted |
| h | `interlock scan` crashed after a normal install | Fixed: CI runs the installed package |
| i | Links to missing documents | Fixed |
| j | The red-team score overlapped the detector's reference set | A test with held-out cases came later: the [findings](FINDINGS.md) |
| k | The text scan misses rewording and other languages, and blocks some normal questions | **Known limit** |
| l | A read followed by an outbound tool was not covered | Fixed for writes and outbound tools (`test_runtime.py`). Reads stay allowed |
| m | The safety-critical rule was skipped when a call had no value | Fixed |
| n | Tags with no limits accepted any value | Fixed: denied |
| o | Approvals could be reused, and a misspelled file widened them | Fixed: signed and single-use (`test_approval.py`) |
| p | Weaker injection signals did not stop an approved write | Fixed |
| q | The allowlist skipped confirmation near a limit | Fixed |
| r | The denylist could be dodged by letter case | Fixed: unknown names are denied |
| s | A typo in a limits file removed the limit | Fixed: strict loading |
| t | A payload could hide behind decoys or inside an argument | Fixed for these cases: hitting the decoding cap is a finding |
| u | A crashed detector looked like a clean result | Fixed: reported, and writes are denied |
| v | Arguments could change after the check | Fixed: read-only copy |
| w | `interlock guard` returned success for CONFIRM | Fixed: exit code 3 |
| x | The log scanner ignored tool calls | Fixed: writes are listed and arguments scanned |

Tests from the first version that expected the old behavior were changed to expect a denial. Examples: a tag
with no limits, and switching the limits off.
