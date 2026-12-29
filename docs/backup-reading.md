# Copying a running memory store: what is documented and known (read December 28, 2026)

Marks: **[code]** read in installed code or run folders, **[docs]** read in documentation, **[inferred]** not verified.
Nothing was run except read-only queries on old run files. Versions: basic-memory 1.1.0, mem0ai 2.2.1 (qdrant-client local), hindsight 1.4.1 (pg0-embedded 0.18.1, PostgreSQL 18.7.0), graphiti-core 1.0.1 + Neo4j Community 5.26.35, server-memory 2.2.4.
Short paths: `BM/` = `lab/systems/basic-memory/lib/python3.12/site-packages/basic_memory/`; `M0/`, `HS/` = the same for `lab/systems/mem0` (site-packages root) and `lab/systems/hindsight/.../hindsight_api/`; `MCP/` = `lab/systems/mcp-memory/node_modules/@modelcontextprotocol/server-memory/`.

## Generic database documentation (applies below)

- SQLite [docs], https://www.sqlite.org/howtocorrupt.html §1.2: "The backup copy then might contain some old and some new content, and thus be corrupt." Safe on a live database: `sqlite3_rsync`, `VACUUM INTO`, the backup API (https://www.sqlite.org/backup.html). A plain copy is safe "as long as there are no transactions in progress"; the `-journal` / `-wal` file must be copied with the database (§1.2-1.4).
- PostgreSQL 18 [docs], https://www.postgresql.org/docs/18/backup-file.html: "The database server must be shut down in order to get a usable backup." Exception: an atomic "consistent snapshot" of the volume, including WAL; on start it "will replay the WAL log". https://www.postgresql.org/docs/18/app-pgdump.html: pg_dump "makes consistent exports even if the database is being used concurrently".
- Neo4j 5 [docs], https://neo4j.com/docs/operations-manual/5/backup-restore/planning/: "File system copy-and-paste of databases is not supported and may result in unwanted behavior, such as corrupt stores."

## Basic Memory 1.1.0

**Files** [code, run folders]
| File | Holds | Source or derived |
|---|---|---|
| `data/notes/**/*.md` | the notes | documented source of truth |
| `data/config/memory.db` (+ `-wal`, `-shm` while open) | entities, `note_content` (accepted note text and versions), relations, FTS5 index, sqlite-vec embeddings, projects, pending moves and writes | index is rebuildable; `note_content` rows not yet written to a file exist only here |
| `data/config/config.json` | projects with **absolute** paths, settings | source |
| `watch-status.json`, `.bmignore`, `basic-memory.log` | status, ignore list, log | not memory |

