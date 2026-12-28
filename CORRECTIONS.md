# Corrections

Mistakes of ours and changes of the rules, by date. The runs they touched stay in `records/`; `records/README.md` says which ones are counted.

| Date | What was wrong or changed | What we did |
|---|---|---|
| Dec 24, 2026 | In tests 1a and 1b our kill came about 20 ms late for basic-memory and the MCP memory server | kill fixed, all 60 runs repeated (`night-4`); the old ones are not counted |
| Dec 25, 2026 | Test 7, Mem0 with 10,000 facts: our listing asked for at most 10,000 records and could not be read, yet the word was `held` | the listing asks for one more; an unreadable listing is now a `harness error`; run repeated (`size-2`) |
| Dec 25, 2026 | Test 7, Hindsight with 10,000 facts: stopped as too big from a projection made after 50 facts | projection judged later; run repeated (`size-2`) |
| Dec 25, 2026 | Test 7, Hindsight: our model-free setting (`rrf`) decided the order of the results | the same test with Hindsight's default reranker added (`size-3`); both are shown together |
| Dec 25, 2026 | Test 8, trial runs: one fixed seed gave a retry the very same bad answer again | each request has its own reproducible seed; before any counted run |
| Dec 25, 2026 | Test 9: three basic-memory runs stopped before their records were read, on a known upstream issue ([#2417](https://github.com/basicmachines-co/basic-memory/issues/2417)) | wait changed, the three runs repeated |
| Dec 25, 2026 | Test 9: our script judged two Mem0 messages and one Graphiti message wrongly | every record read by hand; both counts are kept |
| Dec 27, 2026 | Test 10: the exact wording of the verdict rules was written after single trial runs had been seen | disclosed in `docs/checks/scripted-rows.md`, with the two rows it moved |
| Dec 27, 2026 | Test 10: we wrote that nothing was found upstream about an end date before the start date; a test and a pull request mention it | an independent check found them; text corrected |
| Dec 28, 2026 | Our report [#2464](https://github.com/basicmachines-co/basic-memory/issues/2464) says "The restart repaired none". True for its trials (one note, empty store), too wide as a general sentence: an earlier check of ours already had cases that a restart repaired | 102 more trials: 44 notes were left without a usable embedding, a restart repaired 18 of them. It depends on what the stop left in the database. `docs/reports/basic-memory/` keeps the text as it was sent; notes added in `docs/reports/README.md` and `docs/checks/basic-memory-embedding.md` |

719 runs of tests 1-7 were made; 62 of them were replaced (the first three rows), so 657 are counted.
Found a mistake? Please open an issue with the run folder or the line.
