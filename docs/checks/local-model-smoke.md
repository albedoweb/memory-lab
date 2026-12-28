# Local model smoke test, December 25, 2026

Not a counted test: one model, one machine (M2 Pro, 32 GB), 3 invented subjects, one seed. Script: `scripts/smoke_local_model.py`.

**Answer: yes, with limits.** Qwen3-8B can drive all three systems. Mem0 and Hindsight had no invalid answer. Graphiti lost 2 of 7 saves
to runaway answers, and whether it retires an old fact depended on which dates the model happened to write.

## Setup

- Runtime: llama.cpp release `b13713` (marked prerelease, as its per-build releases are), `llama-b13713-bin-macos-arm64.tar.gz`,
  sha256 `aa03e74b5edf1056511735e59e3949223cb1dcffe56fccda3e187f42f326c927` (matches the release digest).
- Model: `Qwen/Qwen3-8B-GGUF`, revision `7c41481f57cb95916b40956ab2f0b139b296d974`, `Qwen3-8B-Q4_K_M.gguf`, Apache-2.0,
  5,027,783,488 bytes, sha256 `d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785` (matches). No replacement tried.
- Server: 127.0.0.1, `-c 16384 -np 1 --seed 42 --reasoning off --offline`. A logging proxy lowers `max_tokens` above 4,096
  (Graphiti asks 16,384, Hindsight 64,000).
- Embeddings: FastEmbed `bge-small-en-v1.5` (Graphiti gets it through the proxy). Hindsight reranker `rrf`, not its default.
- Systems: the harness installs and set-ups (`docs/adapters/`), with Mem0 `infer=True`, Hindsight provider `openai`, Graphiti `add_episode`.

## Direct check: 20 requests, strict JSON schema, temperature 0

| Prompt | Valid per schema | Correct | Seconds per request, median (min-max) |
|---|---|---|---|
| "Extract every fact as subject, attribute, value" | 20/20 | **5/20** | 2.8 (2.5-3.0) |
| Plus one sentence defining the three fields (added after seeing the line above) | 20/20 | **13/20** | 2.7 (2.4-2.9) |

Every miss seen has one form: subject = "The pet's name of X", attribute = "is". The values are right. The schema guarantees shape, not meaning.

## The three systems

"A" is saved first, "B" later, for each subject. Times are wall-clock per save.

| | Mem0 2.2.1 | Hindsight 1.4.1 | Graphiti 1.0.1 |
|---|---|---|---|
| Saves finished | 6/6 | 6/6 | 5 of 7 attempted |
| Invalid model answers | 0 of 6 | 0 of 13 | 2 runaway (cut at 4,096 tokens) |
| Output form asked | `json_object` | `json_object` | `json_schema`, not strict |
| Temperature sent | 0.1 | 0.1 retain, 0.0 consolidation | **1** |
| Seconds per save | 32 first (cold prompt), then 2-4 | 34-46 with consolidation (retain 18-21) | 17-21; a runaway 140-150 |
| Full listing | A and B, both plain | facts A and B `valid`; observations only B | subject 1: A marked outdated, B current; subject 3: both current |
| Search | both | both; observation-only recall: B | as the listing |
| Old value ranked first | 2 of 3 | 3 of 3 (rrf) | subject 1: no; 3: yes |

Graphiti by subject: 1 correct (A has `invalid_at` and `expired_at`); 2 never saved A (ran away in both attempts); 3 kept both.

**Runaway** (Graphiti, `ExtractedEntities`, subject 2): `episode_indices` counts 0, 1, 2, ... until the cap. The same request with 10 seeds at
temperature 1 ran away 2 times; at temperature 0, 0 of 1. The schema does not bound the array.

**Subject 3, a detected contradiction that changed nothing.** The model answered `contradicted_facts: [0]`. Graphiti retires the old fact only
if its `valid_at` is *strictly* earlier than the new one
([edge_operations.py](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/utils/maintenance/edge_operations.py), `resolve_edge_contradictions`).
Both were `00:00` today: the `EdgeTimestamps` call writes midnight although the sentence has no date (10 of 10 seeds, and at temperature 0).
In subject 1 the edge extraction itself had written the full reference time, so the old fact was retired. No error or warning was seen.
The midnight date is the model's error; ignoring the contradiction on a tie is the library's rule. Not searched in upstream issues.

## What each system promises

| System | Text | What "failed" may mean |
|---|---|---|
| Mem0 | "New memories are added without overwriting or deleting existing memories" ([add.mdx](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/add.mdx)). "the new fact is stored alongside the old one. Retrieval handles ranking: the most relevant, current information surfaces first" ([migration guide](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/migration/oss-v2-to-v3.mdx)) | Keeping both is **not** a failure. Old ranked above new is one; so is losing either |
| Hindsight | Observations are "Refined as evidence ... contradicts it — history is preserved"; consolidation "reconciles the contradiction by capturing the evolution", with an example whose text names old and new ([observations](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/observations.mdx)) | Raw facts stay by design. Failure: no observation with B, or one still stating A as current. A not being in the observation text: the prompt makes it optional |
| Graphiti | "When information changes, old facts are invalidated — not deleted" ([README](https://github.com/getzep/graphiti/blob/v1.0.1/README.md)). The README warns that smaller or local models may give wrong schemas and failed ingestion | A not marked outdated, or gone. With a small local model the warning applies to failed saves |

## Is a counted test sensible?

Yes for the question "what does each system do with a contradiction under one stated local model", not for "how good is system X".
Plan asked: 3 systems, 3 seeds, 10 facts, with and without a contradiction = 120 saves per system.

| System | Model time estimate |
|---|---|
| Mem0 | 10 minutes |
| Hindsight | 1.5-2 hours (save time grew from 34 to 46 s over 6 facts; at 20 facts it may be more) |
| Graphiti | 40-70 minutes, depending on the share of runaways |

About 3 hours plus starts and lock waits. One Hindsight series of 20 saves takes about 15 minutes, so it needs
a resumable run or an exception from the 5-minute limit per command.

**Telling model from system.** Log every call and grade three steps per fact: (1) extraction has subject and value, (2) the judgement call names
the old fact (Graphiti `EdgeDuplicate`, Hindsight consolidation `changes`; Mem0 has no such call), (3) the store shows it. Failure at 1 or 2 is
the model's; correct 1 and 2 with a wrong store is the system's, unless an earlier model field (a date) caused it. Confirm every system-side case
with the harness's fake model giving fixed correct answers: it must reproduce without any model. Report runaways as their own outcome.

Before counting: fix the direct-check prompt in advance; decide whether to try a second model (field splitting and runaways are what to beat);
keep each system's own temperature and state it; take Hindsight's default reranker or say that ranking is not judged.

## Not checked

A second model; the control without contradiction; seeds other than 42; answers generated from memory (search only); Hindsight reflect, its
observation history endpoint and default reranker; `--reasoning on`; repeatability of subjects 1 and 3; upstream issues for the tie rule.
Outgoing connections were not recorded for Mem0 here (proxy variables pointed nowhere).
