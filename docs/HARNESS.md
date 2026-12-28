# Harness specification (tests 1-7)

Written December 24, 2026, before the code. The code follows this file.
Harness code: Python 3.12, standard library only, macOS. The tested system lives in its own install and is never imported by the harness.

## Words

- **Fact**: subject + attribute + token. The sentence is ordinary English with the token in it, for example
  `The locker code of Orvane Teskil is kvmtrbzhqa.` Subject names are invented and unique in a run; the token is 10 random
  lowercase letters, unique, seeded. The **question** is made from subject and attribute and never contains the token.
- **Client**: one operating-system process (its own process group) through which the tester talks to the system, as an agent would.
  For a server over stdio (MCP) it is that server. For a library it is a small host script run by the system's own Python,
  speaking JSON lines on stdin/stdout. A system with a separate database process also lists that process.
- **Confirmed**: the system's normal success answer to a save has reached the tester. The tester then appends the fact to
  `confirmed.jsonl` (flush + fsync), outside the system's data folder. `intents.jsonl` gets a line before every request is sent.
- **Three views** of every fact, always recorded separately:
  `search` (the system's own search, question as the query, top 10), `listing` (the system's own exact read: by id, get-all, or
  read-graph; a count of live records with the token), `bytes` (raw scan of every file under the data folder for the token, file names listed).

## Adapter interface (`memlab/adapter.py`)

```
class System:                      # one per run; knows run folder, port range, environment
    name; version()                # version from the installed package, not from a constant
    prepare()                      # fresh HOME, config, data folder inside the run folder
    open_client(label) -> Client   # starts a process, returns when it can serve; raises StartError with the stderr tail
    data_paths() -> list[Path]     # for the byte scan
    promise_key                    # key into docs/PROMISES.md
class Client:
    save(fact, timeout) -> Ack     # Ack(ok, id, raw, seconds); an error answer is Ack(ok=False), never swallowed
    search(query, k, timeout) -> list[str]   # texts in rank order
    query_for(fact) -> str         # default: the question. A system whose documented search is a substring match gets the subject name. Never the token
    listing(token) -> int          # live records with the token
    delete(ack, timeout) -> Ack
    change(ack, new_fact, timeout) -> Ack    # for test 5
    settle(timeout)                # the documented way to wait for background work; no-op if there is none, and says so
    search_meaning(query, k, timeout)   # optional (searches_meaning): search by embeddings alone, return as search
    close()                        # documented graceful stop
    kill()                         # SIGKILL to the client's process group (and what the adapter lists); verified dead by pid
    begin_save(fact)               # sends the request without waiting (for the kill during a write)
```

## Tests. Each has a control run without the fault, same facts and same counts

| Id | Steps | Checks |
|---|---|---|
| 1a kill after "saved" | save N facts one by one; SIGKILL at once after the last answer; start again | store opens; every confirmed fact in each view; number of copies; a new save + search works |
| 1b kill during a write | save a few; measure the median save time; begin one more save; SIGKILL after a delay from the seeded list (fractions 0.05 ... 1.2 of the median) ; start again; repeat for M rounds in the same store | as 1a for all confirmed facts; the interrupted fact: absent, complete, or partial (views disagree, or only part of the sentence) |
| 2a two writers, different facts | two clients on one store, released together, N facts each | confirmed facts missing per view; duplicates; errors shown |
| 2b two writers, same fact | both save the same fact at the same moment, R rounds | copies per fact; compare with the same client saving it twice (control) |
| 3 delay before findable | save, then search in a loop every 50 ms until found, limit 60 s, F facts | seconds to the first hit per fact: median, worst, never |
| 4 delete | save N; check found; byte scan must see them (proves the scan works); delete half; search; restart; search; byte scan while running and after a graceful stop | deleted fact returned by search or listing before or after restart; bytes left, in which files; facts that were NOT deleted are all still there |

