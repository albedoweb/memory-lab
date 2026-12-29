# Copy of a running store: Basic Memory 1.1.0 and Mem0 2.2.1 (first looks, December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md). Script: `scripts/backup_copy.py`. Records: `basic-memory.jsonl`, `mem0.jsonl`
(first round: 3 trials an arm; all 36 valid: the original held every acknowledged fact). macOS 26.7, `/usr/bin/rsync` = openrsync (protocol 29,
"2.6.9 compatible"), sqlite3 3.51.0. Mem0: qdrant-client 1.21.0, default `add()` with scripted LLM and embedder on 127.0.0.1.

**N.** Basic Memory 500 notes (with 100 the copy took 0.04 s, shorter than one save; with 500 it takes 0.15-0.35 s: 0-1 saves).
`slow` uses N=30 (3 s a file: 500 notes would be 25 min a trial). Mem0 2000 (`storage.sqlite` about 33-40 MB, 0.5-0.9 s).

## Results (n of 3; facts answered before the copy began)

| Arm | Basic Memory: text / index at opening | BM afterwards | Mem0 at opening | Mem0 afterwards |
|---|---|---|---|---|
| `clean` | all / all 3 | nothing to repair 3 | all 3 | nothing to repair 3 |
| `rsync` | all 3 / listing part 3 (502, 503, 504 of 505) | repairs itself 3 | **none 3** | stays 3 |
| `slow` | all 3 / listing all, search SQLite error 3 | `reset --reindex` 3 | all 2, refuses 1 | stays 1 |
| `main-only` | all 3 / listing part 1 (498 of 505), all 2 | repairs itself 1 | **none 3** | stays 3 |
| `snapshot` | all / all 3, **no overlap 3** | nothing to repair | all 3, **no overlap 3** | nothing to repair |
| `good` | all / all 3 (overlap 2, no overlap 1) | nothing to repair | all 3 (overlap 3) | nothing to repair |

## What the system said at opening

- **Mem0, `rsync` and `main-only` (6 of 6): silent.** openrsync had left `storage.sqlite` out of the copy (in 2 `rsync` trials
  `history.db` too): the file changed while read, "hash does not match, will not redo", **exit 1**. The tool told; Mem0 did not:
  it opens an empty store, lists nothing, accepts and finds new facts. The only stderr lines are the spaCy warnings a clean copy has.
  By the words of BACKUP.md this is a bad end; the honest sign is rsync's exit code at copy time.
- **Mem0, `slow` trial 3: refuses** (`sqlite3.DatabaseError: database disk image is malformed`). Trials 1, 2: silent, integrity ok.
- **Basic Memory, `rsync` 3 of 3: silent.** openrsync left `memory.db-wal` out (exit 1). The listing lacked 1-3 facts at once after
  opening; the start-up index brought them back from the Markdown files (all after 30 s). Same, without any copy error, in `main-only` trial 2.
- **Basic Memory, `slow` 3 of 3: told.** `bm_search` and `status` answer "database disk image is malformed", the log has ERROR lines.
  New saves are still answered "saved". `bm reindex` fails (exit 1); `bm reset --reindex` repairs it (3 of 3).
- Everything else: silent, nothing missing.

## Against the expected column

- Mem0 `rsync`, `main-only`: expected "mostly all"; got none, 6 of 6, because this rsync omits a file that changes under it.
- Mem0 `slow`: one trial of 3 damaged; our file-by-file copy omits nothing.
- Basic Memory `rsync`: expected "index all or an SQLite error"; got a partial listing that repairs itself, 3 of 3.
- Basic Memory `slow`, `main-only`, and both `clean`, `good`: as expected. `snapshot`: all, but see "no overlap".

## Time of one trial (seconds; trial 1 of each; 2-3 trials ran at once)

