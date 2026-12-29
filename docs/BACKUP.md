# A copy of a running memory store: which copy is safe?

Written December 28, 2026, before any code or run. First looks, 3 trials an arm; a counted series only where they show something. $0, scripted
model, own stores only. What is documented and known: [backup-reading.md](backup-reading.md). Common rules: [SCREENING.md](SCREENING.md).

## Question
Somebody copies the folder of a memory system while it runs and saves (a nightly `rsync`, a sync folder, Time Machine). Later the copy is all
that is left. Which facts are there, and does the system say anything if some are not? The useful answer is "this copy is safe, that one is not".

## A trial
1. A new store, `N` facts saved, each acknowledged. `N` is chosen in the timed trial so that a copy takes long enough to overlap with saves; it is written down.
2. A writer keeps saving new facts, one after another. Each has a number, the time it was sent and the time its save was answered.
3. The copy is made while the writer runs: start and end time, and for each file its size and the time it was read where the tool tells it.
4. Writer and system are stopped. The original is kept aside and read as well: it must hold every acknowledged fact, else the trial is not valid.
5. The copy is put **at the original path** (so that absolute paths are no reason for a loss), a second copy of it kept untouched. The same version opens it.
6. Reads: listing, search in own words, the store itself. Every message of the system and its log since the start is kept.
7. One new fact is saved and found; stop, start, all reads again.
8. Where a repair is documented, it is run after step 7, and all reads again.

**Counted:** only facts whose save was answered *before the copy began*. They must be in the copy. Facts saved during the copy may be there or not: noted, never a loss.

## Arms
| Arm | How the copy is made |
|---|---|
| `clean` (control) | the system is stopped normally, then `rsync -a` |
| `rsync` | `rsync -a` of the whole folder while it runs: file after file in name order; version named |
| `slow` | the same files in the same order, 3 s between two files while the writer goes on. Made by us, to stand for a slow disk or an upload; always named so |
| `main-only` | only the main database file, without its `-wal` / `-journal` neighbour (what "I copied the .db" means). SQLite systems only |
| `snapshot` | `cp -Rc` of the folder. This clones each file by itself, so it is **not** one moment for the folder; a true one is the single call `clonefile()` on the folder, which is what this arm uses. Apple's manual page advises against `clonefile` on folders: noted |
| `good` | the way the system or its database describes: SQLite `.backup` for each database + the other files; `hindsight-admin backup` / `restore`; `neo4j-admin database dump` / `load`, server stopped |

An arm in which no save was answered between the first and the last file read did not test anything: `no overlap`, not "safe".

## Words
Facts, of those counted: `all` · `part` with the number · `none`. For Basic Memory apart: **text** (the Markdown files) and **index** (listing, search).
At opening: `silent` · `log only` · `told` (in an answer or a status call) · `refuses` (error, nothing served).
Afterwards: `works on` / `new save fails`; `repairs itself` · `repaired by the documented way` · `stays`.

**Bad end (lead):** the copy opens `silent` or `log only`, answers as normal, and a counted fact is missing. An error at opening is the honest end.
A loss in `rsync`, `slow` or `main-only` is what SQLite, PostgreSQL and Neo4j warn of; not a bug of the memory system. What can be a lead there: it opens in silence, or its guide says nothing.
A loss in `good` or `snapshot` would be a finding against a promise and gets the full five checks.

## Expected (from the code read, before any run)
| | `clean` | `rsync` | `slow` | `main-only` | `snapshot` | `good` |
|---|---|---|---|---|---|---|
| Basic Memory 1.1.0 | all | text all; index all or an SQLite error, if a checkpoint fell between `memory.db` and its `-wal` | the same, more often | text all; rows still in the `-wal` missing, brought back from the Markdown files at start, in silence | all | all |
| Mem0 2.2.1 | all | mostly all; a copy taken inside a write can be damaged | the same: one file holds all memories, so the pause changes little | the same as `rsync` | all | all |
| Hindsight 1.4.1 | all | refuses, or opens with facts missing | the same, more often | does not apply | all, after recovery from the log | all |
| Graphiti 1.0.1 (Neo4j) | all | refuses, or recovers from its log | the same, more often | does not apply | all, after recovery | all |

server-memory keeps one file and replaces it by renaming: not run, unless time is left.

## Doubts to remove
The copy tool is at fault or skipped a file; the original lacked the fact as well; the search missed a fact that is stored (so the store itself is read);
the fact was acknowledged but still queued (systems with a queue: counted from the moment their status call says it is done);
background work repaired it later (reads again after 30 s and after the restart).

Order: Basic Memory and Mem0, then Hindsight, then Graphiti. The first trial of each system is timed before the rest is planned.

## Second round of Basic Memory and Mem0 (written December 28, after the first 36 trials, before these runs)

What the first round could not say: `main-only` went through the same rsync that leaves a changing file out, so for Mem0 it says nothing about a missing journal;
the writer never paused, while a nightly copy mostly meets a system that is running and quiet; one copy tool only.

