# Check: is Hindsight's low rank at 1,000 facts caused by our setup? (test 7, 2026-12-25)

**Yes: by our model-free choice of reranker.** With the default local reranker the same facts give top 1 = 100%.
The low order comes from Hindsight's own rank fusion, which our setting `RERANKER_PROVIDER=rrf` leaves as the final order.
Script: `scripts/check_hindsight_ranking.py` (our adapter; same facts and 100 questions as test 7; usage `--help`).
hindsight-api-slim 1.4.1. `engine/...` and `config.py` paths are in its `hindsight_api/` package.

## Numbers (questions out of 100; 1,000 facts unless said; LLM `none`)

| Server / request | seed 101 top1 / 5 / 10 | seed 102 top1 / 5 / 10 |
|---|---|---|
| ours: `rrf`, budget mid | 0 / 7 / 63 | 3 / 16 / 72 |
| **default local reranker** `hindsight-ai/hs-rerank-1` | **100 / 100 / 100** | **100 / 100 / 100** |
| local, budget low; high | 100 / 100 / 100 both | |
| rrf, budget low | 0 / 11 / 67 | 3 / 18 / 77 |
| rrf, budget high | 0 / 7 / 63 | 3 / 16 / 72 |
| rrf, `max_tokens` 32768 (300 results, not ~238) | 0 / 7 / 63 | |
| rrf, question = subject name only | 98 / 98 / 98 | 96 / 96 / 96 |
| rrf, graph arm off (`ENABLE_GRAPH_RETRIEVAL=false`) | 100 / 100 / 100 | 100 / 100 / 100 |
| rrf, keyword arm off | 0 / 0 / 0 | |
| rrf, `TEXT_SEARCH_EXTENSION_NATIVE_MAX_TERM_DOC_FREQ=0.1` | 100 / 100 / 100 | |
| rrf, `RECALL_STRATEGY_BOOSTS=bm25:high` | 0 / 7 / 63 | |

The right fact is in the results for every question in every row. Recorded test 7 runs: top 5 3% and 13%, top 10 65% and
78%; a new build of the same facts gives other counts (above). See the size section for the spread.
Local reranker: model 228 MB + tokenizer 34 MB; 0.44 s per question against 0.03 s with rrf (this Mac, loaded).

## Cause (from `trace: true`, 100 questions per seed)

- Keyword arm (`ts_rank_cd`, OR of the non-stop words): right fact first, 100 of 100. Vector arm: first, 100 of 100.
- Graph arm: right fact **never** in it (0 of 100). It walks stored nearest-neighbour "semantic links" from the top 20
  vector hits (`engine/memories/base.py:1005`) and excludes those seeds (`engine/db/ops_postgresql.py:1167`).
  The best hit is a seed by construction. The links here join facts that differ only in the name and code.
- Fusion is `1/(60+rank)` summed over arms, equal weights (`engine/search/fusion.py:49`). The right fact gets 2/61 = 0.0328.
  A neighbour found by three arms at ranks like 74, 12, 3 gets 0.0372 and passes it. Every fact above the right one is in
  three arms (seed 101: 8.8 above on average, all of them in three arms).
- Passthrough: the fused order is final (`engine/search/reranking.py:258`); recency boosts differ by about 1e-7.
- Not ties, not the token limit, not the budget, not our reading of the order: docs say `results` is "ordered by relevance"
  and by `final` score ([recall.mdx:469, 531](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/recall.mdx#L469)).
  The time arm ran on a few questions of seed 102 only (invented names read as dates).

## Size: not a steady decline

Seed 101, ours (`rrf`); rank of the right fact. "3 arms" = facts found by vector, keyword and graph at once (median).

| Facts | rank 1 / 2 / 3 / 4 / >10 | recorded run | keyword arm holds | 3 arms | facts above the right one |
|---|---|---|---|---|---|
| 100 | 65 / 11 / 1 / 23 / 0 | same counts | 17 (all with that attribute) | 0 | 0.8 |
| 1,000 | top 10 63, >10 37 | >10 35 (seed 102: 22) | 183 (all with that attribute) | 152 | 8.8 |
| 10,000 | 75 / 21 / 3 / 1 / 0; graph off: rank 1 100 | 70 / 21 / 2 / 1 / 6 | 300 of about 1,700 | 24 | 0.3 |

The harm needs rivals that are in all three arms. Facts differ by 6 attributes; rivals are facts with the same attribute.
- 100: the top 20 vector hits (the seeds, out of the graph arm) cover nearly all of them, so few can be in three arms.
- 1,000: vector and keyword arms (300 each, `config.py:2577`) both hold all of them, so every graph neighbour has 3 votes.
- 10,000: each arm holds 300 of about 1,700. The keyword ones are a tie at one score, cut by random row id
  (`engine/sql/postgresql.py:564`), so a graph neighbour is seldom in all three.
The random ids also give each new build other tie orders, a likely source of the spread between runs.
The recorded 6 misses at 10,000 did not appear in our build; an approximate-index miss in the vector arm is a guess, not tested.
Query plans and index use were not inspected.

## The fair sentence

For a public table: "Without any model (`LLM none`, reranker `rrf`), at 1,000 near-identical one-line facts the graph arm
pushes the exact match out of the top 5 for most questions; with Hindsight's default local reranker it is first in 100 of 100 questions."
- A default user's recall uses that reranker. A default user also has a language model that rewrites facts at save time:
  **not tested**, so entities and links would differ.
- With chunk storage, only our reranker choice causes the low rank. `rrf` is still a documented option
  ([retrieval.md:272](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/retrieval.md#L272)) and the maintainers
  suggested it in [#2841](https://github.com/hindsightai/hindsight/issues/2841), so a model-free user does see this.
- Do not put the 3% / 13% beside other systems' numbers as "Hindsight's search". Show the default-reranker row, or both.
- Unclear: behaviour on varied real text; with LLM extraction; other sizes; the local reranker at 100 and 10,000.

## Upstream (GitHub issue and PR search, read only)

No report of this case was found. Near: [#7242](https://github.com/hindsightai/hindsight/issues/7242) (open RFC: agreement
of several arms outranks a fact at the head of one, seen at the pre-rerank cut); [#3956](https://github.com/hindsightai/hindsight/issues/3956)
(graph boost, another mechanism); #2841 (closed; the opposite complaint, the reranker demotes graph hits).
