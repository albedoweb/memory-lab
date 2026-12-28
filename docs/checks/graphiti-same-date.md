# Graphiti: a contradiction the model names, and dates that leave both facts current

A lead, not a finding. December 25, 2026; graphiti-core 1.0.1, Neo4j 5.26.35. Script:
`scripts/contradictions.py replay-graphiti` (no model: the harness's fake model, fixed correct answers, the old fact
named as contradicted). Two saves per case: "... is A.", then "... is now B."; `reference_time` = time of the save.

| `valid_at` of old / new | Old fact gets `invalid_at`, `expired_at` | Warning or error about it | Repeats |
|---|---|---|---|
| (a) 2026-12-01 / 2026-12-02 | yes, both | none | 3/3 |
| (b) both 2026-12-01T00:00 | no | none | 3/3 |
| (c) both null | no | none | 3/3 |
| (d) null / 2026-12-02 | no | none | 3/3 |

In all 12 the model's answer named the old fact. The only warnings logged are Neo4j notices about properties that do
not exist yet, in all cases alike; `graphiti_core` logged nothing at WARNING or above.

## Code (1.0.1)

- The old fact is ended only if `old.valid_at < new.valid_at`, both non-null
  ([edge_operations.py:830-837](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/utils/maintenance/edge_operations.py#L830-L837)).
  The other branch, for a new fact that carries an end date, is not ours. `main` (6a2a9da, Dec 25) is the same.
- When the model gives no date, Graphiti puts in none. Edge extraction leaves `None` (lines 288-314); a second call
  `EdgeTimestamps` is made if both dates are empty (lines 854-884), and a null answer stays null. `reference_time` is
  stored on the edge and not copied to `valid_at` in `add_episode`.

## Can (b)-(d) happen with a correct model, for a sentence without a date?

- Both prompts say for a present-tense fact: set `valid_at` to the reference time
  ([extract_edges.py:168, 271](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/prompts/extract_edges.py#L271)). A model that does so
  writes two different times for two saves, and the old fact is ended. No tie.
- Both prompts also say: leave both null "if no (explicit or resolvable) time is stated" (lines 173, 249). For such a
  sentence the two rules disagree, so (c) and (d) can be defended as following the prompt. We did not measure how often.
- (b) with our data needs the model to drop the time of day. That is against the present-tense rule. It has two hooks
  in the prompt: "If only a date is mentioned (no time), assume 00:00:00" (a date in the text, not the reference time),
  and every example has a midnight REFERENCE_TIME and answer. That the examples cause it is our guess, untested.
- (b) without any model error: a caller that passes the same `reference_time` for both saves (for example a date
  only). Read from the code; the replay's (b) shows the same branch with equal dates.

## How it could be our mistake

- The model. Qwen3-8B Q4 wrote the midnight; the README warns about small local models. No other model was tried.
- The client. `OpenAIGenericClient` sends a schema in which the date keys are optional, and llama.cpp's grammar lets
  the model skip them: in the smoke test the edge answer had no `valid_at` key, which led to the second call that
  wrote midnight. This is [#1909](https://github.com/getzep/graphiti/issues/1909), open. With OpenAI's strict client
  the path may not occur.
- Intent. With equal or unknown dates the order is unknown, and keeping both can be meant. No documentation we read
  says so; the README says "old facts are invalidated". The silence is what a user cannot see.

## Update, December 27

- Test 10 replayed it with fixed right answers: one shared `reference_time` for both saves leaves both facts current, 3 of 3; with the time of each save, 0 of 3 (`scripted-rows.md`). So (b) from the caller is no longer only read from the code.
- [#2400](https://github.com/getzep/graphiti/issues/2400), filed that day by someone else, reports the missing dates, (c) and (d). Equal dates, (b), are not in it.

## Upstream (searched open and closed issues and pull requests, Dec 25; read only)

No report found of this exact case (named contradiction, equal or null dates, no end date).

| Item | Same cause? |
|---|---|
| [#1841](https://github.com/getzep/graphiti/issues/1841), open: "released" does not end "assigned" | No. A termination fact; the report gives no dates, so its branch is not shown |
| [#2357](https://github.com/getzep/graphiti/issues/2357), open, fix [#2363](https://github.com/getzep/graphiti/pull/2363) | No. A stated date is ignored and the order comes out wrong; also silent |
| [#2083](https://github.com/getzep/graphiti/pull/2083), open PR | Neighbour, same function. By reading its diff: would end the old fact in (c), not in (b) or (d) |
| [#1940](https://github.com/getzep/graphiti/pull/1940), open PR | No. New fact with an end date and no start |
| [#1492](https://github.com/getzep/graphiti/pull/1492), closed, not merged | Reports models writing today's midnight as `valid_at` under this prompt. Its author commented that in their case a date in the input caused it |

## Second lead, the same evening: named as duplicate and as contradicted, the new fact is not stored

Seen first with Qwen3-8B in the trial runs (seeds 1 and 2: 8 of 12 replaced facts), then in the replay with fixed answers, dates one day apart:

| The model names the old fact as | New fact stored | Old fact ended | Repeats |
|---|---|---|---|
| (e) contradicted only, both facts between the same two nodes | yes | yes | 3/3 |
| (f) duplicate and contradicted | no | no | 3/3 |

`add_episode` returns normally in both; in (f) its answer lists the old fact, and nothing is logged about it at WARNING or above. The text of the
second save stays in the episode; the fact is not in the graph.

Code (1.0.1): `_dedupe_extracted_edge` puts the first duplicate in the place of the new edge, so the old fact is then compared with itself, and
`old.valid_at < old.valid_at` is never true. The prompt (`dedupe_edges.resolve_edge`) allows the answer: "A fact from EXISTING FACTS can be both a
duplicate AND contradicted only when the same assertion is restated with an explicit incompatible change."

Checked independently: [graphiti-duplicate-and-contradicted.md](graphiti-duplicate-and-contradicted.md). It holds, only if both facts join the same two
entities; for our sentences the "both" answer itself is mostly a model error by the prompt's rules.
