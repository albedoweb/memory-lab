# Graphiti 1.0.1 dates: independent check (Dec 27, 2026)

Setup: graphiti-core 1.0.1, Neo4j 5.26.35 (own data, 127.0.0.1, heap 512 MB), `OpenAIGenericClient` talking to a
fixed scripted endpoint, hashed bag-of-words embeddings, empty environment. $0, no model. 3 repeats per case, fresh
group each, fresh store per set. Script: `scripts/checks/graphiti_dates_independent.py`; logs:
`records/graphiti-dates-independent/`. Upstream `main` read at `226a2b6`: the date code is the same as 1.0.1 (only
`saga_node_ops.py` and `llm_client/client.py` differ).

## Verdict

| | 1: end before start | 2: same time, contradiction |
|---|---|---|
| Reproduced | 3 of 3 (`add_episode`), 3 of 3 (bulk) | 3 of 3 in each of 4 `add_episode` cases |
| Control | right end: 3 of 3 (future, past, bulk) | +1 s, +1 µs, reversed times: old fact ended, 3 of 3 each |
| Retry / WARNING from graphiti | none | none |
| Already reported | no; named in passing in PR #1957 | no; neighbours only |
| Intended? | **the value being kept is pinned by a test** | the rule "later start ends earlier" is written down; ties are not discussed |

"None" means nothing about the dates. All runs also log a Neo4j notice about properties a new store lacks, and the
first case of a set logs graphiti's own index-creation errors (`EquivalentSchemaRuleAlreadyExists`).

## Observation 1

| Case (`valid_at` 2026-04-01) | stored `invalid_at` | plain `search` | filter `invalid_at IS NULL OR > now` |
|---|---|---|---|
| wrong answer | 2026-03-01 | returned | hidden |
| control, right end in the future | 2027-03-01 | returned | returned |
| control, right end in the past | 2026-10-01 | returned | hidden |
| extra: start 2027-06-01, end 2027-03-01 | 2027-03-01 | returned | **returned** |

- Code: the two strings are parsed separately and never compared (`utils/maintenance/edge_operations.py:300-312`,
  `temporal_edge_utils.py:74` `apply_extracted_timestamps`). The only clean-up is for future-tense wording.
- `expired_at` stayed empty: there was no other fact to compare with (known gap, #1865).
- **Test on `main`**, `tests/utils/maintenance/test_combined_extraction.py`,
  `test_combined_extraction_pairwise_keeps_an_end_before_its_start`: "A pairwise edge keeps the extracted end time
  even when it precedes its start." Added by [#1964](https://github.com/getzep/graphiti/pull/1964) (code from Zep's
  own fork). It covers the combined (bulk default) path, not `add_episode`. The PR text gives no reason.
