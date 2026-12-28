# Records of the counted runs

One folder per run, exported by `python3.12 -m memlab export` (names of the machine and the person removed). Rules: `docs/RULES.md`.

| Series | Runs | What | Counts |
|---|---|---|---|
| night-1 | 372 | tests 1-4: two Markdown baselines, SQLite, Mem0, MCP memory, basic-memory | yes, except 1a and 1b of MCP memory and basic-memory: our kill came about 20 ms late there. They are kept, and replaced by night-4 |
| night-2 | 62 | tests 1-4: Hindsight | yes |
| night-4 | 60 | tests 1a and 1b again: MCP memory, basic-memory, with the kill fixed | yes |
| night-3 | 62 | tests 1-4: Graphiti with a scripted model | yes |
| night-5 | 126 | tests 5, 5k, 6 (change, change and kill, upgrade): Markdown folder, MCP memory, Mem0, basic-memory, Hindsight, Graphiti | yes |
| size-1 | 30 | test 7 (100, 1,000 and 10,000 facts): the same six systems; alone on the Mac | yes, except Mem0 and Hindsight with 10,000 facts: two mistakes in our test (docs/RULES.md, version 3); replaced by size-2 |
| size-2 | 2 | test 7 with 10,000 facts again: Mem0 and Hindsight, with our two mistakes fixed; alone on the Mac | yes |
| size-3 | 5 | test 7 for Hindsight with its default local reranker; the same facts, alone on the Mac. Show it together with the Hindsight rows of size-1 and size-2 | yes |

## Contradictions (test 8), a separate table

With one local model, Qwen3-8B Q4: a result is a property of the system with this model. Never mixed with the series above. Exported by `scripts/contradictions.py export`.

| Series | Runs | What | Counts |
|---|---|---|---|
| contra-1 | 18 | Mem0, Hindsight, Graphiti; control and fault, seeds 101-103, 6 facts each | yes |

After a new fact replaced an old one, 18 facts per system; a restart changed nothing; in the controls all 54 old facts stayed:

| System, what is read | new only | old marked as ended | both, no mark | old only |
|---|---|---|---|---|
| Mem0, list | 0 | 0 | 18 | 0 |
| Hindsight, raw memories | 0 | 0 | 18 | 0 |
| Hindsight, observations | 18 | 0 | 0 | 0 |
| Graphiti, facts | 0 | 2 | 5 | 11 |

Graphiti's 11: in 9 the model named the old fact as duplicate and as contradicted, in 2 it called the employer (or other second entity) a duplicate of the
subject. Its 5: both facts had the same `valid_at`.

## Details lost while saving (test 9), a separate table, with Qwen3-8B Q4 on write

A result is a property of the system with this model. 30 short messages, each with one detail that changes the action; the stored record is read before any
search. The same 30 messages on 3 seeds: 90 saves per system, not 90 independent cases. Exported by `scripts/details.py export`.

| Series | Runs | What | Counts |
|---|---|---|---|
| details-1 | 21 | Mem0, Hindsight, Graphiti; controls Markdown folder, SQLite, MCP memory, basic-memory; seeds 101-103 | yes |

The three basic-memory runs are repeats: the first three stopped before the records were read (docs/RULES.md, test 9). Counts after reading every record of the
three model systems by hand; the script's own counts differ in two Mem0 messages and one Graphiti message (`readings.json` in the run folders).

| System, what is read | kept | changed | lost, source text still stored | gone |
|---|---|---|---|---|
| Four controls, records (each) | 90 | 0 | 0 | 0 |
| Hindsight, raw memories | 89 | 1 | 0 | 0 |
| Hindsight, observations | 89 | 0 | 1 | 0 |
| Graphiti, facts | 76 | 7 | 7 | 0 |
| Mem0, memories | 79 | 10 | 0 | 1 |

"Changed" is mostly a wrong year: the message says "until 8 January", the record says January 2026, already past on the day of the run. Mem0 9 of 10, Graphiti
6 of 7 (as the end date of the fact), Hindsight 1 of 1. Of Graphiti's 7 lost, 6 were never extracted by the model, 1 lost its condition.
"Kept" means the one marked detail. In 5 of the 6 Mem0 and Hindsight runs one record turned an order to do something into a done action
("Order 35 chairs" became "User ordered 35 chairs"); the number is right, so it counts as kept.

## Scripted answers (test 10), a separate table

No model: a fixed endpoint gives the answers (`scripts/scripted_rows.py`, rules in `docs/RULES.md`, test 10). Never added to the series with a real model.

| Series | What | Verdicts |
|---|---|---|
| scripted-1 | the undecided rows of tests 8 and 9 replayed: Graphiti, Hindsight, Mem0; arms right / recorded / caller, 3 trials, fresh store per trial; plus three observation cases with no verdict (`observe/...`) | `scripted-1/verdict.json`, one entry per replayed message |

## Kind of model in each series (`model_kind`)

| Series | `none` | `scripted` | `real` |
|---|---|---|---|
| night-1, night-2, night-4, size-2, size-3 | all runs | | |
| night-3 | | all runs (Graphiti) | |
| night-5, size-1 | all other systems | Graphiti | |
| contra-1 | | | all runs: Qwen3-8B Q4_K_M |
| details-1 | the four controls | | Mem0, Hindsight, Graphiti: Qwen3-8B Q4_K_M |
| scripted-1 | | all runs | |

## Independent check of two Graphiti date cases

`graphiti-dates-independent/`: logs of `scripts/checks/graphiti_dates_independent.py`, scripted answers, no model. Not counted in any table; result in
`docs/checks/graphiti-dates-independent.md`.

## Records behind two bug reports (December 28, 2026)

A reader could not find some records behind our reports. These are not part of any table above.

| Statement | Records |
|---|---|
| basic-memory #2464: 102 restart trials, 44 notes left without a usable embedding, 18 repaired; `reindex --embeddings` repairs; the trials with the SDK client | `restart-repair-dec28/` |
| graphiti #2397: 755 selected unit tests pass; "I saw this with Qwen3-8B" | `graphiti-2397-units/`, `contra-1/` |