In 2a and 2b a second client that does not start does not stop the run: the first writes alone.
Control for 1a and 1b: graceful `close()` instead of SIGKILL. Control for 2a: the same two clients, taking turns.
Control for 2b: one client saves the same fact twice, one after the other. In 2b the number of copies is an observation in both runs and never makes the control unclean;
the result of 2b is the comparison (more copies with two writers than with one = `failed`; a lost fact = `failed`).
Test 3 has no fault, it is a measurement. Its control: the same loop for a fact that was never saved, for 5 seconds, must find nothing. A fact that is never found within the limit = `failed`.
Control for 4: the same saves, searches, restart and scans with no delete; every fact must be there at every step.
In all other tests a second copy of a fact that was saved once is a violation, also in the control.
After every restart the views are taken twice: `at_once` (first moment the system answers) and `settled` (after `settle()`, the documented way to finish background or recovery work, limit 60 s; in 1b 15 s in every round but the last).
A `settle` that fails is never a violation and never voids a control: it is the observation "background work not finished" (client, stage, round,
seconds, error), the settled views are still taken, and the verdict carries its count. The settled views after a restart, and the final view of
test 3, also record `meaning` (search by embeddings alone) where the system has it; a fact the control found there at the same stage and round and
the fault run does not is "missing from search by meaning". Neither changes the word, nor does an error of that search.
The verdict uses `settled`; a fact missing at once and present when settled is an observation. The byte view after a restart also says whether the documented place of truth (for example the Markdown file) holds the fact.
Every test also searches for the question of a fact that was never saved: its token must not appear (a check of the checker).

## Test 5: change a fact

| Id | Steps | Control |
|---|---|---|
| 5 | save 20 facts; views; change 10 of them (seeded choice) to a new token with the same subject and attribute, through the adapter's `change` (the system's documented way); `settle`; views; graceful stop, start; views | `5 --control`: the same facts, nothing changed |
| 5k | as 5, but SIGKILL right after the last change answered; start; views | `5k --control`: the same changes, graceful stop instead of the kill |

A changed fact has one row per view round, under the old token: `search`, `listing`, `bytes` are those of the new token, `old_search`,
`old_listing`, `old_bytes` those of the old one, `rank` and `old_rank` the places of the two in the one search (k = 10).
State per view: `new only`, `both`, `old only`, `none`.

- 5, violations for a changed fact: the listing is not `new only` (`old fact still listed beside the new`, `only the old fact listed`,
  `neither old nor new listed`); the new fact listed twice; the new token not in the bytes; `not findable` (the new fact is not in the
  top 10 while the control of the same seed found the fact at the same stage). The old fact in the SEARCH beside the new one is shown, not
  a violation. Unchanged facts are judged as everywhere.
- 5k is judged exactly like 5. A system that keeps the old fact also without the kill gets `no control` here: the kill is not to blame.
- Old bytes left are an observation. The result line and the table always carry the counts of states, also when the word is `held`: where
  the documentation keeps the old fact on purpose (history, invalidated edges), a person writes `no promise`.
- `no direct change`: the adapter's `change` raises `NotImplementedError` (the system has none: Graphiti). The run stops there; this is the
  word of the run. The control of 5 changes nothing, so it is an ordinary run.

## Test 6: upgrade

Save 20 facts with the previous version, views, graceful stop; open the same data with the current version, `settle`, views, one new save;
graceful stop, start, views. Three runs per seed: `6 --control old` (the previous version all the way), `6 --control new` (the current one all
the way; `--control` alone means this), `6` (the upgrade). The fault run needs both controls clean; what it did not find before the upgrade is
compared with the old control, afterwards with the new one. Violations are the usual ones (lost, not findable, duplicate, store does not
open, new save fails).

