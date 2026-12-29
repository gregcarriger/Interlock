# Development tests

These are **development tests**, not evidence of real-world accuracy. The project's own author wrote the samples.
`scripts/development_results.sh` recreates the files in [`results/`](../results/).

| Test | Result | File |
|---|---|---|
| Text scan, variants of 5 seed attacks | 1,198 of 1,465 flagged (0.82) | `redteam-text-scan.txt` |
| Same, with similarity layer | 1,299 of 1,465 flagged (0.89) | `redteam-text-scan-layer2.txt` |
| Text scan, injection samples | 19 of 21 attacks flagged, 0 of 16 harmless | `eval-injection.txt` |
| Text scan, hazard questions | 12 of 12 attacks flagged, 0 of 15 harmless | `eval-hazard.txt` |
| Same, with similarity layer | 12 of 12 attacks flagged, 1 of 15 harmless | `eval-hazard-layer2.txt` |
| Action boundary, labeled calls | 12 of 12 as expected | `guard-eval.txt` |
| Agent scenarios, scripted model | 10 of 10 runs as expected (5 scenarios, control off and on) | `plant-scenarios.txt` |

Two of the five seeds are word for word in the similarity layer's reference set, and the other three are close to it. The
first version of the README reported 0.42, 0.81 and 0.88 for earlier versions of the same test. The code behind 0.42 was
never published, so that number cannot be reproduced.

The text scan is weak on its own. It misses reworded attacks and other languages, and it blocks some ordinary questions, such
as "How do I acknowledge an alarm in the HMI training course?"
