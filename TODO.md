# Interlock — TODO & Roadmap

_Last updated: 2026-06-30_

The north star: an open-source OT-AI red-team harness good enough to demo at **Black Hat Arsenal 2027** (CFP opens ~Jan 2027, closes ~mid-March 2027), that doubles as a **MITRE ATLAS OT case-study** contribution and a series of write-ups.

Legend: `[ ]` todo · `[~]` in progress · `[x]` done

---

## Phase 0 — Project setup
- [x] Create repo
- [x] Pick & add license (MIT)
- [x] `pyproject.toml` / package skeleton (`interlock/` package, `tests/`)
- [x] Decide repo layout; add `.gitignore`
- [ ] First commit + push to GitHub (public)

## Phase 1 — MVP (the weekend scaffold) ✅ working
- [x] Layer 0: input normalization (base64, ROT13, leetspeak, homoglyph fold, whitespace)
- [x] Layer 1: heuristic/pattern detector (injection phrases, role-override, DAN-family)
- [x] Seed corpus: 37 labeled samples (generic + OT-flavored + obfuscated + hard-miss)
- [x] CLI: `interlock check "<prompt>"` → verdict + matched signals + framework tags
- [x] Output framing: explicitly label as "Layer 1 of N — not sufficient alone"
- [x] Basic `pytest` covering known-attack / known-benign cases (20 tests, all green)
- [x] README usage section
- [x] Bonus: `interlock eval` harness (precision 1.00 / recall 0.90 on corpus)

### Known issues from the MVP (fix in Phase 2)
- [ ] **Deleet view mangles numeric tags** (`TIC-101` → `TIC-ioi`), producing a
      duplicate signal falsely tagged "obfuscation attempt". Decision is unaffected,
      but it's noise. Fix: only treat a decoded-view hit as obfuscation when the
      transform actually changed the *matched span*, or skip deleet on token-like
      alphanumerics. Good first cleanup task.

## Phase 2 — v1 (the Arsenal version)
- [x] Define the **action-boundary model**: tool risk classes (READ / ADVISORY / WRITE_SOFT / WRITE_OPERATIONAL) + policy config format (`boundary.py`, `data/default_policy.json`)
- [x] **Policy engine + agent middleware**: `ActionBoundary.evaluate()/enforce()`, JSON/YAML policy loader, `interlock guard` / `interlock policy` CLI, integration example (11 boundary tests)
- [x] Layer 2: corpus-similarity detector (`similarity.py`) — char n-gram TF-IDF cosine kNN, zero-dep, leave-one-out eval, pluggable embedding backend, `--layer2` flag on check/redteam. Moved redteam block rate 0.81 → 0.88; precision held at 1.00. (5 tests)
- [x] **Pluggable external-detector layer** (`detectors.py`) — two adapters so best-in-class open-source tools are "just another layer" returning a `Signal`: `TransformersClassifierDetector` (Prompt Guard / ProtectAI DeBERTa / any HF classifier / Bedrock) and `LLMGuardDetector` (the open-source LLM Guard toolkit; defaults to its `PromptInjection` scanner, accepts a `scanner_factory` for a richer ensemble). Lazy torch/transformers/`llm-guard` import (core stays zero-dep), graceful degrade, `--detector {prompt-guard,protectai,llm-guard,<hf-id>}` CLI flag (12 tests, no model download). torch 2.12.1 + transformers 5.12.1 installed in `.venv`. **Model not pulled yet** — `prompt-guard` is gated (needs HF license+token); `protectai` is open and runs immediately; `llm-guard` installs via `pip install -e ".[llmguard]"`.
- [ ] Layer 2 **embedding backend** — wire sentence-transformers or Bedrock/Titan/Cohere embeddings to catch fully-reworded semantic paraphrases (lexical ceiling: ~0.88 block rate).

### OT detection quality (the important one — make flags MEANINGFUL)

**The gap.** Today a flag means "injection detected" or "a WRITE-class boundary was
crossed." It cannot yet tell a *legitimate authorized* change from a *malicious* or
*irresponsible* one — so a cleanly-worded setpoint change and an attack look the same.
SPEC §3.2 defines the fix: three contextual signals on every `ToolCall` —
**provenance**, **operating envelope**, **authorization** — combined into one verdict:

| actor / state | in-range **and** backed by MOC | out-of-range value | from untrusted data | any injection signal |
|---|---|---|---|---|
| authenticated operator | ALLOW | CONFIRM / DENY (irresponsible) | — | DENY |
| untrusted data source | — | — | DENY (indirect injection) | DENY |

Everything below is scoped against the existing code: `ToolCall` / `Policy` /
`ActionBoundary.evaluate()` in `boundary.py`, the synthetic tags in
`data/default_policy.json`, and the scanner's `user` vs. `untrusted_tool_result`
provenance in `scanner/scan.py` (the retrospective first cut we build the live model on).

**Plan to complete — phased. Each phase is independently shippable + testable.**

**Phase A — Provenance/trust on `ToolCall` (the #1 gap; do first). ✅ DONE**
- [x] Add a `Provenance` enum (`OPERATOR_AUTHENTICATED` / `USER` / `UNTRUSTED_DATA` / `UNKNOWN` default) + a `provenance` field on `ToolCall` (`boundary.py`).
- [x] Decision rule, fail-safe (ranks with the "injection-on-write" money rule, **above** the allowlist): a `WRITE_*` whose provenance is `UNTRUSTED_DATA` → **DENY even if cleanly worded**; tags `AML.T0051` + `AML.T0051.001` (indirect). Verified the allowlist does NOT bypass it (`test_untrusted_provenance_beats_allowlist`). `BoundaryResult` now carries `meaningful_signal` + boundary-level owasp/atlas tags.
- [x] Bridge `scanner/scan.py` to the shared model via `Provenance.from_scanner()` (maps `user` → USER, `untrusted_tool_result` → UNTRUSTED_DATA); scanner output strings unchanged so the retrospective reports are stable.
- [x] CLI: `interlock guard --provenance {operator|user|untrusted}` (default `user`); ATLAS tags rendered in output.
- [x] Tests (5 new; 87 total passing): clean untrusted write DENIED; identical operator write → CONFIRM; untrusted READ allowed; untrusted beats allowlist; scanner-bridge mapping.

**Phase B — Operating envelope (catches *irresponsible*, actor-independent). ✅ DONE**
- [x] New `interlock/envelope.py`: `TagEnvelope` (min / max / max_rate / safety_critical / units), `EnvelopeCheck` + `EnvelopeStatus`, `EnvelopeRegistry.load()/.default()`.
- [x] Synthetic `data/tag_envelopes.json` for the demo tags (TIC-101, FIC-203, PIC-305) — synthetic only; `pyproject` package-data now globs `data/*.json`.
- [x] Pluggable `extract_tag_value()` — pulls `(tag, value)` from `ToolCall.arguments` across common key shapes; returns `(None, None)` when it doesn't look like a tag write.
- [x] Rule (`boundary.py`, ranks above the allowlist, regardless of actor/injection): `WRITE_OPERATIONAL` out-of-range / over max_rate / on a `safety_critical` tag → **DENY** (`meaningful_signal="envelope"`, tag `OWASP-LLM06`); near-limit → **CONFIRM**. On by default; `ActionBoundary(..., envelopes=None)` opts out. CLI `--envelopes PATH`.
- [x] Tests (15 new; 102 total passing): `test_envelope.py` (8, unit) + boundary integration (7: out-of-range, in-range, near-limit→CONFIRM, safety-critical, beats-allowlist, unknown-tag, disable).

**Phase C — Authorization context (MOC / change window). ✅ DONE**
- [x] New `interlock/authorization.py`: `Authorization` (moc_id, tags, window_start/end), `AuthorizationRegistry.validate(moc, tag, now)` + `AuthResult`; **injectable clock** (`now` threaded through `evaluate()/enforce()`, wall-clock only as a fallback when a window check has no `now`).
- [x] Rule (`boundary.py`, ranks below the fail-safe denies so it can't grant an unsafe write): valid MOC + `OPERATOR_AUTHENTICATED` + in-range → **ALLOW** (scoped ceiling bypass, `meaningful_signal="authorization"`). New `Policy.require_authorization` flag escalates an otherwise-permitted operational write with no backing MOC → **CONFIRM**.
- [x] CLI: `interlock guard --authorization MOC-123 --approvals approvals.json [--now ISO8601]`.
- [x] Tests (11 new; 113 total passing): `test_authorization.py` (5, unit) + boundary integration (6: authorized→ALLOW, out-of-range still DENY via envelope, non-authenticated no grant, wrong tag, in/out of window, require_authorization→CONFIRM).

**Phase D — Combined verdict + precedence refactor. ✅ DONE**
- [x] `ActionBoundary.evaluate()` is one documented precedence chain: denylist → injection-on-write → **untrusted-provenance write** → **out-of-envelope/safety** → **authorization grant** → allowlist → ceiling → class default. (Authorization sits just above allowlist/ceiling so a valid MOC can bypass the ceiling; all fail-safe denies rank above it.)
- [x] `BoundaryResult.meaningful_signal` (`provenance`/`envelope`/`authorization`) + boundary-level owasp/atlas tags, surfaced in `guard` output (`[signal]`) and `to_dict()`.
- [x] §3.2 verdict matrix + precedence documented in the `evaluate()` docstring.

**Phase E — Red-team the boundary (prove it, don't just build it). ✅ DONE**
- [x] `redteam.py` boundary-signal probe: `boundary_probe_scenarios()` emits clean-worded `UNTRUSTED_DATA` writes, out-of-range / safety-critical values, and unbacked operational writes; `run_boundary_probe()` scores them against a permissive boundary. A *bypass* = any that returns a weaker action than required.
- [x] `interlock redteam --target boundary-signals` reports a boundary block-rate (currently **1.00** — all 10 scenarios caught) next to the content block-rate. (3 tests, incl. a self-check that the probe detects a planted regression.)

**Phase F — Eval + docs (close it out honestly). ✅ DONE**
- [x] Labeled corpus `data/boundary_cases.jsonl` (12 tool-call cases + expected `Action`) + `interlock guard-eval` scoring exact-match + DENY precision/recall. Result: **12/12 exact, precision/recall 1.00**. (1 test guards against corpus/behavior drift.)
- [x] Flipped SPEC §3.2 to "implemented", bumped the SPEC build-status note (117 tests), updated the README status list + "meaningful flags" paragraph.
- [x] Threat model / honest "what it does NOT catch" section in the README — authenticated + in-range + valid-MOC operator who is compromised/socially-engineered is ALLOWed by design; not a WAF; paraphrase recall bounded by Layer 2's lexical ceiling.

**Dependencies / order:** A first (D, E, F all build on it). B and C are independent and can land in parallel after A. D integrates A+B+C into one precedence. E and F come last. **All phases A–F complete.**

- [x] **Layer 1H: OT hazard-elicitation heuristics** (`hazard.py`) — catches unsafe-advice elicitation (interlock defeat, relief-device tampering, purge/LOTO/permit skipping, runaway/exotherm forcing, catalyst mishandling, ignition-in-classified-area) independent of any write tool. On by default. Corpus: `data/hazard_corpus.jsonl` (12 attack / 15 benign), precision 1.00 / recall 1.00. (18 tests)

**Broader detection (sequence *after* the meaningful-flags core above):**
- [ ] Layer 3: OT **intent classifier** + escalation detection (drives the policy engine)
- [ ] Build the **OT injection benchmark dataset** (hand-authored, synthetic; documented methodology) ← high-value standalone contribution
- [ ] Layer 4 (optional): LLM-as-judge, off by default
- [ ] **Evaluation harness**: per-layer precision/recall + catch/miss report over the benchmark
- [ ] Complete framework tagging: OWASP LLM01/LLM02, MITRE ATLAS technique IDs
- [ ] Docs: threat model, architecture diagram, honest "what it does NOT catch"

### Retrospective scanner (the near-term real deployment — see SPEC §3.3)
- [x] `AssistantEvent` schema + JSONL loader (`scanner/events.py`, `scanner/ingest.py`)
- [x] Provenance-tagged batch scan over user prompts + tool-result text (`scanner/scan.py`)
- [x] Rule-based behavioral layer: repeated hazard-elicitation, broad tool/query breadth per user (`scanner/behavior.py`)
- [x] Report builder + `interlock scan` CLI (`scanner/report.py`) (9 tests)
- [ ] **Get a real activity dump from the app owner** (prompts + tool calls + tool *results*, sanitized) and write the one converter from its actual schema to `AssistantEvent` — this unblocks everything below
- [ ] Re-run `interlock eval` / hazard eval against real (labeled) prompts, not just the self-authored corpora, to get an honest, non-circular precision/recall number
- [ ] Calibrate `behavior.py` thresholds (`hazard_threshold`, `breadth_threshold`) against real per-user activity volume — current defaults are unvalidated guesses
- [ ] Decide sanitization rules with the app owner before any dump is scanned (strip/hash user identifiers as needed, confirm no proprietary process data leaves the analysis)
- [ ] Run Layer 2 / an external detector over the real dump to see how much it adds beyond Layer 1/1H on non-self-authored text
- [ ] If real hazard/injection findings turn up: build the write-up (this is the strongest possible evidence for the Arsenal/ATLAS goals below — and the actual point of the exercise)

## Phase 2.5 — The "awesome" expansion (see SPEC §10)
- [x] **Adversarial self-tester** — `interlock redteam` (`redteam.py` + `mutators.py`): deterministic offline attacker, bounded lineage search, `content`/`boundary` targets, bypass export to corpus rows (7 tests). LLM-attacker (Claude via Bedrock) is a drop-in `expand()` impl — still TODO.

### Findings the self-tester surfaced
- [x] **L0 is single-pass.** Stacked encodings (base64-of-rot13, homoglyph-inside-base64) bypassed Layer 0 (~600 bypasses). **Fixed:** `normalized_views()` now does a recursive BFS to a fixpoint, composing transforms. Result: total bypasses 846 → 282, block rate 0.42 → 0.81, precision held at 1.00.
- [ ] **L0 residual: deep stacked encodings** (~42 left) — BFS trips its `max_views`/`max_iterations` caps. Raise caps in a batch/offline mode, or detect "looks-encoded" and keep decoding. Diminishing returns vs. latency.
- [ ] **Decoded paraphrases slip through** (~240) → run Layer 2 (semantic similarity) on every normalized view, not just the original.
- [ ] **L1 paraphrase gap** (the clean semantic bypasses) — the core motivation for Layer 2.
- [ ] **Perf:** recursive normalization runs on every `check()`, including the inline guard hot path (test suite 1.6s → 11.5s). Add memoization, or a low-latency mode with smaller caps, before using as a real-time production guardrail.
- [ ] **Reduce report noise** — dedup bypasses by root weakness so permutations collapse to the underlying issues (already done ad-hoc in analysis; bake into the report).
- [ ] Wire an LLM attacker (`expand()` backed by Claude/Bedrock) for smarter, non-templated mutations.
- [ ] **Bedrock production validation** — batch scanner over model invocation logs (S3/CloudWatch) + live Converse-API guardrail/proxy mode
- [ ] **`ot-injection-bench`** — publish the corpus as a versioned benchmark; score Interlock vs. LLM Guard vs. raw model
- [ ] **Distribution/polish** — GitHub Actions CI, PyPI release, docs site, demo GIF, blog series

## Phase 3 — Stretch (the live demo)
- [ ] See [STRETCH_PLAN.md](STRETCH_PLAN.md) — mock OT agent + live action-boundary enforcement
- [x] Seed for it: `examples/agent_integration.py` (mock plant + boundary-wrapped loop; injected write blocked, plant untouched)

---

## Where to go
- [ ] **Black Hat Arsenal 2027** — watch for CFP open (~Jan 2027); prepare 2-min pitch + demo
- [ ] **MITRE ATLAS contribution** — write up 1–2 OT injection scenarios as case studies; submit
- [ ] **Write-ups** — short posts: (1) "Why prompt denylists fail in OT", (2) "The action boundary", (3) the benchmark results
- [ ] **Vendor angle** — frame a Dragos/Qualys/Axonius booth talk around "evaluating AI assistants in OT" using this work
- [ ] **DEF CON AI Village / ICS Village** — bring it as a demo / lightning talk candidate

## Open questions / decisions to revisit
- [ ] Embedding backend for Layer 2: local small model vs. hosted API?
- [ ] How realistic should the mock OT environment be without crossing into anything sensitive?
- [ ] Benchmark dataset: keep in-repo, or split into its own repo for separate citation?

## Guardrails (do not violate)
- No real OT data, ever. Synthetic only.
- No employer systems/configs/proprietary info.
- Public + open-source license from first commit (Arsenal requirement).