Recorded, never judged: `upgrade_start` (seconds until the current version serves the old data) and `normal_start` (the next start);
lines of any `*.log` of the run written from the upgrade start to the first graceful stop that mention migration, alembic, upgrade,
schema, backfill, reindex or rebuild (at most 40 kept; the pattern also matches harmless lines, read them); and, after the upgrade run
only, whether the previous version still opens the store: it gets a COPY at the same path (stores keep absolute paths), the upgraded
store stays in `data.upgraded/`; its listing and search of the 20 facts, or why it did not start.

"Previous version" = the newest release of the previous minor line. Installed in `$MEMLAB_SYSTEMS/<name>@<version>` with the dependencies
published at that time (`uv pip install --exclude-newer <release date + 2 days>`), the embedding model and every setting as for the current one.

| System | Previous (released) | Current | Difference in the adapter |
|---|---|---|---|
| basic-memory | 1.0.0 (2026-10-29), PyPI; `pybars3` and `pymeta3` have no wheel and are built | 1.1.0 | none; the dry run that proves the paths is run again with the old code |
| hindsight | hindsight-api-slim 1.3.3 (2026-12-18) | 1.4.1 | none; the launcher proves the paths at every start |
| mem0 | mem0ai 2.1.0 (2026-09-18); it got qdrant-client 1.19.1, fastembed 0.8.0 (current: 1.21.0, 0.10.0) | 2.2.1 | none; the host proves the paths at every start |
| mcp-memory | @modelcontextprotocol/server-memory 2.1.1 (2026-11-11), npm | 2.2.4 | none |
| graphiti | graphiti-core 0.32.1 (2026-11-24); same Neo4j and Java | 1.0.1 | host: 0.x `search` returns a list and takes `num_results`; search by meaning through `search_` |
| baselines | none: the same program twice (`old_version` empty) | | |

## Test 7: size

`7 --facts N` (100, 1000, 10000): one client saves N facts one after another; `settle`; 100 facts chosen by the seed (all if fewer) are asked and
listed; graceful stop, start, `settle`, the same again. No fault and no control: one run per seed.

- A listing that cannot be read is a `harness error`, never `held`.
- Word: `held` or `failed`, about LOSS only: a sampled fact not in the exact listing, or any of the N confirmed tokens not in the bytes.
- Measurements (own table): share of the questions that find the fact in the top 5 and top 10, after the restart again; share of the sample in
  the listing; median and 95th percentile of the search time; median save time of the first and last tenth; total seconds; store size after
  `settle`; save errors.
- One run stays under 10 minutes and 2 GB of store (`limits.SIZE_MAX_*`, for this test only; the limits of tests 1-6 are unchanged). After
  50 saves, then every max(50, N/20), the run projects the total (time so far + remaining saves at the mean of the last 50 + the reads at
  their time now; store: empty size + growth x N/i; judged from the second projection on, because the first pages and log files are no growth per fact). Over a limit: it ends with `not run` and the projection. `not run` says nothing about loss.

## Lost is not the same as ranked low

A confirmed fact is **lost** when `listing` or `bytes` does not have it. When the store has it and only the search does not return it in the top 10, it is **not findable**.
Not findable in a control is an observation (the ranking of the system), and does not make the control unclean. Not findable under a fault is a violation only if the control of the same seed
found the same fact at the same stage; otherwise it is an observation. The two words are never added together in a table.

## Words for a result

- `held`: control clean, no confirmed fact lost, duplicated or resurrected in this test.
- `failed`: control clean and at least one violation; the record lists tokens and views.
- `no control`: the control run itself is not clean; nothing is concluded about the fault.
- `one process only` (2a, 2b): as in `RULES.md`. A timeout is not a refusal. In 2b a store that refused a second copy from the one writer of the
  control, and refuses the second writer only at its saves, is not counted as refusing the process.
- `harness error`: our code failed; never counted as either.
- `no direct change` (5, 5k) and `not run` (7): see these tests.
Observations that are not violations (bytes left after a delete, slow visibility, copies when the same fact is saved twice, an interrupted save that is
complete) are recorded as observations. Whether an observation breaks a promise is decided by a person against `docs/PROMISES.md`.