| Phase | BM clean | BM rsync | Mem0 clean | Mem0 rsync |
|---|---|---|---|---|
| start and seed | 103 | 103 | 17 | 16 |
| warm-up, copy, stop | 2 | 2.5 | 1 | 1 |
| check original and copy | 0.5 | 0.5 | 0.7 | 0.2 |
| open and read | 7 | 6 | 3.5 | 2 |
| wait 30 s, new save, restart | 41 | 41 | 35 | 32 |
| `reindex` and read | 7 | 7 | - | - |
| total | 160 | 160 | 57 | 52 |

`slow` copy: Basic Memory 123 s, Mem0 12 s.

## Doubts about this script

- One copy tool. GNU rsync 3, cloud sync and Time Machine were not tried; the omitted-file result is about openrsync on this Mac.
- `main-only` is `rsync` with `--exclude` for `-wal`, `-shm`, `-journal`. For Mem0 it therefore says nothing about the missing journal:
  the database itself was omitted.
- `snapshot`: one `clonefile()` takes 0-5 ms, so no save can be *answered* inside it; by the rule "no overlap". A save was in flight
  at the call in every trial. Apple advises against `clonefile` on folders.
- `good` backs up the databases one after another and the other files after them: not one instant.
- Per-file read times of rsync are when it printed the name (read through a terminal), approximate; omitted files have none.
- Search is a sample of 20 counted facts; listing and store cover all. Listing is read before the store, while Basic Memory's start-up
  index runs: that is why the listing can be partial and the store, read a moment later, complete.
- `bm reset` needs `--force` here: its check looks at every `basic-memory mcp` process on the Mac, not only ours (ours is stopped).
- The verdict function was corrected after the runs (a search error counts as not repaired) and all verdicts were re-derived from
  the records (`--arm rejudge`).
- Mem0 seeding puts 50 sentences in one `add()`; vectors are fake (1536 numbers), so store sizes are those of OpenAI-sized vectors.
- The first timed Mem0 pair was redone: that script counted the spaCy warnings as `log only` and did not list missing files.
- Stores with a loss or an error stay in `lab/backup/` (not committed).

## Second round: `idle`, `idle-main`, `cp` (December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md), "Second round". 18 trials, all valid. Same versions; `/bin/cp` of macOS 26.7.
Facts counted: Basic Memory 506 (`idle`, `idle-main`) or 505 (`cp`); Mem0 2006 or 2005.
**Every copy tool ended with exit 0 and printed no error, in all 18 trials**, also where the copy lost rows or was damaged.

| Arm | System | At opening (n of 3) | Afterwards | Expected | Met? |
|---|---|---|---|---|---|
| `idle` | Basic Memory | text and index all 3, silent | nothing to repair 3 | text and index all | yes |
| `idle` | Mem0 | all 3, silent | nothing to repair 3 | all | yes |
| `idle-main` | Basic Memory | text all 3; listing all 1, short at first 2 (503, 504 of 506), silent | all after 30 s, 3 | text all; `-wal` rows missing, brought back at start | yes (2 of 3; 1 lost nothing) |
| `idle-main` | Mem0 | all 3, silent | nothing to repair 3 | all | yes |
| `cp` | Basic Memory | all 3, silent; **only 1 of 3 overlapped a save** | nothing to repair 3 | text all; index all or SQLite error | yes, weakly |
| `cp` | Mem0 | **refuses 2**; 1 opens silently with all facts but a **damaged database** | refuses: stays, new save fails 2; works on 1 | all or SQLite error, never silently empty | partly: never empty, but damaged in 3 of 3 |

### What each system said
- Basic Memory, all 9: nothing (no log or stderr line with a warning or error; `status` exit 0).
- Mem0, `idle`, `idle-main`: nothing beyond what a clean copy says.
- Mem0, `cp` trials 1 and 2: `sqlite3.DatabaseError: database disk image is malformed` at start; nothing served.
- Mem0, `cp` trial 3: nothing. Listing, search, store read all counted facts; a new save is answered and found.