- PR [#1957](https://github.com/getzep/graphiti/pull/1957) (open, outside author), "Known limits": "An interval with
  `invalid_at < valid_at`, which Graphiti never validates, can be filtered out although it would end the new fact."
- Which filter is "true now": a contributor's answer in [#2012](https://github.com/getzep/graphiti/issues/2012),
  2026-11-19: "`invalid_at IS NULL OR invalid_at > now`. Do not use `expired_at` for this."

**Strongest argument against:** the model was wrong, the library stores what it is told, promises no validation, and a
test says to keep such a value in one path. The fact is not lost: ordinary search still returns it. Any report should
be a request for a check or a warning, and should name the test.

## Observation 2

### A. What the documentation says about `reference_time`

| Source | Text |
|---|---|
| [Adding episodes](https://help.getzep.com/graphiti/core-concepts/adding-episodes) | "The timestamp for when this episode occurred or was created" |
| `graphiti_core/graphiti.py:1422-1423` | "reference_time : datetime — The reference time for the episode." |
| `graphiti.py:1472-1473` | "It's important that each episode is added sequentially and awaited before adding the next one." |
| `mcp_server/src/graphiti_mcp_server.py:411-414` | "ISO-8601 timestamp for when the described events occurred … Defaults to the current time when omitted." |
| [Facts (Zep platform page)](https://help.getzep.com/facts) | "Zep uses the content and `reference_time` of the episode that states a fact to infer its `valid_at` and `invalid_at`. Dates without a time use midnight UTC." |
| `spec/concurrent-group-ingestion.md:83` | "A fact that starts later ends a fact that starts earlier" |

No page or docstring read (README, the Graphiti help pages, `spec/`, MCP README) asks for unique times or says what
happens on a tie. Examples give distinct times: `datetime.now()` per episode (quickstarts, ecommerce), `now + i*10 s`
(`examples/wizard_of_oz/runner.py:83`), offsets from the transcript (podcast). The MCP server and REST server fill a
new "now" per message when the caller gives none, so equal times there come only from the caller.

**Judgement: allowed, not misuse; to be expected with date-only sources or one document split in parts, but not shown
in any example.** Nothing tells a caller to avoid it.

### B. In practice

| Case | Old fact ended? (3 of 3 each) |
|---|---|
| `add_episode`, same time, different targets / same target | no / no |
| the same, saved in the opposite order | no: order of saving does not matter |
| +1 s, +1 µs (and +1 s, same target) | yes |
| older time saved second | yes: the older one is ended, by time, not by order of saving |
| same time, but each text states its own start date | **yes** |
| one stored, the second through `add_episode_bulk`: same time / +1 s | no / yes |
| both in one bulk batch, same target: same time / +1 s | no / yes |
| both in one bulk batch, different targets: same time / +1 s | no / **no** (that is [#2210](https://github.com/getzep/graphiti/issues/2210), not the tie) |

- Code: both comparisons are strict (`edge_operations.py:795` `>` and `:833` `<`). The model's verdict is used only
  if one `valid_at` is earlier than the other.
- So the condition is **equal `valid_at` of the two facts**, not equal `reference_time`. The tie arises from
  `reference_time` when the text has no date.
- Would a right model answer `valid_at` = reference time? For a present-tense fact with no date, yes, the prompt says:
  "If the fact is ongoing (present tense), set `valid_at` to the timestamp of the episode the fact originates from. If
  no per-episode timestamp is available, use REFERENCE_TIME." (`prompts/extract_edges.py`). The batch prompt: "set
  valid_at to its REFERENCE TIME". The scripted model does exactly that; a real model may not (#2400, #2357).

**Strongest argument against:** with equal start times there is no "which is newer". Ending one would be a guess, order
of arrival is not time (bulk, back-filling), and the written rule is "starts later". Keeping both loses nothing, and a
caller who knows the order can give it. What remains: the model said "these cannot both be true", that verdict is
dropped without a trace, and both are returned as current. That is a fair report about a silent tie, not about wrong
invalidation.

## Issues and pull requests

Searched with `gh search issues --include-prs`, 18 wordings, open and closed. No report of either case found.

| Item | What it is, relative to these two |
|---|---|
| [#2210](https://github.com/getzep/graphiti/issues/2210) open; PRs #2211, #2220 closed | bulk batch misses its own contradictions; distinct times |
| [#2400](https://github.com/getzep/graphiti/issues/2400) open | empty `valid_at` disables invalidation; same silent drop, other cause |
| [#2357](https://github.com/getzep/graphiti/issues/2357) open, PR #2363 | `valid_at` takes `reference_time` instead of the stated date |
| [#2388](https://github.com/getzep/graphiti/issues/2388), PR #2390 open | temporary fact ends a permanent one |
| [#2083](https://github.com/getzep/graphiti/pull/2083) open PR | termination facts with an end date, "equal start" included; not a plain replacement |
| [#2012](https://github.com/getzep/graphiti/issues/2012) closed | `expired_at` set at once is intended |
| [#1841](https://github.com/getzep/graphiti/issues/1841) open, PR #1940 | a fact not invalidated; no times given, cause not shown |
| [#1865](https://github.com/getzep/graphiti/issues/1865), PR #1867 open | interval handling; does not add an order check for one edge |

## Where this differs from `graphiti-same-date.md` and `scripted-rows.md` (read after the runs)

- Same results on equal dates and the inverted interval. Not repeated: null dates (#2400), duplicate+contradicted (#2397).
- End before start: `scripted-rows.md` has "nothing found". There is the test on `main` (#1964) and the line in PR #1957.
- "System's code" for one shared time: narrower here. It is equal `valid_at`, and `spec/…:83` speaks of "later" only.

## Limits

One scenario per shape, no real model (how often one errs is unknown). Neo4j only; concurrent ingestion not run.
