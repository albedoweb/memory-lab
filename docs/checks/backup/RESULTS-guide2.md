# The rewritten backup page, typed as written: December 28, 2026

The version of that afternoon (295 words, since changed, see `RESULTS-guide3.md`), typed line by line into `zsh -f` and
`bash --norc`: 50 trials, `scripts/backup_guide_test.py`, every command and output in `guide2.jsonl`.

## Answer
**The page gives the memory back when typed in order: 8 of 8** (4 systems, both shells): over the existing store, count as written down,
49 of 49, marker found, 0 of 5 later facts, new save accepted. **It still fails a reader in two ways: without `B`, the Mem0 and Basic
Memory restore moves the live memory away and puts nothing back; a second copy into the same folder replaces the first without a word**
(Mem0, Basic Memory, Hindsight).
## What failed or needs saying

| Case | Trials | Seen |
|---|---|---|
| Restore, new terminal, nothing set: Basic Memory | 2 of 2 | **both `mv` run, `rsync: /notes/` fails. No memory in its place** (empty `~/basic-memory`, no `~/.basic-memory`); all in the `-old` folders |
| Restore, `Q=` set again but not `B`: Mem0 | 2 of 2 | **the same**: empty `Q` folder, no `~/.mem0` |
| Retry after either, everything set | 4 of 4 | restores (50, 49 of 49). The second `mv` prints an error; the empty folder goes inside `-old` |
| Second copy, same folder: Basic Memory, 10 notes deleted | 2 of 2 | silent, exit 0; after restore **10 of 10 deleted notes are back** (55, written down 45) |
| Second copy, same folder: Mem0 | 2 of 2 | silent; the first copy is replaced (restore gives 55) |
| Second copy, same folder: Hindsight | 2 of 2 | zip replaced, normal output |
| Second copy, same folder: Graphiti | bash 1 (zsh: see Sleep) | said: `Archive already exists`, exit 1; then `gr start` succeeds. First copy kept: restore gives 50, newer 5 gone |
| Hindsight Count within a minute of saving or restoring | bash `copy2` | **50 printed with 55 stored**, before the copy and after the restore |
| Graphiti Count right after a start | several | `Connection refused`; right on retry, as the page says |
## What held
- Basic Memory over a used store: newer notes stay gone, 2 of 2. Restore twice in a row: 8 of 8 right (Mem0 and Basic Memory silently
  nest the second old folder inside `-old`; the first stays on top). Copy and Restore blocks pasted whole: 8 of 8 right.
- Mem0, new terminal with nothing set, or `B` set and `Q` not: `Q: parameter not set`, nothing moved, 4 of 4.
- Graphiti, new terminal: without `gr`/`db`, `command not found` (4 of 4); without `B`, `invalid spec: :/backup` (2 of 2). Store unchanged, 55.
- Graphiti, compose folder `memlab-guide2-myfolder`: restored, 2 of 2.
- Graphiti after `docker compose down`: `volumes-from specification cannot be an empty string`, `no container to start`; data unchanged,
  no new volume, 2 of 2. The page does not say to run `up -d` first.
## Smallest wording changes (298 words by `wc -w`; **not run**)
1. Restore: `test -d "${B:?}/qdrant" && mv "${Q:?}" "$Q-old" && mv ~/.mem0 ~/.mem0-old`; Basic Memory the same with `notes` and its two folders.
2. Set: `B=~/memory-backup-1` (no `mkdir`). Every copy line starts `mkdir "$B" && `, so a used folder stops the copy.
3. Hindsight: "Count (your BANK, after a minute):". Graphiti: "Restore (`gr up -d` after `down`):".
4. To stay under 300: title "Copy agent memory safely"; "can break. **Stop, copy, test.**"; "2. Count; note it."; "search "kettle"" for
   "ask for the kettle"; "New number per copy; new terminal, **Set** again:"; "Only projects in `~/basic-memory`."; "Copy, Count: leave
   running."; "## Graphiti (Neo4j)".
## Sleep
The Mac slept during the second batch (`pmset`: 14:46:06 to 16:06:23, with short wakes). Trial times are rebuilt from the run's start
(14:32:41) and each trial's awake seconds; the neo4j log times agree. The first batch (12:21 to 12:33) ran before any sleep.
- `graphiti:zsh:copy2` **spans the sleep: does not count until repeated** (it showed the same as bash).
## Substitutions, and what did not run
- Volume `docker_neo4j_data` -> `memlab-guide2_neo4j_data`, project `memlab-guide2`, other ports, only the neo4j service; every `docker run`
  got `--name memlab-guide2-admin --memory 4g --cpus 2 --pull never`. `Q` -> a trial folder; `BANK` -> `guidebank`.
- Not run: the proposed wording; repeats; `graphiti-mcp` beside the database; Docker on Linux; Hindsight in a new terminal; a real model;
  saving during a copy; one trial per mistake and shell. After the runs the harness got `-h localhost`, the kept report and a clock time per record.
- `memlab-guide2*` containers, volumes and trial folders removed.