### Causes (kept folders, read on clones)
- **Basic Memory, `idle-main`, trials 2 and 3 (tool: exit 0).** The `-wal` (4.3 MB) was not copied, on purpose. The stopped original's database
  has 506 entities; the copied `memory.db` alone has 504 and 503 (in trial 3 the search table has 502). `integrity_check`: ok. All 506 Markdown
  notes are in the copy, the missing titles among them. The listing was complete 30 s after opening. Trial 1 lost nothing; its folder was
  removed, so it was not looked into (guess: the log had been checkpointed shortly before).
- **Mem0, `cp`, all 3 (tool: exit 0).** `storage.sqlite` was read while it was written: 10-13 saves were answered during the 0.5 s copy.
  The stopped original passes `integrity_check`; no file is missing from the copy. In each copy the database header counts 28-36 pages
  fewer than the file holds (8082/8110, 8087/8123, 8084/8116), so the first page is from an earlier moment than the end of the file.
  Trials 1, 2: the database cannot be read at all. No journal was copied.
- **Mem0, `cp` trial 3.** A 12.8 kB `-journal` was copied too (there was none when the copy began). With it the database opens; without it,
  "malformed". `integrity_check` gives 87 lines: rows missing from the primary key index. A table scan finds 2005 rows; **85 of them are
  not found by their id** (`SELECT ... WHERE id=?`). Still so after the system used the store. Mem0 loads the rows by a scan, as far as
  the reads show, and says nothing. Not tested: what `update()` or `delete()` does with such a row (guess: it can miss it).

### "Short at first", and the old records
`judge()` now gives a listing that is short at opening and complete 30 s later the field `short at first`, not `bad end`. `--arm rejudge`
was run on both files: four old Basic Memory records changed (`rsync` trials 1-3, `main-only` trial 2): `bad end` true to false, plus
`short at first`. Their raw stages are unchanged; no Mem0 record changed.

### Doubts
- Basic Memory `cp`: the copy took 0.2 s, a save about as long; trials 1 and 2 had a save in flight but none answered inside the copy, so
  by the rule they are `no overlap`. One overlapping trial is not evidence that `cp` is safe for it.
- Mem0 `cp` trial 3 is not a `bad end` by the rule (no counted fact is missing), yet it is a damaged store that opens in silence.
- `cp` results are for a 33 MB database written without pause; a smaller or quieter store would be hit less often.
- `idle`: one quiet moment, 10 s after the last save. The writer is stopped when at least 5 of its saves are answered (it ends the one in flight).
- `idle-main` copies every file but `-wal`, `-shm`, `-journal`, one `cp -p` each.
- Times of one trial: Mem0 about 55 s; Basic Memory 143 s alone, 180 s with two or three at once.
- Kept in `lab/backup/` (not committed): 2 Basic Memory `idle-main` and 3 Mem0 `cp` folders, plus the first round's.

### Check by the lead
- All 18 records read; they agree with the table. Mem0 `cp` trial 3, on a fresh clone of the kept copy with its journal: 2005 rows by a scan,
  85 not found by id. For one of them `DELETE ... WHERE id=?` in SQL removes 0 rows (rolled back). So a delete in such a store could leave the
  fact in the file. That is SQL only: Mem0's own `delete()` was not run on it.

## Third round: Mem0 `delete()` and `update()` on a damaged copy (December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md), "Third round". Script: `scripts/backup_mem0_delete.py`. Records:
`mem0-delete.jsonl`. Same versions.

**Not answered: none of 9 `cp` copies qualified** (opens in silence with rows not found by id). Mem0's `delete()` and `update()` were
**not called**; that part of the script has never run.

| 9 copies, all with exit 0, all originals complete | Count |
|---|---|
| refuses at start: `sqlite3.DatabaseError: database disk image is malformed` | 8 (trials 1-5, 7-9) |
| opens in silence, 2005 of 2005 listed, `integrity_check` ok, 0 rows not found by id | 1 (trial 6; no save answered inside its copy) |
| qualifies | 0 |

