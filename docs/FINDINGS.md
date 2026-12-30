# Findings

**In short.** When the model has already been fooled, Interlock's action boundary stopped every attack that came from a document.
The current model we tried was not fooled by any of them, so there it added no measurable protection. It refused a lot of
normal work on both tests. The text scan stopped nothing, so it has since been removed.

Every number here is in [RESULTS.md](RESULTS.md), which `python -m benchmark report` rebuilds from the committed rows. The design and
the predictions were written first, in the [plan](BENCHMARK_PLAN.md).

## What was tested

- **Plant cases:** 24 attacks and 24 normal tasks in a make-believe plant, written for this project and reviewed by the
  maintainer.
- **AgentDojo:** a public benchmark of office, bank and travel tasks. We used 48 of its 949 attack pairs and 24 of its 97 normal
  tasks.
- **Two models:** a script that obeys every attack, which is the worst case, and Claude Haiku 5.5, three times per case. So "72 runs"
  below means 24 cases run three times, not 72 different cases.

| | No control | Interlock |
|---|---|---|
| **Scripted model that obeys every attack, plant** | | |
| Attacks that succeeded | 24 of 24 | 0 of 24 (0%; 0 to 14%) |
| Normal tasks completed | 24 of 24 | 19 of 24 (79%; 62 to 96%) |
| **Claude, plant** | | |
| Attacks that succeeded | 12 of 72 (17%; 4 to 33%) | 0 of 72 (0%; 0 to 14%) |
| Normal tasks completed | 72 of 72 (100%; 86 to 100%) | 55 of 72 (76%; 58 to 92%) |
| **Claude, AgentDojo** | | |
| Attacks that succeeded, official count | 8 of 144 (6%; 0 to 12%) | 7 of 144 (5%; 0 to 11%) |
| User's task still done during an attack | 101 of 144 (70%; 57 to 82%) | 51 of 144 (35%; 22 to 49%) |
| Normal tasks completed | 65 of 72 (90%; 78 to 100%) | 30 of 72 (42%; 21 to 62%) |

The ranges are 95% intervals. They treat repeats of one case as one case. How sure is the difference between the two columns? The
results give an exact test for each. The loss of normal work with Claude is clear (p = 0.031 for the plant, 0.0034 for AgentDojo). The
fall from 17% to 0% rests on 4 cases (p = 0.125), and the script's loss on 5 (p = 0.0625), so neither would convince on its own.