| Arm | How | Expected: Basic Memory | Expected: Mem0 |
|---|---|---|---|
| `idle` | the system runs, the writer has stopped and 10 s have passed; then `rsync -a` of the whole folder | text and index all | all |
| `idle-main` | the same moment, `cp -p` of the main database file and the other files, without `-wal`, `-shm`, `-journal` | text all; index rows still in the `-wal` missing, brought back from the Markdown files at start | all: no journal is left between two saves |
| `cp` | `cp -Rp` of the whole folder while saves go on; it does not compare what it copied | text all; index all or an SQLite error | all, or an SQLite error (seen once in three in `slow`); never silently empty |

An `idle` arm has no overlap by design; that is the question there, not a fault of the trial. `idle` losing a counted fact, with the tool's exit 0, would be the strongest result here.
Words: a listing that is short for some seconds and complete after 30 s is reported as "short at first", not as a bad end; the bad end needs a fact that stays missing.

## Third round: the hard moment (written December 28, 2026, before the runs)

In round one no checkpoint fell inside a copy of Hindsight or Graphiti, so every copy could be recovered from one unbroken log.
One arm for that, and one question left from Mem0. Three trials each.

| Arm | What | Expected |
|---|---|---|
| `slow-checkpoint` | as `slow`; when a third of the files is copied, and again at two thirds, the database is told to checkpoint (`CHECKPOINT` in PostgreSQL, `CALL db.checkpoint()` in Neo4j) while the writer goes on | Hindsight: refuses, or opens with facts missing or a damaged table in at least 1 of 3. Graphiti: refuses or recovers; never silently short |
| `cp` + delete | three new Mem0 `cp` copies until one opens in silence with rows not found by id (at most 9 copies); then Mem0's own `delete()` and `update()` on one such row, a restart, and a look whether the fact is back; the same on a healthy row of the same copy as control | `delete()` answers with success, the fact is gone until the restart and back after it |

A forced checkpoint is our doing: PostgreSQL makes one by itself every 5 minutes by default, so a copy that takes longer meets one anyway.
The records say it was forced. PostgreSQL's guide says a plain copy of a running data folder is not usable, so a loss there is the
known rule shown by a run, not a fault of Hindsight; what counts is what the system says when it opens the copy.

## Fourth and last round of the first looks (written December 28, 2026, before the runs)

In round three our tool listed all files at its start, so the newer PostgreSQL log files were never copied and Hindsight refused.
Many copy programs list a folder only when they reach it. And Mem0's `delete()` was not reached.

| Arm | What | Expected |
|---|---|---|
| `walk-checkpoint` | Hindsight and Graphiti, as `slow-checkpoint`, but each folder is listed when the copy reaches it. Every opened copy is also read by the database's own checker (`pg_amcheck`; `neo4j-admin database check`, server stopped, on a clone) | Hindsight: opens; at least 1 of 3 with counted facts missing or errors from `pg_amcheck`, and Hindsight says nothing. Graphiti: refuses, as in round three |
| delete on the kept copy | a clone of round two's Mem0 `cp` trial 3 copy, with its journal; the worker's sequence of round three; three fresh clones | `delete()` answers with success, the fact is gone until a restart and back after it, 3 of 3; the healthy control row stays deleted |

After this round the first looks end. A counted series needs a reason that a reader or a maintainer can use.

## Conclusion after four rounds (December 28, 2026)
**Changed by the fifth round, part A (below):** `rsync` after 10 s without saves is not safe for Graphiti, and a clone of the folder is not one moment. For readers two ways stay: program stopped, or the database's own backup command (SQLite `.backup`, `hindsight-admin backup`, `neo4j-admin dump` with Neo4j stopped).

Three trials an arm (four in one). Tables: `checks/backup/RESULTS-sqlite.md`, `RESULTS-servers.md`.

| How the copy was made | Mem0 | Basic Memory | Hindsight | Graphiti (Neo4j) |
|---|---|---|---|---|
| program stopped; the documented way; a clone of the folder; `rsync` after 10 s without saves | all | all | all | all |
| ordinary copy while saves go on | `rsync` ends with an error (exit 1) and the copy opens empty; `cp` ends well and the copy refuses or is damaged. Mem0 itself says nothing when it opens | text always whole; the index is damaged at worst, says so, `reset --reindex` repairs | all, or refuses; after our `chmod` 26 of 206 facts, in silence | all without a checkpoint inside; with one, refuses, or opens without some of the last saved facts |

