# Independent repeat of the backup claims (Mac), December 28, 2026

Own writer and copy commands: `scripts/backup_independent.py` (Mem0), `backup_independent_safe.py` (safe ways, slow copy),
`backup_independent_probe.py` (folder clone). Records: `independent.jsonl`. Mem0 2.2.1 (`add(infer=False)`, local fastembed,
no `nlp` extra), Basic Memory 1.1.0, Hindsight 1.4.1 (LLM `none`), Graphiti 1.0.1 on Neo4j Community 5.26, scripted model on
127.0.0.1. Each store starts with 2000 facts. `rsync` is the Mac's openrsync. Counted: facts answered before the copy
began; the original held all of them in every trial that has a verdict.

## Final state: claims

| Claim | Pace | Result | Same as claimed? |
|---|---|---|---|
| 1: Mem0, `rsync -a` while saving: opens empty, nothing said | one save after another | empty 9 of 10, whole 1 of 10. Mem0 says nothing; **rsync exits 1 with an error in the 9** | empty: yes. "Nothing said": only by Mem0 |
| 2: Mem0, `cp -R`: some copies damaged | one after another | 15 of 30 fail SQLite's integrity check: 14 refused at opening, 1 opens with every counted fact. The other 15 whole | yes |
| 2: `delete()` of a row the id index lacks, then it is back | same copies | no copy qualified (the one opening damaged copy has no row outside the index) | **not reproduced** |
| 1, 2 at one save every 10 s, random moment | rsync, cp | whole 10 of 10 each | yes ("whole in most") |
| 1, 2 at 10 s, copy taken together with a save | rsync, cp | whole 10 of 10 each, a save inside every copy | **no**: some empty or refused were expected |
| 1, 2 at one a minute, random and with a save | rsync, cp | whole 5 of 5 in each of 4 groups | random: yes. With a save: **no** |
| 3: Graphiti, slow `rsync` (2000 KB/s, 35 s) while saving, Neo4j's own checkpoint settings | one after another | whole 3 of 3, rsync exit 0 | yes (no loss expected) |
| 3: the same, `db.checkpoint.interval.time=5s` (forced by us) | one after another | does not load in 6 of 6. In the 3 looked at: database **online**, only the 2000 old facts; the 23-27 counted facts saved before the copy are gone, 64-99 empty nodes; Graphiti's episode listing raises `created_at cannot be None` | loss and "online": yes. Not silent: Graphiti errors, **rsync exits 23** |
| 3: the same, one save every 10 s, 5s interval | 10 s | does not load in 6 of 6. In the 3 looked at: 2 online (listing errors; 0 and 1 of 2002 counted facts missing), 1 database offline. rsync exit 23 | partly: does not load; little or no counted loss |
| Folder `clonefile()` is one moment | writer at full speed | **no**: 100 of 100 clones disagree | the word "one-moment snapshot" was wrong |

A first run of the 6 and 6 short-interval trials recorded them all as "refused" without asking the database its status.
Why the slow-pace copies taken with a save stay whole was not checked (guess: the write itself takes milliseconds, and the
copy rarely reads `storage.sqlite` during it). "Together with a save" means: the copy started up to 20 ms before the save began
(Mem0) and a save overlapped it; it does not show that the file was read while it was written.

## Final state: the four safe ways (3 trials each, plus 1 first trial; all copies taken while a writer was at work)

| Way | Mem0 | Basic Memory | Hindsight | Graphiti | Verdict for a user |
|---|---|---|---|---|---|
| program stopped, then `rsync -a` | 4 of 4 | 4 of 4 | 4 of 4 | 4 of 4 | holds |
| documented or the database's own backup | 4 of 4 (SQLite `.backup`; Mem0 documents none) | 4 of 4 (SQLite `.backup` + notes; none documented) | 3 of 3 (see below) | 4 of 4 (`neo4j-admin dump`, server stopped) | holds |
| `rsync -a` after 10 s without saves, program running | 4 of 4 | 4 of 4 | 4 of 4 (1 with rsync exit 23) | 4 of 4, **but see below** | **not safe for Graphiti** |
| `clonefile()` of the folder ("clone of the folder") | 4 of 4 | 4 of 4 | 4 of 4 | 4 of 4 | not one moment (probe): passing trials do not make it safe |

n of n = whole: every counted fact in the public listing and in the store, and a new save works.
Control, 1 per system: restoring the store as it was before the trial is reported `partial` with exactly 2000 facts, so the check sees a loss.

**Breaking "quiet for 10 s" (Graphiti).** 10.3 s without saves, then `rsync -a --bwlimit=700` (103 s), interval
`db.checkpoint.interval.time=45s` so that a checkpoint falls inside the copy (forced by us; time read from `debug.log`).
Checkpoint 39 s into the copy: **database offline, 2 of 2**, rsync exit 23. At 59 s: whole, 1 of 1 (guess: `checkpoint.0` had
been read by then). Earlier attempts that did not bite, at 2000 KB/s: interval 30 s (3 trials, a checkpoint inside 1), aimed
with 60 s (3 trials, inside 1, at 29 s), all whole; `CALL db.checkpoint()` does not exist in Community (3 trials, void).
So the 10 s rule protects Neo4j only if no checkpoint runs during the copy. How likely that is at the default 15 minutes was
not measured.

**Hindsight restore into a new, empty database** fails (`relation "public.session_moments" does not exist`, 2 of 2 of my
tries, one with the full error recorded): run `hindsight-admin run-db-migration` first. With the migration: 3 of 3 whole (the first trial is the failed one).

