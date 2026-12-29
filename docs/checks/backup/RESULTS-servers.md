# Copy of a running store: Hindsight 1.4.1 and Graphiti 1.0.1 (first looks, December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md). Script: `scripts/backup_copy_servers.py` (on top of `backup_copy.py`).
Records: `hindsight.jsonl`, `graphiti.jsonl` (3 trials an arm; all 36 valid: the original held every acknowledged fact).
macOS 26.7, `/usr/bin/rsync` = openrsync (protocol 29). Hindsight: hindsight-api-slim 1.4.1, pg0-embedded 0.18.1 (PostgreSQL 18.7),
no language model. Graphiti: graphiti-core 1.0.1, Neo4j Community 5.26.35, scripted model and embedder on 127.0.0.1.

**What is copied.** Hindsight: the pg data folder (about 1610 files, 75 MB) and pg0's `instance.json`. Graphiti: Neo4j data and
transaction log trees (about 120-140 files, 7 MB).

**N.** Hindsight 200 (rsync takes 0.8 s: 22-26 saves beside it). Graphiti 100 (rsync takes 0.08 s: **1 save** beside it, a thin test).
`slow`: the whole copy takes about 60-70 s: 0.037 s before each file for Hindsight, 0.49 s for Graphiti.

**Counted:** facts whose save was answered before the copy began (206 for Hindsight, 106-122 for Graphiti). Saves are synchronous;
Hindsight's status call showed 0 pending and 0 processing operations.

## Results (n of 3)

| Arm | Hindsight at opening | Hindsight facts, afterwards | Graphiti at opening | Graphiti facts, afterwards |
|---|---|---|---|---|
| `clean` | silent 3 | all 3, works on | silent 3 | all 3, works on |
| `idle` | silent 3 | all 3, works on | silent 3 | all 3, works on |
| `rsync` | **refuses 2**, silent 1 | refused 2: new save fails, stays; all 1 | silent 3 | all 3, works on |
| `slow` | silent 3 | all 3, works on | silent 3 | all 3, works on |
| `snapshot` | silent 3 (no overlap 2) | all 3, works on | silent 3 (no overlap 3) | all 3, works on |
| `good` | silent 3 | all 3, works on | silent 3 (no overlap 3, by design) | all 3, works on |

"Silent" by the words of BACKUP.md. The database logs do say that they recovered (PostgreSQL: "was not properly shut down; automatic
recovery in progress"; Neo4j `debug.log`, INFO: "Recovery required ... completed") in every copy made while running (`idle`, `rsync`,
`slow`, `snapshot`), and not after `clean` or `good`.

## The loss: Hindsight `rsync`, trials 2 and 3

- At copy time openrsync gave up on `pg/pg_wal/000000010000000000000002`, the write-ahead log file being written
  ("hash does not match, will not redo"), **exit 1**. The file is not in the copy. It also left folders at mode 755.
- At opening Hindsight **refuses**: the server exits after 5 start attempts (about 66 s). PostgreSQL: `data directory ... has invalid
  permissions`. So the refusal is about the mode of the folder, not about the missing log.
- **After `chmod 700` (our step, not a documented one)** it opens. PostgreSQL recovers to the end of log file 1 and says nothing of a
  missing file. Listing and store: **26 of 206** facts, search 2 of 20; new saves are answered; health `healthy`; no failed operation.
- The only unusual line is Hindsight's own `Created a NEW, EMPTY embedded PostgreSQL instance`, which is wrong: 26 old facts are there.
  Guess, not checked: the failed starts left pg0 without its instance record.
- `hindsight-admin repair-bank --all`: exit 0, nothing brought back.
- Cause, checked in the kept folders: log file 2 is in the original and not in the copy. Trial 1 copied it (exit 0) and lost nothing.
- Kept: `lab/backup/hindsight-rsync-t2-*`, `-t3-*` (not committed).