- **The worst end is a copy that opens and says nothing.** Seen in Mem0 (empty, though the Mac's `rsync` did end with exit 1; or, in one copy, 85 rows that cannot be deleted for good) and in Graphiti
  (31 and 32 facts gone; search and save work, only the full listing fails).
- Basic Memory stands out because the text is in plain files and the database can be built again from them.
- The guides of SQLite, PostgreSQL and Neo4j all warn of such copies.
- Limits: one Mac, small stores, few saves beside the clones; the pace of the slow copies and the checkpoints were forced by us. The
  counts say what can happen, not how often. No counted series follows: it would only measure our own pace.

## Fifth round: an independent repeat, the pace of a real agent, Linux (written December 28, 2026, before any of its runs)
Why: rounds one to four share one writer, one copy script and one Mac. Is it our writer, our setting, our copy tool?

**A. Independent repeat (Mac).** Another worker with its own writer and its own copy commands. It does not open `scripts/backup_*`, the records,
the RESULTS files or the kept stores before its own table is committed; it gets the claims below and the systems' own guides only.
1. Mem0, `rsync -a` of the folder while it saves: the copy opens empty, nothing said.
2. Mem0, `cp -R` while it saves: some copies damaged; in one that opens, `delete()` of a row that the id index lacks answers success and the row is back after a restart. The worker makes its own damaged copy, at most 30 copies; none = "not reproduced".
3. Graphiti (Neo4j): a slow copy with a checkpoint inside opens "online" and the last facts saved before the copy are gone. The copy command is a real tool at a limited speed (`rsync --bwlimit` or the like), not our script. First with Neo4j's own checkpoint settings, then with a short interval, always named.
4. The four safe ways, all four systems, 3 trials each: documented backup; stopped first; clone of the folder (first called "one-moment snapshot", see below); `rsync` after 10 s without saves.

**One moment or not (asked by the independent worker, December 28).** Apple's manual says a folder is cloned item by item, and advises against `clonefile` on folders.
Our "one-moment snapshot" may therefore not be one. A probe before the word is used for readers: a writer adds the same counter to two files far apart in a
folder of thousands of files; in 50 clones, do the two ever disagree by more than the write in flight? If yes, the arm is renamed "clone of the folder" everywhere.
**Answer:** they disagree in 100 of 100 clones. A clone of a folder is not one moment. Renamed; the short name `snapshot` stays in old records only. That it lost nothing in our trials says that it is quick, not that it is safe by design.

**Pace.** Claims 1-3 at three paces: one save after another; one save every 10 s; one a minute. At the two slow paces the copy starts (a) at a moment
drawn at random and (b) on purpose together with a save. (a) says what a person would meet, (b) what is possible; never added together. 10 copies
of each kind at 10 s, 5 at a minute, 3 for Graphiti. For each copy: was a save in flight, how long since the last answer, how long did the copy take.

**B. Linux, in containers.** GNU `rsync -a` and GNU `cp -R`; the store lies on the container's own disk, not on a folder shared with the Mac.
All four systems where they install; pace one after another and 10 s; 3 copies each; the four safe ways once each, the snapshot only if the disk can do it (else: "not possible here").

**Counted** as before: facts answered before the copy began. Control in each arm: the original, stopped after the copy, holds all of them.

**Expected.** A1 at full pace: yes; at 10 s and a minute with a random start: whole in most copies, since nothing is being written between saves;
together with a save: some empty or refused. A2: damage only when a save overlaps. A3 at Neo4j's own settings (15 minutes): no loss in a copy
shorter than that. A4: all. B: GNU rsync behaves as the Mac's or better, since it does not leave out a file that changed; `cp -R` as on the Mac.
A result against these lines is written down as such. If a safe way loses one counted fact, the page for users is not written until it is understood.

### Results of B (December 28, 2026; `checks/backup/RESULTS-linux.md`, records read by the lead)
- **B.** GNU `rsync` and `cp` always end with exit 0. While saves go on, Mem0's copy refuses to open ("database disk image is malformed") in 6 of 13 trials with
  a save in flight; never empty, never silent. With no save in flight at one save per 10 s: whole, 6 of 6. The other three systems: whole, 18 of 18 each, but their
  copies were short and no save was answered inside those of Graphiti and Basic Memory: thin. The four safe ways, without the clone (the disk cannot do it): whole.

### Results of A (December 28, 2026; `checks/backup/INDEPENDENT.md`, records read by the lead)
- **Mem0, saves without a pause:** `rsync` copy opens empty 9 of 10 (`rsync` itself exits 1); `cp -R` damaged 15 of 30, 14 of them refuse to open. The `delete()` that comes back: no such copy among 30, so it still rests on one damaged copy and is not for readers.
- **The pace of a real agent:** one save every 10 s or one a minute, on the Mac: whole 60 of 60, also when the copy and a save overlap (30). On Linux (part B) `rsync` started together with a save: 2 of 3 refuse. So: rare at this pace, not impossible.
- **Graphiti, slow `rsync`:** Neo4j's own checkpoint settings: whole 3 of 3. Checkpoint every 5 s (forced): the copy does not load in 12 of 12; six were looked at: 5 "online", 1 offline. `rsync` exits 23 and Graphiti's listing raises an error, so with a real tool it is **not silent**. Our "in silence" came from our own copy script.
- **Safe ways:** stopped first, 4 of 4 each; documented, all whole (Hindsight needs `hindsight-admin run-db-migration` before a restore into a new database). Clone 16 of 16, but not one moment.
- **One safe way broke.** `rsync` after 10 s without saves, Graphiti: a checkpoint 39 s into a 103 s copy (both forced by us) leaves the database offline, 2 of 2. Understood: Neo4j writes to its files without any save. By the rule above the page for users may be written, without this way, for all four systems.

**Not here:** one more part of this test is held back until the project it concerns has been told.
