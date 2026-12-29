# memory-lab

**An agent memory answered "saved". What can still happen to that fact?**

Five open memory systems for AI agents and three simple baselines, one harness, the same faults for all: the program is killed right after it says
"saved", killed while saving, used by two writers at once, restarted, upgraded, filled with 10,000 facts. Every cell has its run records here.

**Result, December 2026: 657 counted runs, and none of the five systems lost a fact it had confirmed.** Two bugs were found in what happens around the fact;
both are reported to the projects.

The tests of the main table use no language model. Invented facts, one Mac, pinned versions.

## Systems

| System | Version | How it ran |
|---|---|---|
| [Basic Memory](https://github.com/basicmachines-co/basic-memory) | 1.1.0 | local, SQLite and local embeddings |
| [MCP memory server](https://github.com/modelcontextprotocol/servers) | 2.2.4 | local, one file |
| [Mem0](https://github.com/mem0ai/mem0) | 2.2.1 | as a library, Qdrant on disk, text saved without a model |
| [Hindsight](https://github.com/hindsightai/hindsight) | 1.4.1 | local, built-in PostgreSQL, text saved without a model |
| [Graphiti](https://github.com/getzep/graphiti) | 1.0.1 | Neo4j 5.26.35 and a scripted stand-in for the model |
| Baseline: folder of Markdown files | Python 3.12 | ours, one file per fact |
| Baseline: SQLite | 3.53.1 | ours |
| Baseline: one shared Markdown file | Python 3.12 | ours, unsafe on purpose: it shows that the test can catch a loss |

## Tests

| Column | What we do | Runs with the fault per system |
|---|---|---|
| Killed after "saved" | the program is killed right after it confirms, then started again | 10 |
| Killed while saving | killed at random moments during saves, ten times in each run | 5 |
| Two writers | two programs save different facts at once | 5 |
| Two writers, same fact | two programs save the same fact at once | 5 |
| Found after saving | search in a loop: does the fact become findable within 60 seconds | 3 |
| Deleted stays deleted | delete, search, restart, search again | 3 |
| Changed | a fact is changed: only the new one may stay | 3 |
| Changed, then killed | the same, with a kill after the last change | 3 |
| Upgrade | save on an older version, open with the current one: Basic Memory 1.0.0, MCP memory server 2.1.1, Mem0 2.1.0, Hindsight 1.3.3, Graphiti 0.32.1 | 3 |
| Many facts | 100, 1,000 and 10,000 facts | 2, 2 and 1 |

Every test but "Many facts" also had control runs without the fault, and no control lost a fact. Mem0 refuses a second program in the controls too.

## Results: runs that held / runs with the fault

| System | Killed after "saved" | Killed while saving | Two writers | Same fact | Found after saving | Deleted | Changed | Changed, killed | Upgrade | 100 / 1,000 / 10,000 facts |
|---|---|---|---|---|---|---|---|---|---|---|
| Basic Memory | 10/10 [a] | 5/5 [a] | 5/5 | 5/5 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 [b] | 2/2, 2/2, not run [c] |
| MCP memory server | 10/10 | 5/5 | 5/5 | 5/5 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/2, 2/2, 1/1 |
| Mem0 | 10/10 | 5/5 | refuses [d] | refuses [d] | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/2, 2/2, 1/1 |
| Hindsight | 10/10 | 5/5 | 5/5 | 5/5 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/2, 2/2, 1/1 [e] |
| Graphiti | 10/10 | 5/5 | 5/5 | 5/5 | 3/3 | 3/3 | no direct way [f] | no direct way [f] | 3/3 | 2/2, 2/2, not run [c] |
| Folder of Markdown files | 10/10 | 5/5 | 5/5 | 5/5 | 3/3 | 3/3 | 3/3 | 3/3 | no versions [g] | 2/2, 2/2, 1/1 |
| SQLite | 10/10 | 5/5 | 5/5 | 5/5 | 3/3 | 3/3 | not tested | not tested | not tested | not tested |
| One shared Markdown file | 10/10 | **0/5** | **2/5** | **3/5** | 3/3 | 3/3 | not tested | not tested | not tested | not tested |

- [a] The text is safe, but in 6 of the 10 and in all 5 runs a saved note was missing from search by meaning after the restart. This is bug 1 below.
- [b] After the upgrade the previous version (1.0.0) can no longer open the store, 3 of 3.
- [c] Would take over our limit of 10 minutes. Not a failure.
- [d] A second program gets an error and nothing is lost, 5 of 5 each. Honest behaviour, not a failure.
- [e] The same with Hindsight's default reranker (5 more runs, `size-3`).
- [f] No documented direct way to change a fact. Not a failure.
- [g] Our own few lines of code have no older version; the same program ran twice, 3 of 3 held.

"Held" means that nothing was seen in this number of runs. It is not a proof that nothing can happen.

## How to read a cell

`10/10` means: ten runs with the fault, each with its own control run without it, and in all ten every confirmed fact was still there, once, and
findable (one exception, note [a]). "Confirmed" means that the system's normal success answer reached the client. The harness then looks in three places: the system's own search, its
own exact listing, and the bytes on disk. The words (`held`, `failed`, `no control`, `one process only`, `no promise` ...) are defined in
[docs/RULES.md](docs/RULES.md), what each system promises, with quotes and lines, in [docs/PROMISES.md](docs/PROMISES.md).

`python3.12 scripts/site_table.py` counts the cells again from `records/`.

## Two bugs

1. **Basic Memory: saved, but not found by meaning.** If the server is killed or gets SIGTERM right after it says "saved", the note can stay without its embedding, also after a restart. The text is safe and is found by its own words, not by other words. One note, 1.1.0: killed 14 of 15, SIGTERM 7 of 15, closed normally 0 of 5. Newest main `c5cfec62` (December 27): 3 of 10, 4 of 10, 0 of 3. The shares depend on timing: do not compare the two versions.
   Status: filed December 27, 2026, [basicmachines-co/basic-memory#2464](https://github.com/basicmachines-co/basic-memory/issues/2464).
2. **Graphiti: a new fact can be dropped in silence.** Only if both facts join the same two things and the model calls the old fact a duplicate as well as contradicted: the old fact then stays current, with no warning. 3 of 3 with that answer; with the right answer the new fact is stored. How often a model answers so was not measured.
   Status: filed December 27, 2026, [getzep/graphiti#2397](https://github.com/getzep/graphiti/issues/2397).

## What a small model changes while saving (test 9)

Only with the local model Qwen3-8B (4-bit). **A result of the system with this model, not of the system.** 30 short messages, 3 repeats, so 90 saves but not 90 independent cases.

| System | Detail kept | Changed | Lost, source text still there | Gone |
|---|---|---|---|---|
| Folder of Markdown files, SQLite, MCP memory server, Basic Memory (each) | 90 | 0 | 0 | 0 |
| Hindsight (raw memories) | 89 | 1 | 0 | 0 |
| Mem0 | 79 | 10 | 0 | 1 |
| Graphiti | 76 | 7 | 7 | 0 |

16 of the 18 changed details are a wrong year in a date.
The contradiction test with the same model (test 8, 18 runs) is in [records/README.md](records/README.md): six facts are too few for a table here.

## Is it the system or the model? (test 10)

Seven wrong records from the two tests with that small model were replayed with fixed, scripted answers: once with right answers, once with the wrong answer
copied from the real run. 144 trials, table and rules in [docs/checks/scripted-rows.md](docs/checks/scripted-rows.md).

- With right answers and ordinary use none of the wrong records appeared, 0 of 66 trials. With the recorded wrong answer each appeared, 66 of 66.
- In three kinds of Graphiti cases the wrong answer contradicts itself in a way a plain comparison would find (an end date before the start date, one fact named both duplicate and
  contradicted, two ends of a fact merged into one), and the fact is stored or dropped without a warning.
  For the end date this is not clearly a bug: a test in Graphiti's own code keeps such a value on purpose in its bulk path, and nothing promises a check.

Limits of this test: the wrong answers come from one small model, Qwen3-8B in 4 bits, and how often a stronger model gives them was not measured. "Right" is our
reading of each system's prompt. The exact wording of the verdicts was written after single trial runs had been seen. "Needs the wrong answer" does not say
that a system is good. 

One case does not need a wrong answer: if two contradicting facts in Graphiti start at exactly the same time, both stay current, though the model named the contradiction; one
microsecond apart, the older one is ended. This can happen when the caller gives two saves one time, for example only a date. We do not call it a bug: with equal times nothing says
which fact is newer. What a user should know is that the contradiction is dropped without a word. An independent check of both date cases:
[docs/checks/graphiti-dates-independent.md](docs/checks/graphiti-dates-independent.md).

## Limits

- One Mac, one version of each system, small numbers of repeats.
- A killed program, not a power cut. No full disk, no network faults.
- In the main table no real model takes part. Mem0 and Hindsight store the text as it is; Graphiti gets scripted answers. A usual installation has a model.
- Search quality and speed were not compared. Times in the records are of one machine under changing load.
- `commit` in the run records names a commit of the private working repository. The code here is its last state; changes of the rules are listed in
  [CORRECTIONS.md](CORRECTIONS.md).

## Repeat one cell

macOS, Python 3.12, no packages. The harness starts a run only with 20% free memory, load under 10 and 85 GB of free disk; the last limit was for our own long
series, one run needs far less.

```
# run it from the top folder, exactly like this
export MEMLAB_MIN_DISK_GB=10
python3.12 -m unittest                                               # about 2 minutes; toy systems, each broken in one way
```

A baseline that loses facts, two writers on one Markdown file. It is a race: we saw a loss in 3 of 5 runs, and one run alone may hold.
Each run with the fault needs its control with the same seed first; without it the verdict is `no control`.

```
for seed in 101 102 103 104 105; do
  python3.12 -m memlab run --system md-file --test 2a --control --seed $seed --facts 20
  python3.12 -m memlab run --system md-file --test 2a --seed $seed --facts 20
done
```

A real system, killed right after "saved" (needs Node.js and npm):

```
npm install --prefix lab/systems/mcp-memory @modelcontextprotocol/server-memory@2.2.4
python3.12 -m memlab run --system mcp-memory --test 1a --control --seed 101 --facts 20
python3.12 -m memlab run --system mcp-memory --test 1a --seed 101 --facts 20
python3.12 -m memlab table
```

Each run writes its folder to `lab/runs/`. The set-up of the other systems is in [docs/adapters/](docs/adapters/). A whole series:
`MEMLAB_RUN_LOCK=$PWD/one_run.py python3.12 -m memlab series --plan docs/plan.json --systems mcp-memory --name mine`.
Every tested process gets its own home folder inside the run folder, no real key, telemetry off, and proxy settings that point nowhere.

## What is where

| Folder | What |
|---|---|
| `memlab/`, `tests/` | harness, adapters, self-tests |
| `docs/` | rules, specification, promises, set-up of each system |
| [docs/BACKUP-GUIDE.md](docs/BACKUP-GUIDE.md) | how to copy and restore a memory safely, one page; the tests behind it: [docs/BACKUP.md](docs/BACKUP.md) |
| `docs/checks/` | independent checks of the findings and of our own set-up |
| `docs/reports/` | both bug reports with scripts and logs |
| `records/` | every run, also the replaced ones ([records/README.md](records/README.md)) |
| `scripts/` | the tests with a model, the checks, the table |

Related: [fault-lab](https://github.com/albedoweb/fault-lab), the same question for multi-agent coding frameworks.

MIT licence. Corrections are welcome as issues.
