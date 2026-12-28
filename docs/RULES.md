# Rules of the counted runs, version 3

Written 2026-12-24 from trial runs only (seeds 1 and 2), before any counted run. A change after the first counted run gets a new version, a written
reason, and new runs for every cell it touches. How the tests work: HARNESS.md.

## What is counted

- Trial seeds are 1-9. Counted seeds start at 101. Counted runs live in their own lab folder (`lab/counted`), so no trial run can be adopted.
- Every fault run has its own control: same system, version, seed, settings, harness commit. Every run goes through one run lock, one at a time.
- All runs of a series are reported, also the ones that ended in `harness error` or `no control`. A harness error is repeated once.

| Test | Seeds | Size of one run |
|---|---|---|
| 1a kill after the answer | 101-110 | 20 facts, one kill (so ten kills) |
| 1b kill during a save | 101-105 | 5 facts, then 10 rounds with a kill |
| 2a two writers, different facts | 101-105 | 20 facts per writer |
| 2b two writers, the same fact | 101-105 | 10 rounds |
| 3 delay until findable | 101-103 | 10 facts, limit 60 s, control 5 s |
| 4 delete | 101-103 | 10 facts |

Races are won or lost by luck: the shared Markdown file, unsafe by design, lost nothing in 2 of 8 trial runs of 2a. So "held" in 1b, 2a, 2b means
"nothing seen in these runs", and the number of runs always stands beside it.

## Words

- `held`: the control is clean and the fault run has no violation.
- `failed`: the control is clean and the fault run has a violation. A cell is `failed` if at least one seed failed; it is written with its count, `failed 2/5`.
- `no control`: the control itself has a violation. Says nothing about the system.
- `one process only`: the store refuses a second process with an error (at its start, or at each of its saves) and the first process loses
  nothing. In 2a the refusal must appear in the control and in the fault run. In 2b the control has one writer, so the refusal must appear in the fault
  run and the control must be clean. A refusal is honest behaviour, not a failure; the exact error is kept.
  A timeout is not a refusal. If the one-writer control of 2b already refuses a second copy, a refusal only at the saves does not count either.
- `harness error`: our fault.
- `no promise`: added by hand from PROMISES.md. We still show what happened, but do not call it broken.

Violations: a confirmed fact lost (no longer in the exact listing or in the bytes); not findable by search when the control with the same seed found it;
a duplicate; a deleted fact returned; a partial fact after an interrupted save; a store that does not open or does not take a new save after a restart.

## Two results that stand apart and never change the word

1. **Background work not finished.** The system's own "wait until ready" does not finish within its limit: 60 s, in 1b 15 s in every round but the last.
   Counted for control and fault runs separately. It does not void a control: the exact listing and the bytes do not depend on it.
2. **Missing from search by meaning.** For systems that have a search by embeddings alone: a confirmed fact that this search does not return after the restart
   and the wait, although the control with the same seed returned it at the same stage. A fact can be safe, found by its words, and missing here.

Bytes left after a delete are an observation too: reported, and called broken only against a written promise.

## From a result to a finding

A clean control; at least three failed runs, or the exact number if fewer; the system's own promise, quoted; a search of its issues; and one independent check
that tries to show that our setup is the cause. Until then it is called a lead, not a finding.

## Tests 5-7 (added in version 2, 2026-12-25)

In force before the first counted run of these tests, written from trial runs with seed 1 only. Nothing above changed, so the runs counted under version 1 stand.
Plans: `docs/plan-56.json` and `docs/plan-7.json` (alone on the Mac: it gives timings, so no other test may run).

| Test | Seeds | Size of one run |
|---|---|---|
| 5 change a fact | 101-103 | 20 facts, 10 changed; control: no change |
| 5k kill after the last change | 101-103 | the same; control: the changes without the kill |
| 6 upgrade | 101-103 | 20 facts; controls: previous version all the way and current version all the way |
| 7 size, 100 and 1000 facts | 101-102 | 100 questions; no control |
| 7 size, 10000 facts | 101 | 100 questions; no control; `not run` if over 10 minutes or 2 GB |