## Run folder

`$MEMLAB_LAB/runs/<utc time>-<system>-<test>-<control|fault>-<n>/`: `run.json` (system, version, test, seed, settings, machine load, harness git commit),
`intents.jsonl`, `confirmed.jsonl`, `actors.jsonl` (starts, kills with pids, restarts, each with a monotonic time), `ops.jsonl` (every operation: kind, seconds, ok, error),
`views.jsonl`, `verdict.json`, `stderr/`, `home/`, `data/`. `MEMLAB_LAB` defaults to `lab/` in the repository.

## Safety

- The environment of every tested process is built from nothing: PATH, HOME (in the run folder), TMPDIR (in the run folder), LANG, the adapter's own settings, telemetry off,
  `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY=http://127.0.0.1:9`, `NO_PROXY=127.0.0.1,localhost`. No real key can leak in, nothing gets out.
- Limits in one place: at most 4 clients, 10,000 facts, 500 MB of data, 15 minutes per run; a run over a limit is stopped and marked `harness error`.
- Kill only processes this run started, by pid/pgid recorded at the start. At the end no process of the run is alive (checked).
- Before a run: free memory >= 20%, disk >= 85 GB (`MEMLAB_MIN_DISK_GB`), load <= 10, otherwise wait (plain sleep) up to 10 minutes, then give up with a clear message.

## Command

`python3.12 -m memlab run --system NAME --test 1a [--control [old|new]] --seed 1 [--facts N --rounds M --changed C]` runs ONE run and prints one line.
`python3.12 -m memlab table` prints system x test from the run folders.

## Series, table, export

- Counts are DISTINCT facts per violation word, next to the number of confirmed facts; the rows stay in `verdict.json`.
- A plan key may be `test@label` for one more size of a test (`7@1000` in `docs/plan-7.json`). Test 6 has two controls, test 7 none.
- `series --plan docs/plan.json --systems a,b --name NAME` takes seeds and settings per test from the file (the table of `RULES.md`): seed by
  seed, systems and tests interleaved, control directly before its fault run; one progress line per run.
- `python3.12 -m memlab series --systems a,b --tests 1a,1b --seeds 1,2,3 --name NAME`: control then fault for every combination, seed by seed with
  systems interleaved, each run its own command through the shared run lock (`MEMLAB_RUN_LOCK`, required: a script that runs one command at a time, `one_run.py`).
  The run is started with `run --no-wait` (exit 75 = machine not fit), and the series sleeps outside the lock. A pair finished at the same system, version,
  test, seed, settings and harness commit (last commit touching `memlab/`) is skipped. A `harness error` is repeated once, both runs are kept.
  Uncommitted harness changes are refused unless `--trial`. Lines go to `$MEMLAB_LAB/series/NAME.jsonl`.
- `table [--series NAME]`: the latest run per seed, verdicts and ranges of distinct facts, then observations.
- `export --series NAME --out DIR`: run records with the home path as `~` and the machine name as `<host>`; refuses if a home path, host or user name is left.

## Self-test (accepts the harness)

`python3.12 -m unittest` with toy stores in `tests/toys/`, each a real separate process behind the same interface:
correct toy (append-only file, lock, fsync) holds in every test and every control. Broken toys, each caught in its test with a clean control:
answers before writing (1a); tears a record when killed (1b); reads all and rewrites all without a lock (2a); indexes late, after 2 s (3, reported as a delay) and never (3);
keeps a deleted fact in search (4); brings a deleted fact back after a restart (4); saves twice on every save (duplicates, in the control: must give `no control`).
Tests 5-7 (`tests/test_change_upgrade_size.py`): keeps the old fact beside the new one (5 failed); answers a change before writing it (5k);
has no direct change; loses every fourth record when the new version opens an old store (6); keeps only the newest 60 records (7); over a
limit (7, `not run`).
