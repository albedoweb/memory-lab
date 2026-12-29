# Copy of a running store: Linux (first looks, December 28, 2026)

Rules and expectations: [BACKUP.md](../../BACKUP.md), "Fifth round", part B. Containers on an arm64 Mac (Docker 29.10.1),
4 GB and 2 CPUs, the store on the container's own disk. Scripted model and embedder; 3 trials an arm, not a counted series.
**Counted:** facts whose save was answered before the copy began. In all trials the original held every answered fact.

## B. Linux (`scripts/backup_linux.py`, image `scripts/backup_linux/Dockerfile`, records `linux.jsonl`, 85 trials)

Debian 13, Python 3.12.16, **rsync 3.5.0** (protocol 32), **cp (GNU coreutils) 9.7**, sqlite3 3.46.1, no network in the container.
Mem0 2.2.1 (qdrant-client 1.21.0), Basic Memory 1.1.0, hindsight-api-slim 1.4.1 (pg0-embedded 0.18.1, torch 2.16.0 CPU),
graphiti-core 1.0.1 with Neo4j Community 5.26.35 and Temurin 21.0.13.1. All four start on Linux.
Commands: `rsync -a STORE/ COPY/` and `cp -R STORE COPY` (Hindsight: then the same for pg0's `instance.json`).
**All copy commands of all 85 trials: exit 0, nothing on stderr** (`hindsight-admin` prints progress). `full`: one save after another.
`random` / `save`: one save every 10 s, the copy starts at a random moment / when a save is sent. A save was in flight during the
copy in every `full` and `save` trial and in no `random` one.

Whole = every counted fact in the listing and in the store, search finds its sample, a new save works.

| System | Tool | `full` | 10 s, `random` | 10 s, `save` |
|---|---|---|---|---|
| Mem0 | `rsync -a` | **refuses 3 of 4** (1: whole) | whole 3 | **refuses 2**, whole 1 |
| Mem0 | `cp -R` | whole 2, **refuses 1** | whole 3 | whole 3 |
| Basic Memory | `rsync -a` | whole 3 | whole 3 | whole 3 |
| Basic Memory | `cp -R` | whole 3 | whole 3 | whole 3 |
| Hindsight | `rsync -a` | whole 3 | whole 3 | whole 3 |
| Hindsight | `cp -R` | whole 3 | whole 3 | whole 3 |
| Graphiti | `rsync -a` | whole 3 | whole 3 | whole 3 |
| Graphiti | `cp -R` | whole 3 | whole 3 | whole 3 |

The fourth Mem0 `rsync` `full` trial is the timed trial (run alone; same settings), kept in the records.

**The four ways then called safe** (once each; the 10 s way was withdrawn later, see INDEPENDENT.md): documented backup, stopped first, `rsync -a` after 10 s without saves: whole, all four systems.
Clone of the folder: **not possible here** (the container's disk is overlayfs on ext4; `cp --reflink=always` answers
"Operation not supported"; LVM or Btrfs would need rights we did not take).

### What the systems said at opening
- **Mem0, every refusal (6):** `sqlite3.DatabaseError: database disk image is malformed` at start; nothing is served.
- **Mem0 and Basic Memory, whole copies:** nothing.
- **Hindsight:** every copy of a running store, also after 10 quiet seconds: PostgreSQL logs "was not properly shut down; automatic
  recovery in progress". Stopped and documented: not. Warnings that every start has are there too.
- **Graphiti:** `SHOW DATABASES` says online. Copies of a running store (also idle): `WARN ... Failed to open index:N. Requesting
  re-population` (seen in all but one `save` trial). Stopped and documented: only a network warning of the container.

### Differences to the Mac
| | Mac (openrsync, BSD `cp`) | Linux (GNU) |
|---|---|---|
| Mem0 `rsync` while saves go on | exit 1, database left out, opens **empty in silence** (6 of 6) | exit 0, **refuses** (5 of 7 with a save in flight at full pace or together with one); never empty |
| Mem0 `cp` | refuses 2 of 3; 1 opens silently with a damaged database | refuses 1 of 6 with a save in flight; no damaged copy that opened |
| Hindsight `rsync` | refused 2 of 3 | whole 9 of 9 |
| Basic Memory `rsync` | `-wal` left out, listing short at first 3 of 3 | whole, nothing short |
| Graphiti | whole in these arms | whole |

Against the expectation: "GNU rsync behaves as the Mac's or better": it never gave an empty store, but it copies the changing database
and the copy does not open; only the error is loud. "`cp -R` as on the Mac": fewer damaged copies here, and no silent one.
Why the two platforms differ for Hindsight was not checked.

**Limits.** Small stores, so copies are short: Graphiti 0.02-0.2 s and Basic Memory 0.04-0.2 s, with no save *answered* inside them
(by the round's rule "no overlap"; a save was in flight). Those rows are thin. Mem0 and Hindsight had saves inside. No checkpoint was
forced. No database checker was run on the part B copies, so "whole" says nothing about indexes. Container disk of a VM, not a server's.

### Safe ways as a Linux user would type them
`STORE` is the system's data folder, `COPY` an empty place. Restore to the original path with the same version.

```sh
# Mem0 and Basic Memory, documented (SQLite's backup): every *.db / *.sqlite, then the other files
sqlite3 -cmd '.timeout 30000' STORE/qdrant/collection/mem0/storage.sqlite ".backup 'COPY/qdrant/collection/mem0/storage.sqlite'"
sqlite3 -cmd '.timeout 30000' STORE/history.db ".backup 'COPY/history.db'"       # Basic Memory: config/memory.db
cp -p STORE/OTHER-FILE COPY/OTHER-FILE                                            # without -wal, -shm, -journal
# Hindsight, documented (HINDSIGHT_API_DATABASE_URL set as for the server)
hindsight-admin backup backup.zip
hindsight-admin restore backup.zip --yes          # into a new, started-once empty store, server stopped
# Graphiti / Neo4j Community, documented: stop the server first
neo4j stop
neo4j-admin database dump neo4j --to-path=COPY && neo4j-admin database dump system --to-path=COPY
neo4j-admin database load system --from-path=COPY --overwrite-destination=true   # restore, into an empty store
neo4j-admin database load neo4j --from-path=COPY --overwrite-destination=true
# any of the four: stop the program, then copy (corrected December 28: "or 10 s without saves" stood here; it is not safe for Neo4j, see INDEPENDENT.md)
rsync -a STORE/ COPY/
rsync -a ~/.pg0/instances/hindsight/instance.json COPY-instance.json             # Hindsight only
rsync -a COPY/ STORE/                                                             # restore, STORE empty
```

## Time Machine: snapshot or live files? (read only: nothing configured, nothing run that changes anything)

1. `man tmutil`, "local snapshot (or snapshot)": "An APFS snapshot of an APFS source volume included in the backup."
2. The same page calls a backup "A directory inside a machine directory or APFS backup volume snapshot".
3. It has no sentence saying that the files of a backup are read from a local snapshot.
4. Apple Support 102154, "About Time Machine local snapshots": "Time Machine saves one snapshot of your startup disc approximately
   every hour, and keeps it for 24 hours."
5. The same: "It keeps an additional snapshot of your last successful Time Machine backup until space is needed."
6. Mac User Guide, "About Time Machine local snapshots" (mh35933): "Time Machine makes copies, each hour, of files that have changed."
7. Neither support page says whether the backup on the backup disk is copied from a snapshot or from live files.
8. Apple's APFS Guide (archive), "Features", names snapshots and does not mention Time Machine.
9. So: **Apple does not say it** in what we read. Third parties say a snapshot is made at the start of a backup; not Apple, not checked.
10. Nothing here allows "Time Machine is a one-moment copy" on a page for users.

## Faults of our own setup, found and fixed before the counted runs
Each gave a start error at seeding (before any copy), 21 trials a system, removed from the records and run again: Neo4j does not
start when the host name does not resolve (`--network none`); Hindsight's `initdb` refuses the missing `en_US` locale (`LANG=C.UTF-8`);
the Basic Memory adapter clones its cache with the Mac's `cp -c`.

## Times (median of a trial, two at once)
Mem0 47 s, Hindsight 52 s, Graphiti 117 s, Basic Memory 250 s (seeding 210 s). Copies: see "Limits"; `neo4j-admin database dump` 5.8 s, `hindsight-admin backup` 2.2 s.

## Kept copies (not committed, under `lab/` of the worker's tree)
`lab/linux/kept/` (two Mem0 copies that refuse, with their originals).