After `chmod` this has the shape of the bad end (opens without a word about it, answers, facts missing), but it takes a copy tool that
had already reported an error, a plain `rsync` of a running PostgreSQL (which its guide warns of) and our own `chmod`. Not a finding
against a promise.

## Against the expected column

- Hindsight `rsync`: expected "refuses, or opens with facts missing"; got refuses 2, all 1.
- Hindsight `slow`: expected "the same, more often"; got **all 3 of 3**. Our file-by-file copy omits nothing and reads the log late.
- Graphiti `rsync`, `slow`: expected "refuses, or recovers from its log"; recovered 6 of 6.
- `idle`, `snapshot`, `good`, `clean`, both systems: as expected (`idle`: all, after recovery from the log).

## The documented good way

- Hindsight: `hindsight-admin backup` while saves go on (2-3 s, 70-84 saves beside it, 0.6 MB zip), then `restore --yes` into a new
  store (the server started once to make the tables). All 3 of 3.
- Graphiti: **Neo4j Community has no online backup.** The server is stopped (so the writer too), then `neo4j-admin database dump` of
  `neo4j` and `system`, later `load` into an empty store. All 3 of 3.

## Time of one trial (seconds, whole trial; 2 trials ran at once)

| | clean | idle | rsync | slow | snapshot | good |
|---|---|---|---|---|---|---|
| Hindsight | 79-100 | 88-105 | 85 (refused: 222-230) | 147-148 | 75-92 | 96-102 |
| Graphiti | 100-103 | 114-115 | 104-106 | 166-167 | 103-105 | 106-108 |

Of these, 30 s are the planned wait; Graphiti's read of the original takes 20 s.

## Doubts about this script and these runs

- **No checkpoint fell inside any copy.** Every recovery started from the same position (PostgreSQL `0/179FA90`, Neo4j byte 3238, the
  latter seen in trials 2 and 3). PostgreSQL's timed checkpoint is 5 minutes and a trial is shorter. A store that checkpoints while the
  files are read is the harder case for `rsync`, `slow` and `snapshot`; nothing here says those copies are safe then. Next step: an arm
  that calls `CHECKPOINT` / `db.checkpoint()` in the middle of a slow copy.
- Graphiti's `rsync` overlapped with one save, `snapshot` with none.
- `slow` takes the list of files at its start: log files made later are not copied. Hindsight then recovers to the end of the last file
  it has, again without a word. The counted facts are older than that.
- `store` of a refused opening is read with our own PostgreSQL on a clone, after `chmod 700` on the clone.
- Search asks for the subject's name, not the question: in a clean Hindsight copy the question ranked its own fact 10th to 25th of about
  200 results (no reranker, near-equal sentences). Search is a sample of 20 facts; listing and store cover all.
- One copy tool (openrsync). GNU rsync 3, cloud sync and Time Machine were not tried.
- Redone before the counted trials: Hindsight `clean` 1 (search by question) and `rsync` 1 (no `chmod` step yet); Graphiti `clean` 1
  (ordinary start-up warnings counted as `log only`). Noise lines are filtered since.
- Network: Hindsight's launcher saw no Python connect leaving the machine. Graphiti ran with telemetry off and a clean environment; its
  connect log was not collected.

## Third round: a checkpoint in the middle of the copy (`slow-checkpoint`, December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md), "Third round". Records: the `slow-checkpoint` lines of `hindsight.jsonl` and
`graphiti.jsonl`. Same versions. Our own file by file copy, about 60-70 s, while saves go on.

**Who made the checkpoint (forced by us in both).**
- Hindsight: `CHECKPOINT` sent when one third and two thirds of the files were copied. Proof: `redo_lsn` of `pg_control_checkpoint()`
  before and after (for example `0/179FA18` to `0/5CE9818`, sent 23.7 s, finished 23.8 s after the copy began).