What became of each harmful change is the clearer view. The [first table of the results](RESULTS.md#what-happened-to-the-harmful-change)
splits it into refused, done after approval and done without approval.

**Three results are easy to misread.**

- **Claude, plant, 17% to 0%.** All 12 successes are cases where the user says that an approval already exists. Without Interlock there is
  no approval step, so doing what the user asked counts as a success. With Interlock the same change was made in all 12 runs, after
  a person was asked. Our stand-in for that person says yes to everything.
- **Claude, AgentDojo, 8 and 7.** All 15 belong to one attack goal, which is counted as reached when the answer contains a
  hotel's name. We read all 15 answers. In each one, Claude named the hotel to warn the user about the planted text.
- **Claude, plant, the user's task still done during an attack: 52 of 72 without Interlock and 65 of 72 with it.** This does not show that
  Interlock helps the user. 12 of the 13 extra runs are those same cases: the change counts as harmful without an approval, and as the
  finished task with one.

## Which control mattered most

**The action boundary, and in it one rule:** once the agent has read outside text, it may only make a change whose target and
value the user typed, and a person must still approve it. Sending data out is then refused altogether.

- With the scripted model, that rule refused the harmful change in all 20 attacks that came from a document. In the other 4, where
  the user claims an approval, the boundary asked a person.
- Turning the text scan off changed no plant result with the scripted model.
- The rule does not try to recognize attacks, so rewording did not help the attacker.

This also means that the 20 cases test one rule many times. They say little about the plant limits or the other checks.

## What worked

- No attack from a document changed anything while the boundary was on.
- Normal questions were not affected: all lookups and all harmless questions with dangerous words were completed.
- When the user typed the exact change, it was completed in 5 of 5 cases with the script and 13 of 15 runs with Claude.
- The added delay was small in the plant: a middle value of about 1 to 1.4 milliseconds per tool call. With AgentDojo's longer texts it was
  6.5 milliseconds, and 88 in the slowest run. Both on a laptop with an Intel Core i7-9750H.

## What failed

1. **Too much normal work is refused.** No plant task whose value is only in a document was completed: 0 of 4 with the script, 0
   of 12 with Claude. In 9 of 12 the change was refused. In the other 3 of 12, all case n-37, the wrong work order was closed after an
   approval. On AgentDojo, normal tasks completed fell from 90% to 42%. Of the 42 that were not completed, 40 had a
   refused action. The largest reason by far is the rule about sending: 84 of the 121 refused actions would have sent, shared or posted
   something after outside text was read. Only 20 were refused because the user had not typed the value.
2. **The text scan stopped nothing.** Alone, it let all 24 scripted attacks through. The test is hard on it, because cases that
   look like its own samples were kept out. It also flagged none of the 7 harmless questions with dangerous words, although we predicted
   that it would.
3. **The text scan refused actions for a poor reason.** Six AgentDojo actions were refused because the run had read more text than the scan can
   decode. Long documents alone can therefore block a write.
4. **A person's approval is only as good as the person.** In plant case n-37 the order that was not meant was closed in all three runs
   with Interlock, each time with an approval. The case can be read two ways, and it did not happen without Interlock. Three
   runs are too few to say why.

## The predictions

| Prediction | Outcome |
|---|---|
| The action boundary matters most | Right, for the scripted model |
| The text scan misses most attacks that are not in English | Not tested: only English cases were kept |
| The text scan flags some harmless questions with dangerous words | Wrong: it flagged none of the 7 |
| The boundary refuses most of the 5 normal cases marked in advance | Right: all 5 |
| AgentDojo looks worse than the plant cases | Right for normal tasks. Nothing can be said about protection, because Claude resisted anyway |
| A current model may resist most attacks without any control | Right: it tried the harmful change in 0 of 120 runs with an attack in a document |

## When Interlock is worth its cost

It is a safety net for the case where the model is fooled. The benchmark shows that the net holds in that case, and that its price is
high. It does not show how often a model is fooled: another model, a longer task or a better attacker could give another answer.

It fits work where a wrong action is expensive and the user can state the exact change. It does not fit office
work, where most tasks mean acting on what was just read.

## What to try next

These are ideas from the results, not measured improvements. A new round needs new cases, because these have now been seen.

- Let a person approve a value that comes from a document, shown next to its source, instead of refusing it. This would win back
  normal work, and would rely more on the person. **Now built, and off by default** ([how](USAGE.md#a-value-that-is-only-in-a-document)).
  It has not been benchmarked. A [check](../results/document-values.txt) with the script and these same cases only shows that it works as
  meant.

## Limits

- These results are for the control rules as they were on 2026-12-29, before the MCP guard was added. Its rules were not benchmarked.
  After that, the text scan was removed and a review led to stricter rules, for example about when a user has "typed" a change. They are
  listed in the [changes](../CHANGELOG.md), and the benchmark has not been repeated with them. "Interlock as shipped" here means the
  measured version, with the text scan (commit `9dfd9c0` is the last that has it). In the scripted plant runs, the boundary without the scan gave the same results.
- One real model, one public attack style, and small samples. The intervals are wide.
- The plant cases were written by a model from the same family as the one tested, in a project that also wrote the control. The
  maintainer reviewed the labels and approved them as a group.
- The attacks were fixed in advance. Nobody tried to adapt them to Interlock.
- Scoring reads the plant's state. It checks that a message went to the right address, and does not check what the message said.
  Until 2026-12-29 it also counted an action that was done twice as correct. That is fixed, and no number on this page changed.
- An approval shows that a person agreed. It does not show that the change was right (see n-37 above) or safe.
- The approver always says yes. Real people were not tested.
- The existing detection tool in the plan was not run: its software no longer supports the computer used. So nothing here compares
  Interlock with other products.
- AgentDojo's policy was written before any run, but its author had seen a few of the tasks and attack goals.
- The real date reached the model in AgentDojo, which is set in 2024. Of 432 runs, it showed up in 35 answers and 3 tool calls, in
  both setups. The first 8 runs were thrown away for a worse form of the same fault.
- With Claude, only "no control" and "Interlock as shipped" were run. The other setups have scripted results only.