The embedding model cache is outside the store. SQLite: `journal_mode=WAL` (`BM/db.py:230`; header of a run's file confirms), `synchronous=NORMAL` (`BM/db.py:237-238`, `config_models.py:523`), `wal_autocheckpoint=1000`.

**What it says**
- [docs] `lab/src/basic-memory/README.md:167` "Cross-device sync | Built in | Manual (Git, Syncthing, etc.)"; `:172` "Snapshots & backups | Built in | Roll your own" (local column).
- [docs] `BM/man/bm.1`: "~/.basic-memory/memory.db — SQLite index (derived; safe to rebuild with bm reindex)." Code comment `config_models.py:519`: "The index DB is a cache rebuildable from the markdown files (the source of truth)".
- Issue #2130 text says the opposite for note history: "A note has one authoritative history: accepted versions in the database ... Storage is a projection of it".
- Copying `memory.db` while running, iCloud, Dropbox: no words found (README, `docs/`, `man/`, grep for backup, restore, iCloud, Dropbox, Syncthing). docs.basicmemory.com not re-read today (PROMISES.md:105: no backup promise for local installs).

**Good way**: no documented local backup command [code/docs]. Database's own: `/usr/bin/sqlite3 data/config/memory.db ".backup '<dest>/memory.db'"` (CLI 3.51.0 on this Mac; with the sqlite-vec tables this is [inferred], untested), then copy the notes and `config.json`. SQLite and the Markdown folder cannot be snapshotted together this way [inferred].

**Rebuild** [code, `BM/cli/commands/db.py`]
- `bm reindex` (`:329`): "Rebuild search indexes and/or vector embeddings without dropping the database." `--search`, `--embeddings`, `--full`, `--project NAME`. A plain run skips unchanged notes (`docs/DOCTOR.md`).
- `bm reset --reindex` (`:196`): deletes `memory.db`, `-shm`, `-wal`, migrates an empty one, indexes the Markdown files. Refuses while `basic-memory mcp` processes run (`:105`).
- `bm doctor` checks; `bm reindex --search --full --project NAME` is its documented fix for search rows.

**At opening** [code]
- No `integrity_check` or `quick_check` (grep found none). A failing migration or database error is raised, not repaired (`BM/db.py:540-620`, `services/initialization.py` `initialize_database`).
- Missing `memory.db`: created by migrations, then the MCP server's startup index reads the Markdown files (`services/initialization.py`, `initialize_file_indexing`). Silent.
- Before indexing, recovery runs from database state: re-writes files for rows in `writing/pending/failed` (`index/note_content_materialization.py:243`), and deletes move sources left pending, checksum-guarded (`:359`). So a restored, older database can write or delete files; a differing file is reported as `external_change_detected`, not overwritten (`:453`, `:843`).
- File unchanged = same size and mtime (±10 ms) as the row: stored checksum reused, content not read (`index/local_project.py:119-123, 413-437`). A different content with equal size and mtime goes unnoticed [inferred from code].
- Indexed paths with no file are treated as deleted (`indexing/change_planning.py`, `change_detector.py:178-193`): database newer than notes drops entries [inferred].
- Restore elsewhere: absolute project paths in `config.json` and the database [code, run file].

## Mem0 2.2.1 (library, local Qdrant)

**Files** [code, run folders]
| File | Holds | Role |
|---|---|---|
| `data/qdrant/collection/mem0/storage.sqlite` | one table `points`: pickled vectors and payload, including the memory text | the only source of memories |
| `data/qdrant/meta.json` | collection list and settings | needed to open the collection |
| `data/qdrant/.lock` | OS file lock holder | empty of data |
| `data/history.db` | tables `history`, `messages` | change log; not used to rebuild |
| `data/mem0/config.json` | user id and settings | not memory |

Search indexes are built in memory from `points` at load (`M0/qdrant_client/local/qdrant_local.py:125`). Both SQLite files are in rollback-journal mode, not WAL (header bytes of run files), so a `-journal` file exists during a write. Neither code sets `journal_mode` or `synchronous` (`M0/mem0/memory/storage.py:12-18`, `qdrant_client/local/persistence.py`): SQLite's default applies, normally FULL [inferred]. `meta.json` is replaced through `meta.json.tmp` (`qdrant_local.py:216-220`).

**What it says**: no words found for backup, restore, sync folders or another computer for the SDK with local Qdrant (grep of `lab/src/mem0/docs`, `README.md`, `mem0/`). Backup steps exist only for the self-hosted pgvector server: `docs/migration/server-pgvector-upgrade.mdx:45-51` "Back Up Your Data" ... `pg_dumpall`.

**Good way**: none documented. Database's own, per file: `/usr/bin/sqlite3 data/qdrant/collection/mem0/storage.sqlite ".backup '<dest>/storage.sqlite'"`, the same for `history.db`, plus a copy of `meta.json`. The two databases are not saved at one instant.

**Rebuild**: no documented command (grep of docs and `memory/main.py` for rebuild/reindex). `Memory.reset()` deletes; it does not rebuild.

**At opening** [code]
- Missing `meta.json`: silently written as empty (`qdrant_local.py:131-134`); Mem0 then creates the collection (`M0/mem0/vector_stores/qdrant.py:91, 128`) over the same folder, and an existing `storage.sqlite` would be loaded again [inferred].
- Missing `storage.sqlite`: silently created empty (`persistence.py`, `CREATE TABLE IF NOT EXISTS points`). Missing `history.db`: silently created (`storage.py:12-18`).
- Damaged `meta.json`: `json.load` raises (`qdrant_local.py:136-137`). Damaged pickled point: `UnpicklingError` raised (`persistence.py`, `load`). Damaged SQLite: the SQLite error propagates [inferred].
- No check that history and vectors agree. A copied `.lock` file holds no OS lock [inferred].

## Hindsight 1.4.1 (embedded pg0)

**Files** [code, run folders]
- `data/pg/`: the whole PostgreSQL cluster (`base/`, `global/`, `pg_wal/`, `pg_xact/`, ..., `postmaster.pid`, `postmaster.opts`, conf files, `log/`). Tables are the source; indexes and embeddings live in the same cluster.
- `home/.pg0/instances/hindsight/instance.json`: port, user, password, database, **absolute** `data_dir`. `home/.pg0/installation/18.7.0/`: the PostgreSQL programs.
- Not SQLite. pg0 starts PostgreSQL with `-F`, so `fsync=off` (run `postmaster.opts`); `synchronous_commit`, `full_page_writes` on (`docs/adapters/hindsight.md`).

**What it says** [docs, `lab/src/hindsight/hindsight-docs/docs/developer/`]
- `admin-cli.md:290` "Create a backup of all Hindsight data to a zip file." `:329` "Backups are created within a database transaction with `REPEATABLE READ` isolation". `:336` restore "deletes all existing data in the target schema".
- `storage.md`: "Single backup and restore strategy".
- Copying the data folder, sync folders, iCloud: no words found (developer docs, README, `docker/`).

**Good way** (server running) [code `HS/admin/cli.py:379-448, 542`; not run]
- `HINDSIGHT_API_DATABASE_URL='pg0://hindsight:<port>?data_dir=<run>/data/pg' HOME=<run>/home lab/systems/hindsight/bin/hindsight-admin backup <dest>.zip`, then `... hindsight-admin restore <dest>.zip --yes`. It starts pg0 itself if needed. Zip holds the listed core tables (`BACKUP_TABLES`, `:69`), binary COPY.
- Or `pg_dump -h 127.0.0.1 -p <port> -U hindsight -Fc -f <dest>.dump hindsight` (password from `instance.json`, via the environment). `pg_dump`, `pg_basebackup` are not on PATH; they are unpacked into `<run>/home/.pg0/installation/18.7.0/bin/` (seen in kept runs).

**Rebuild** [docs]: `hindsight-admin repair-bank --all` (vector index coverage, orphan observations; "after a restore, an upgrade", `configuration.mdx:247`); `reembed` (`admin-cli.md:180`); `export-bank` / `import-bank` (re-embeds on another instance, `:493-556`).

**At opening** [code]
- A new pg0 instance (nothing known under this `HOME`) is created and only warned about: "Created a NEW, EMPTY embedded PostgreSQL instance" (`HS/pg0.py`, issue #6485). Whether a present `data_dir` without `instance.json` counts as new: not verified.
- Start failures retry 5 times, then `RuntimeError` (`HS/pg0.py`). The pg0 binary holds the message "Removing stale postmaster.pid (server no longer running)". PostgreSQL does crash recovery from WAL.
- Migrations run at start (`HS/engine/memory_engine.py:6923`). No integrity check found (grep for `PG_VERSION`, integrity in `HS/`). The Docker script only warns on a missing `PG_VERSION` (`docker/standalone/start-all.sh`).

## Graphiti 1.0.1 on Neo4j Community 5.26

**Files** [code, run folders]
- `data/neo4j/data/databases/{neo4j,system}/neostore*` and `schema/index/` (graph, properties with embeddings, indexes); `store_lock`, `database_lock`; `data/neo4j/data/server_id`.
- `data/neo4j/transactions/{neo4j,system}/neostore.transaction.db.0`, `checkpoint.0`: transaction logs, a separate tree that recovery needs.
- `neo4j/conf/neo4j.conf` has **absolute** directory paths. Graphiti keeps no local files of its own. No SQLite.

**What it says**
- Graphiti [docs]: only `lab/src/graphiti/MIGRATION.md:80` "Before you run the query, make a backup of the database." No method, nothing on copying (README, MIGRATION.md, mcp_server docs).
- Neo4j [docs]: the file-copy sentence above. Transaction logs page: "Manually deleting transaction log files is not supported."

**Good way** [docs https://neo4j.com/docs/operations-manual/5/backup-restore/offline-backup/]: "On Community Edition, the command can be run only on an offline Neo4j DBMS." So the server **must be stopped**. Online `backup` is Enterprise only.
- `NEO4J_CONF=<run>/neo4j/conf JAVA_HOME=lab/systems/graphiti/jre/Contents/Home lab/systems/graphiti/neo4j/bin/neo4j-admin database dump neo4j --to-path=<dest>` (repeat for `system` if wanted).
- Restore: `... neo4j-admin database load neo4j --from-path=<dest> --overwrite-destination=true` (.../restore-dump/). The binary is in the install; not run.

**Rebuild**: none from another source; the graph is the source. `build_indices_and_constraints()` creates missing indexes (`graphiti_core/driver/neo4j_driver.py`), and the driver also schedules it at construction (`:87-92`).

**At opening**: Graphiti does no integrity check; it creates indexes if absent, so an empty database is accepted silently [code]. Neo4j's own behaviour with a torn or mismatched copy (recovery, refusal to start the database): not read in its code, not verified.

## server-memory 2.2.4

**Files** [code, run folder]: `memory.jsonl` (the whole graph, only source); `memory.jsonl.lock`, `.lock.break`, `*.tmp`, `*.stale` can be present during or after a write (a killed run left `*.tmp` files). No index, no database.

**What it says**: no words found for backup, restore, cloud or sync folders (`MCP/README.md`). `README.md:310`: "The lock relies on exclusive file creation, which local filesystems provide; a network filesystem that does not honour it cannot be shared safely this way."

**Good way**: none documented; copy `memory.jsonl`. A save writes a temporary file and renames it over the target (`MCP/dist/index.js`, `saveGraph`: "readers see either the complete old file or the complete new one"), so a single read of that file gets one whole version [inferred]. **Rebuild**: none. Only a one-time `memory.json` to `memory.jsonl` rename (`index.js:42-80`).

**At opening** [code, `loadGraphWithUnreadable`, `emptyOrRethrow`]: missing file = empty graph, silently; bad or cut lines are skipped with "Skipping malformed line in memory file" on stderr and written back unchanged. A lock copied from another host is judged by age (30 s by mtime), not by process id (`isLockOwnerDead`, `judgeLock`).

## Known reports (GitHub)

Method: `gh api search/issues` per repository for backup, restore, corrupt, malformed, "disk image", WAL, iCloud, Dropbox, "another machine", migrate computer, copy, sync, plus a few extra queries; up to 12 hits per query by relevance. Titles screened; only the bodies below read, in part; comments and reviews were not read through. Search check: each repository returned a report already known from code or notes (BM #765 cited in `db.py`; Mem0 #8254 in PROMISES.md; Hindsight #6485 cited in `pg0.py` was fetched directly and `search` found #7209; servers #4614 by its words).

| Repo #number | State, created | One line | Our case (copy while running, open elsewhere)? |
|---|---|---|---|
| BM #1007 | closed 2026-06-20 | iCloud vault unreadable was taken as empty; index mass-deleted | partly: sync folder, not a copy |
| BM #2130 | open 2026-11-18 | external restore of a file cannot be told from a stale read | partly: restored notes |
| BM #765 | closed 2026-04-25 | stale FTS rows after reset with a live server | no |
| BM #1853 | closed 2026-10-24 | interrupted migration blocks every later start | partly: a copy taken mid-migration [inferred] |
| BM #2276 | closed 2026-12-10 | newer client migrates shared DB; old server dies | no |
| Mem0 #7549 | open 2026-10-06 | Claude Code plugin quarantines a healthy DB on transient errors | no (plugin, other store) |
| Mem0 #4892 | open 2026-04-19 | concurrent async writes corrupt the local Qdrant index | no |
| Mem0 #6958 | closed 2026-08-13 | PR: platform export is not a raw backup | no (hosted) |
| Hindsight #7585 | open 2026-12-16 | pg0 does not start after reboot: zero-byte `replorigin_checkpoint` | close kind (damaged data folder), not a copy |
| Hindsight #698 | closed 2026-03-26 | docker restart can lose all pg0 data | no |
| Hindsight #6485 | closed 2026-11-10 | silent fallback to a new empty pg0 | partly: restore with a missing setting |
| Hindsight #7391, #7393, #7209 | open, open, closed (2026-12) | older backup brings back corrected facts; dedupable backup output; backup memory use | about `hindsight-admin`, not file copy |
| Hindsight #4529 | closed 2026-09-19 | corrupted B-tree indexes on embedded pg0 (`-F`) | no |
| Graphiti #535, #1108 | closed 2025-05, open 2025-12 | backup suggestion; FalkorDB data location changed | no |
| servers #4614, #4797 | closed 2026-08, 2026-09 | non-atomic write; two processes lose writes (both addressed in 2.2.4 code) | no |
| servers #5644, #4957 | closed 2026-11, 2026-10 | symlinked memory file and saves | partly: files placed in sync folders by link |

No report found that describes our exact case in any of the five repositories, within the limits of the method above.

## Does the project itself warn? Second search, December 28, 2026 (issues, pull requests, comments, reviews; docs of the installed versions)
Eight to fifteen wordings a repository (backup, restore, corrupt, snapshot, rsync, "disk image malformed", tar, neo4j-admin, syncthing, dropbox ...); the near ones opened.

| | What the project says | A warning against copying the running store? | Who came nearest first |
|---|---|---|---|
| Mem0, local Qdrant folder | nothing for the local folder; the self-hosted server's guide gives `pg_dumpall`, stack running (`docs/migration/server-pgvector-upgrade.mdx:45-52`) | **none found**, neither in mem0 nor in qdrant-client | export and import asked for in PR #4460, March 2026, open |
| Basic Memory, local | "Snapshots & backups: Roll your own", sync "Manual (Git, Syncthing, etc.)" (`README.md:167,172`) | **none found** for `memory.db`; the notes are the source and the index can be rebuilt | |
| Hindsight | `hindsight-admin backup`, one consistent snapshot of all tables (`admin-cli.md`, "Consistency") | none found against copying the folder, but a good way is given | #7393 (JasonSwindle, December 9, 2026) ships its archives off-site |

The warning itself is old and belongs to the databases: SQLite ("How To Corrupt", 1.2), PostgreSQL ("must be shut down in order to get a usable backup"),
Neo4j 5 ("File system copy-and-paste of databases is not supported and may result in unwanted behavior, such as corrupt stores"; on Community Edition a dump only offline).
We are not the first to say it. New at most: what each memory system shows its user when it happens.