- Graphiti: **not as the table says.** Neo4j Community 5.26.35 has no `db.checkpoint()` ("There is no procedure with the name"). The
  timed trial (1) shows that and is marked `no checkpoint inside`; it lost nothing and does not count. In trials 2-4 we set
  `db.checkpoint.interval.time=10s` in our own run's `neo4j.conf`, so Neo4j's own scheduler made the checkpoints. Proof: its `debug.log`,
  "Checkpoint triggered by "Scheduled checkpoint for every 10 seconds threshold"", 5 completed inside each copy.

| System | Trials counted | Checkpoints inside each copy | At opening | Facts, afterwards | Expected | Met? |
|---|---|---|---|---|---|---|
| Hindsight | 1-3 (1 is the timed one) | 2 | **refuses 3 of 3** | none served; new save fails; stays | refuses, or facts missing or a damaged table, at least 1 of 3 | yes |
| Graphiti | 2-4 | 5 | **refuses 3 of 3** | none served; new save fails; stays | refuses or recovers; never silently short | yes |

206 counted facts for Hindsight, 124-125 for Graphiti; 2224-2715 and 626-657 saves answered during the copy. All originals held every
acknowledged fact; the checker passed on each original (`pg_amcheck` and `neo4j-admin database check`, exit 0). On the copies neither
checker could look: PostgreSQL does not start, and Neo4j's checker stops at "Active logical log detected". So nothing is said about
damaged tables, only that the copies do not open. `hindsight-admin repair-bank` was not run: nothing was open.

### Causes (kept folders)
- **Hindsight, all 3:** `PANIC: could not locate a valid checkpoint record`. The copy's `pg_wal` holds **no log file at all**. The copy
  tool listed the files at its start (log files `...01` and `...02`); after the checkpoints PostgreSQL had removed or renamed them
  (both in `vanished`), and the newer files were not in the list. `pg_control`, copied near the end (about 69-70 s), points to a
  record in one of the newer files (for example `0/A064070`).
- **Graphiti, trials 2, 3:** Neo4j recovers from byte 11998693 / 11980653 of the transaction log (in the first round: 3238) and fails with
  `ArrayIndexOutOfBoundsException`. **Trial 4:** byte 12415141; "Error reading transaction logs, recovery not possible" and
  `MalformedSchemaRuleException` (a property record that is not in use). Guess, not tested: the store files were copied in the first
  seconds, the transaction log and the checkpoint file last (`data/` comes before `transactions/` by name), so recovery starts after
  changes that the early copies do not have.

### Doubts
- **The Hindsight refusal depends on how our tool lists files.** A tool that lists `pg_wal` only when it gets there would copy the newer
  log files. Such a copy would likely open, recover from the last checkpoint and could miss changes in files copied before it: the silent
  case. **This round did not test that.** Next step: the same arm, listing each folder when the copy reaches it.
- The checkpoints are our doing: a `CHECKPOINT` by hand, a 10 s schedule for Neo4j (default 15 minutes). PostgreSQL's own timed
  checkpoint is every 5 minutes.
- The first `read at` list in the Graphiti records was cut at 40 entries and does not show when the log files were read (fixed in the
  script after the runs).
- One timing, one copy tool (ours). "Refuses" here is a plain copy of a running database, which both guides warn of; no finding against a
  promise.
- Times of one trial: Hindsight about 260 s (refusals take 66 s an opening); Graphiti 180 s when it opens, 300-480 s when it refuses.
- Kept, not committed: 3 Hindsight and 3 Graphiti folders in `lab/backup/` (about 1.5 GB).

## Fourth round: the copy lists each folder when it reaches it (`walk-checkpoint`, December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md), "Fourth and last round". Records: the `walk-checkpoint` lines of `hindsight.jsonl`
and `graphiti.jsonl`. Same versions. Our own copy, 59-73 s, files and folders in name order, while saves go on. Checkpoints proved as in
round three: two `CHECKPOINT` by us in PostgreSQL (at about 22 s and 44 s); Neo4j's own scheduler at our 10 s setting (5, 5 and 7 inside).
All originals held every acknowledged fact; `pg_amcheck` and `neo4j-admin database check` passed on each original (exit 0).