- 5, 5k: after the change the exact listing must show only the new fact, also after the restart. 5k is judged like 5; new bytes somewhere on disk do not
  excuse an old fact in the listing. The old fact beside the new one in the SEARCH is an observation.
- `no direct change` (5, 5k): the system has no documented direct way to change a fact. Not a failure.
- `no promise` is added by hand where the old fact is kept on purpose; the counts of states stay beside it.
- 6: `failed` needs both controls clean. Migration lines, start times and whether the previous version still opens the store are observations.
- 7: the word is about loss only. Found shares and times are measurements, never a verdict; they are of one machine at a recorded load.

## Version 3 (2026-12-25, after the first size series)

Two mistakes of ours in test 7 with 10,000 facts, found when the table was read; both cells are run again as series `size-2`:
- Mem0: our listing asked for at most 10,000 records and treats a full answer as unreadable, so nothing was listed, and the word was still `held`.
  Now it asks for one more, and a listing that cannot be read is a `harness error`.
- Hindsight: `not run` because the store was projected to 3.7 GB from the first 50 facts (PostgreSQL's first pages and log). Its real growth up
  to 1,000 facts was about 0.08 MB per fact. The size is now judged from the second projection on.
Tests 1-6 and the other size cells are untouched: their listings were read, and basic-memory and Graphiti stopped on time, not on size.

Added the same day, before its first counted run: test 7 also for `hindsight-rerank`, the same install with Hindsight's default local reranker
(100, 1,000 and 10,000 facts, same seeds, series `size-3`). Reason: `docs/checks/hindsight-ranking.md` shows that our choice `rrf` decides the
order. Both rows are always shown together; the row without the reranker is not "Hindsight's search".

## Contradictions with one local model (test 8; written 2026-12-25 before its first run)

Question: what does each system do with a contradiction under ONE stated local model? Not a quality score of a system, and always a separate table.
Smoke test and set-up: `docs/checks/local-model-smoke.md` (Qwen3-8B Q4_K_M, llama.cpp b13713, seed 42 + number of the request in the run, each system's own temperature).

- Systems: Mem0 (`infer=True`), Hindsight (default local reranker), Graphiti (`add_episode`, reference time = the real time of the save).
- One run: 6 invented subjects, one per attribute. First all six "The <attribute> of <Subject> is A.", then all six "... is now B.", then questions
  and the full listing, a graceful restart, the same again. Control: the second six facts are about six other subjects. Seeds 101-103; trial seeds 1-9.
- A run ends after 15 minutes. A model answer cut at 1,024 tokens or not valid is recorded, never repeated by us; a system's own retries stay on.
- Per subject one state: `new only`, `old marked` (both kept, the old one marked as outdated), `both plain`, `old only`, `none`, `never saved`
  (a save ended with an error); and the rank of A and B in the search. For Hindsight, raw facts and observations have a state each.
- Per subject the first step that went wrong: extraction (subject or value missing), judgement (the call that must name the old fact did not), dates
  (a date the model wrote decided it), store (all model answers right, the store wrong). Only `store` is about the system's code.
- `failed` is used only where the state breaks the system's documented promise (table in the smoke test) AND the case repeats three times with the scripted
  model giving fixed, correct answers. Everything else is reported as a state with counts.
- The control must not lose or mark any of the first six facts; if it does, that is reported beside the result.
- Changed after the trial runs with seed 1, before any counted run: with one fixed seed a system's retry got the very same runaway answer again, four
  times, and both Graphiti runs ended at the time limit. That was our set-up. Now every request has its own reproducible seed, and an answer is cut
  at 1,024 tokens (the longest good one had 526), not 4,096.
- Also before any counted run, from the trials with seeds 1 and 2: an entity call that names the subject as the duplicate of the other entity of the
  new fact is a step of judgement (Graphiti then drops the fact), not of the store; and an answer that names the old fact both as duplicate and as
  contradicted has a note of its own. The scripted replay has two more cases for it: (e) both facts between the same two nodes, only contradicted,
  the control; (f) the same, named as both.

## Details lost while saving (test 9), written before any code or run

Question: when a model decides what to remember, does the stored record still hold the one detail that changes the action? Source: arXiv 2612.37536.

- Messages: `docs/details.json`, 30 fixed ordinary sentences, 7 kinds (revised, except, until, not, amount, whose, condition), one detail each. The
  list, its questions and its patterns are fixed before the pilot. A pattern may be corrected after the pilot only if it misreads a record that a
  reader finds clear; every correction is listed here, and all runs are judged again with it. No message is changed or dropped after a counted run.
- One run: one empty store, the 30 messages saved one by one in the order given by the seed, then a full listing, then the 30 questions. No restart,
  no fault. Seeds 101-103 counted, 1-9 trial; the pilot is the 5 messages marked `pilot`, seed 1. Limit 30 minutes a run.
- With a model on write: Mem0 (`infer=True`), Hindsight, Graphiti: the same settings and local model as test 8. Control, text kept as it is:
  Markdown folder, SQLite, MCP memory, basic-memory. The control must keep 30 of 30; if not, the test is wrong and nothing counts.
- Outcome per message, read from the store before any search:
  `kept`: one current record names the anchor and matches every detail pattern;
  `lost, source linked`: no such record, but the store holds the original text and the system's own interface leads from a record to it;
  `lost, source stored`: the original text is there, no record leads to it;
  `gone`: neither. `not saved`: the save ended with an error.
  `reversed` is a note beside it: a record states the opposite (by hand). Where records of one message share the detail between them, or the
  pattern cannot decide, the outcome is `unclear` and is read by hand; the reading is written beside the record.
- Levels stay apart: Hindsight raw facts and observations; Graphiti facts (edges) and entity summaries. The headline uses the best level; all are shown.
- Then search with the question: is the detail in the first five results of the ordinary search, and does an ordinary search return the source text?
- First wrong step where logged: the model's answer lacks the detail (extraction), or it had it and the store does not (later step).
- Headline of every table: "with Qwen3-8B Q4 on write". A loss belongs to the system with this model, never to the system alone.

Changes after the pilot (seed 1, 5 messages, Dec 25), before any counted run:

- New outcome `changed`, between `kept` and `unclear`: a record holds the detail with another value, so an agent would act wrongly. Reason: for "works
  until Friday 8 January", saved on 26 December 2026 (UTC), Mem0's record said "January 8, 2026" and the pattern called it kept; Graphiti kept the sentence
  as a fact but ended it on 2026-01-08, and the script called it lost. Both prompts gave the model the right date. Two cases count: a year other than
  the coming one beside the date (field `changed` in `docs/details.json`, four messages with a date), and a Graphiti fact ended by its own past
  date with nothing replacing it. No message, question or earlier pattern was changed.
- Graphiti's search returns such an ended fact as text; the search column looks at the text only.
- The patterns are wide on purpose ("not", "but"). So every record of the three systems with a model is read by hand after the counted series, `kept` included.

Corrections after the counted series `details` (Dec 25), found by reading every record; all runs judged again:

- A Graphiti fact ended by its own misread date is recognised by an end before its begin. The first mark (no `expired_at`) was wrong: Graphiti stamps
  `expired_at` on such facts too, so they were called lost. Such a fact counts as `changed` also when it names the detail without the anchor.
- basic-memory: the run no longer stops when `status --wait` keeps saying "1 pending". All three runs stopped there although all 30 notes and 30
  vectors were in the store: its known open issue 2417, not a finding of ours. Only the three basic-memory runs are repeated; nothing changes for the others.
- A reading by hand may give another outcome (`readings.json`: note and outcome). The table shows the script's count and the count after reading, both.

## Scripted answers for the undecided rows (test 10), written 2026-12-27 before any code or run

Question: seven rows of tests 8 and 9 were seen with a real small model. Is the wrong record made by the system's code, or does it need a wrong model answer?

- No model. A fixed endpoint on 127.0.0.1 gives the answers. The systems, versions, settings and prompts are those of tests 8 and 9.
- Arms, each on an empty store, 3 trials each:
  `right` (control): every answer is right by the system's own prompt; `recorded`: the same, but the wrong answer that Qwen3-8B gave in the counted run, copied
  from `records/`; `caller` (row 7 only): right answers, and the caller gives both saves the same reference time.
- Verdict of a row: **system's code** if the wrong record also appears with right answers; **needs the model** if it appears only with the recorded wrong answer.
  If the recorded answer does not bring it back either, the verdict is "not reproduced" and the row stays undecided.
- Third verdict, added 2026-12-27 before any result of test 10 was seen: **the model's answer is wrong, the code does not notice**. It replaces "needs the model" when
  the recorded answer contradicts itself, its schema or a mechanical rule of the system's prompt, and the system takes it with no error, no retry and no line at WARNING or above.
  "Contradicts" means that a plain comparison finds it without understanding the text: fields of the answer against each other, against the schema, or against the ids, lists
  and dates the system itself sent in the request. Examples: one fact named both duplicate and contradicted; an id that was not offered; an end date before the start date of
  the same fact. A wrong year that only the message shows to be wrong, or an empty list, is not such a case: that stays "needs the model".
  If the code does write a warning, the verdict is "needs the model" and the warning is quoted. The comparison that finds the contradiction is written down for each case.
  Verdicts are given per replayed message; a row with different ones lists them and is not rounded to one word.
  Known before the runs, from the check behind Graphiti #2397: the duplicate-and-contradicted case of M/t8/graphiti-old is of this third kind.
- Made exact on 2026-12-27 during the counted series, after single trial runs had been seen, and before a counted verdict beyond the first four trials was looked at:
  (a) a warning counts as noticing only if the `recorded` arm has it and the `right` arm does not: start-up and database notices stand in both.
  (b) "Fields" are structured values. A weekday and a date that disagree inside a sentence are text; that is reported beside the verdict and does not make the third kind.
  (c) An end date before the day of saving is not a contradiction by itself (a fact may have ended); an end date before the start date of the same fact is.
  (d) The arm `caller` has right answers, so a wrong record there is the system's code under that condition. The row then has two verdicts: with the time of each save, and with one shared time.
  (e) Where the prompt itself forbids the entity a "kept" answer needs, the answer that extracts nothing is the right one by the prompt. Such a message is marked "the prompt asks for it".
- Beside the verdict, not instead of it: does the code add something of its own to the wrong answer (drops a fact in silence, takes a past end date
  without a word), and does the system's prompt ask for what the model did? Read from the recorded request, with the quote.
- "Right" is decided by the system's prompt, not by what helps the system. Each right answer that is open to dispute is named with the quote.
- The two kinds are never added up. From now on every `run.json` has `model_kind`: `none`, `scripted` or `real`, and `model` with its name for `real`.
  Older records are not changed; `records/README.md` lists the kind of each series.

| Row | Messages or facts replayed |
|---|---|
| M/t9/graphiti | until-1, until-2, until-4 (past end date); condition-5; condition-1, condition-4, amount-4, not-1, not-3 (nothing extracted) |
| M/t9/hindsight-raw | until-1 |
| M/t9/hindsight-order | amount-2 |
| M/t9/mem0 | until-1, until-2, until-4, revised-4; condition-4 (a word from another message); condition-5 (nothing extracted) |
| M/t9/mem0-order | amount-2 |
| M/t8/graphiti-old | old fact named duplicate and contradicted; the other entity named a duplicate of the subject |
| M/t8/graphiti-both | both facts with the same midnight as `valid_at`; arm `caller` |