## The safe ways as a user would type them
`$B` is an empty backup folder. Paths are the usual defaults; use your own if you set others. After any `rsync`, **check the
exit code**: every broken copy of Neo4j and 9 of 9 empty Mem0 copies had a non-zero one.

**Stopped** (quit every process that uses the store first):
```
rsync -a /path/to/mem0-qdrant/ "$B/qdrant/"  &&  rsync -a ~/.mem0/history.db "$B/"      # Mem0
rsync -a ~/basic-memory/ "$B/notes/"  &&  rsync -a ~/.basic-memory/ "$B/config/"         # Basic Memory
rsync -a ~/.pg0/instances/hindsight/data/ "$B/pgdata/"                                   # Hindsight
neo4j stop  &&  rsync -a "$NEO4J_HOME/data/" "$B/neo4j-data/"                            # Graphiti
```
**Documented / the database's own** (restore with the program stopped, at the same paths):
```
# Mem0, may run while saving; the two databases are taken at two moments
mkdir -p "$B/qdrant/collection/mem0"
sqlite3 -cmd ".timeout 20000" /path/to/qdrant/collection/mem0/storage.sqlite ".backup '$B/qdrant/collection/mem0/storage.sqlite'"
sqlite3 -cmd ".timeout 20000" ~/.mem0/history.db ".backup '$B/history.db'"
cp /path/to/qdrant/meta.json "$B/qdrant/meta.json"

# Basic Memory, may run while saving
mkdir -p "$B/config"
sqlite3 -cmd ".timeout 20000" ~/.basic-memory/memory.db ".backup '$B/config/memory.db'"
cp ~/.basic-memory/config.json "$B/config/"
rsync -a ~/basic-memory/ "$B/notes/"

# Hindsight, may run while saving
export HINDSIGHT_API_DATABASE_URL=...          # the same value the server uses
hindsight-admin backup "$B/backup.zip"
hindsight-admin run-db-migration               # restore: needed for a new database
hindsight-admin restore "$B/backup.zip" --yes

# Graphiti / Neo4j Community: offline only
neo4j stop
neo4j-admin database dump neo4j  --to-path="$B"
neo4j-admin database dump system --to-path="$B"
neo4j-admin database load system --from-path="$B" --overwrite-destination=true    # restore
neo4j-admin database load neo4j  --from-path="$B" --overwrite-destination=true
neo4j start
```
**After 10 s without saves** (not for Graphiti): stop saving, wait 10 s after the last answer, then the `rsync -a` lines of
"Stopped" without quitting.

The trials ran these commands on per-trial paths (the records hold each one); Neo4j was stopped by a signal to
`neo4j console`, not by `neo4j stop`; the default paths above were not tried.

## Wrong verdicts in the first batches
Batches `timing`, `claim1`, `claim2`: `counted_listed` and the verdicts `partial`/`whole` are **wrong** (log lines were paired
by save number, and two writers number from 0). `counted`, `empty` and `refused` hold. The correction line is in the records;
`claim1b` and `claim2b` replace them.

## Batches, timings, what did not run, doubts
Records: `probe-one-moment`, `claim1b`, `claim2b`, `pace10`, `pace60`, `safe` (first trial of each way), `safe3`,
`restore-into-empty-database`, `slow` (12), `slow2` (short interval rerun with the database's own status, quiet arms).
The code changed between batches; each batch is its own commit.

Measured: probe 2 min; claim1b and claim2b 6 min; 10 s pace 5 min (40 copies), one a minute 8 min (20); fill of 2000 facts
17 s (Mem0), 92 s (Hindsight), 316 s (Graphiti), 362 s (Basic Memory); safe ways, 3 trials each: Mem0 2 min, Basic Memory
7 min, Hindsight 16 min, Graphiti 14 min; one slow-copy trial 1.5-3 min.

**Did not run:** Linux (part B) and Graphiti's `tar` commands (part C): not this task. A real one-moment snapshot of a volume.
Graphiti one a minute; 10 s pace with the default interval. Search and a new save on the unreadable Neo4j copies.
**Doubts:** one Mac, stores of 2000 facts, 3-4 trials a safe way: rare failures would not show. The clone arm and the SQLite
`.backup` of two files are not one instant. The slow speeds and checkpoint times are ours; counts say what can happen, not how often.
Kept copies (in the worker's `lab/backup-ind/kept/`, not in Git): one of each kind of damage and those against expectation.

## Compared with rounds one to four (opened only after the first commit)
Read: `BACKUP.md`, `RESULTS-sqlite.md`, the `rsync` records of `mem0.jsonl`.
- **Claim 1, same end, different message.** Round one: openrsync warns `hash does not match, will not redo` for the changing database, exit 1 (3 of 3).
  Here: `unexpected end of file`, no hash warning, exit 1 in the 9 empty copies of 10. Both: no `storage.sqlite`, Mem0 opens empty.
  RESULTS already says the tool told; the conclusion table in `BACKUP.md` says "empty or damaged in silence" without the exit code.
- **Claim 2, damage:** round two 3 of 3 damaged (2 refused), round three 8 of 9 refused; here 15 of 30 (14 refused). Different writer; rate not compared further.
- **Claim 2, delete:** rounds two to four had one opening copy with 85 rows missing from the id index (on it `delete()` came undone 3 of 3).
  None of 30 copies here gave such a store. Their claim rests on that one copy; this repeat neither confirms nor contradicts what `delete()` does on it.
- Round one's writer and counting were not compared line by line.