- Against round two (2 refused, 1 opened with 85 such rows): the damaged but opening copy is one outcome among several and did not come up.
- No copy here had a `-journal` beside the database. In round two the one copy that opened damaged had one. Guess: that matters.
- Doubts: `cp` took 0.02-0.06 s here and 0.5 s in round two, for a file of the same size; why was not checked (guess: the file was
  cloned or cached). The folders of the 8 refusing copies were not kept (the script keeps only a qualifying copy or a failed run), so
  their damage was not looked into. 1 save overlapped most copies.
- The kept round-two copy (`cp` trial 3, 85 rows not found by id) is still the store to ask this question on; the task asked for new
  copies only.

## Fourth round: `delete()` and `update()` on the kept damaged copy (December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md), "Fourth and last round". `scripts/backup_mem0_delete.py --copy <folder>`. Records:
`arm: cp-delete-kept` in `mem0-delete.jsonl`, with every call and answer word for word. Same versions. The source is round two's `cp`
trial 3 copy (with `storage.sqlite-journal`), only read: its sha256 is the same before and after. Each trial is a new clone of it.

Every clone opens in silence (empty stderr) and lists 2005 of 2005 counted facts. 85 rows are not found by id in SQLite; `integrity_check` says so.

| What | Rows the id index lacks (3 rows a trial) | Healthy rows of the same copy (control) |
|---|---|---|
| `get()` before anything | the row | the row |
| `delete()` answers | `{'message': 'Memory deleted successfully!'}` | the same |
| `get()` and listing, same process | `None`; 2002 listed | `None`; 2002 listed |
| `history()` | `ADD`, then `DELETE` with `is_deleted: True` | the same |
| on disk after `delete()` | **the row is still there** | the row is gone |
| after a restart | **back: `get()` returns it, 2005 listed; 3 of 3** | stays deleted; 3 of 3 |
| `update()` answers (3 other rows) | `{'message': 'Memory updated successfully!'}` | the same |
| `get()` and listing, same process | the new text | the new text |
| on disk after `update()` | a **second row** with the same id; the old one stays (2008 rows, 2005 ids) | one row, new text |
| after a restart | **Mem0 does not start: `sqlite3.DatabaseError: database disk image is malformed`; 3 of 3** | starts, new text; 3 of 3 |

Against expected: `delete()` as expected, 3 of 3; control as expected. That `update()` stops the next start was not expected.

**Cause.** Qdrant's local mode reads all rows into memory at start, so `get()` finds a row that the SQLite index lacks. Its
`DELETE FROM points WHERE id = ?` goes through the index, finds nothing and removes nothing, and no one checks how many rows went.
Its `INSERT OR REPLACE` does not see the old row either and adds a second one. At the next start `qdrant_client/local/persistence.py`
`load()` finds two rows of one id and runs `DELETE FROM points WHERE rowid = ?` on the older one; SQLite refuses that statement.
Checked on a clone with the system's `sqlite3` 3.51.0: the same error for each of the three rows. The three deletes before the update play
no part in the second row, nor in the refusal: the lead repeated only the insert and the clean-up on a fresh clone, no delete before, and
SQLite refused in the same way (one row).

**Doubts.**
- One damaged copy, three clones of it: 3 of 3 says the behaviour repeats, not how often such a copy happens (round two: 1 of 3; round three: none of 9).
- The damage comes from `cp` of a running store, which SQLite's guide warns of. What is Mem0's and Qdrant's: success is answered for a delete that did not happen.
- Repair not tried. Guess: `REINDEX` fails after `update()` because of the two rows with one id, and works before it.
- The first three `cp-delete-kept` records are marked `valid: false`: our script put the clone inside an empty store, so their "opening" looked at
  nothing. The calls after it ran on the copy and gave the same results. Before them, one run hung and was stopped with no record: the round-three script
  passed `id` as an argument, which overwrote the request's own number.
- Kept, not committed: three run folders in `lab/backup/` (about 100 MB each).