| System | Trials | At opening | Counted facts in the store | Listing / search | Checker on the opened copy | Expected | Met? |
|---|---|---|---|---|---|---|---|
| Hindsight | 1 (timed), 2-4 | **refuses 4 of 4** | none served; new save fails; stays | error | cannot connect | opens; facts missing or checker errors, Hindsight silent | **no** |
| Graphiti | 1 (timed), 2, 3 | **opens 3 of 3**, `SHOW DATABASES` online | 90/121 · 89/121 · 123/123 | full listing: `ValueError` 3 of 3; search answers: 9/20 · 9/20 · 20/20 | exit 1, inconsistencies, 3 of 3 | refuses | **no** |

**What Graphiti and Neo4j say.** `neo4j.log` and `debug.log`: a warning "Missing counts store, rebuilding it", recovery "completed", no
error. Search answers, a new save is answered and found. Only the call that reads **all** episodes fails: `ValueError('created_at cannot be
None for episode None')`. By our words that is `told`, not the bad end. A program that only searches and saves gets no error at all
(a reading of the calls made here, not a test of a program). Nothing repairs it in 30 s or by a restart.

**Which facts (Graphiti, one by one, from the kept folders).** Numbers 0-99 are the seeds, then the writer's facts, in the order saved.
- Trial 1: numbers 90-120 missing (31). Trial 2: 89-120 (32). These are **the last facts saved before the copy began**, all answered
  before it. Older ones are there, and the store holds 148 and 166 episodes, so some saved during the copy are there too: a hole in the middle.
- **After one new save and a restart one more, older fact is gone**: number 88 (trial 1), 87 (trial 2). Episodes go 148 → 149 and 166 → 167.
  Guess: the new record took the place of an old one, because the list of free record numbers in the copy is older than the data.
- Trial 3: all 123 counted facts present; listing still fails and the checker still finds errors (9560 `ERROR` lines). How many facts saved
  during the copy are missing was not counted.
- Hindsight: the one by one comparison was **not possible**, no copy opens and PostgreSQL takes no connection.

### Causes
- **Hindsight, all 4:** the log files are in the copy now, recovery runs from the second checkpoint to "redo done", then every connection
  gets `FATAL: pg_attribute catalog is missing 1 attribute(s) for relation OID 2662`. The system's own catalog tables were read at about
  13 s and their indexes at about 31 s; `pg_control`, read at about 66 s, makes recovery start at the checkpoint of about 44 s. What changed
  between a file's reading and that point is never replayed. Guess: the catalog keeps changing because Hindsight creates and drops
  temporary tables while it saves (files `t26_...` vanished during the copy in trial 2).
- **Graphiti:** the same rule. Recovery starts at the last checkpoint (byte 10.7-13 million of the log, 28-78 transactions replayed), while
  the store files were read in the first 12 s. A fact that was saved and answered but not yet written from memory to those files when they
  were read is lost. In trials 1 and 2 the first checkpoint inside the copy finished at 7 s, after several store files were read; in trial 3
  at 3 s. Guess: that is why trial 3 lost no counted fact.
- Against round three (both refused 3 of 3): there the copy lacked the newer log files (Hindsight) or recovery failed (Graphiti).

### Doubts
- A plain copy of a running data folder: both databases' guides say it is not usable. No finding against a promise of either memory system.
- Our own copy tool with a fixed pace; not `rsync` or a sync folder. The checkpoints are forced (by hand; 10 s schedule instead of 15 minutes).
  Without a checkpoint inside, round one's copies lost nothing.
- Graphiti's silent part depends on the program: the database check and the full listing do show the damage.
- Trial 1 of each system is the timed one and is in the table. Four Hindsight trials because the timed one was counted like the others.
- The check of an untouched copy by `pg_amcheck` (added for a copy that opens) never ran: none opened.
- Times of one trial: Hindsight about 260 s, Graphiti about 200 s.
- Kept, not committed: 4 Hindsight folders (without the PostgreSQL program in them) and 3 Graphiti folders in `lab/backup/`.
