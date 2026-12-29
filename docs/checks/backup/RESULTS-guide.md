# Does the backup page work as typed? First looks, December 28, 2026

`docs/BACKUP-GUIDE.md` (287 words) was run with its command blocks typed line by line into an interactive `zsh -f` and `bash --norc`,
a fresh HOME per trial, under `sandbox-exec`. Harness: `scripts/backup_guide_test.py`. Every command, exit code and output: `guide.jsonl`.
49 facts and the marker, Count, copy, 5 more facts, original lost, restore, Count, search and listing, one new save.

## Answer
The copy and restore **commands** gave the memory back in every main trial: count as written down, 49 of 49, marker found in search, 0 of 5
later facts, new save accepted. The **page** did not work as typed: in zsh the comment lines are errors, and Hindsight's Count never runs.

| System | zsh (macOS default) | bash |
|---|---|---|
| Mem0 2.2.1 | 2 of 2 restored; `# Count`, `# Restore` answer `zsh: command not found: #` | 1 of 1 as typed |
| Basic Memory 1.1.0 | 2 of 2 restored; the same comment errors | 1 of 1 as typed |
| Hindsight 1.4.1 | 2 of 2 restored; **fails at `# Count (your bank's name for BANK)`**: the apostrophe opens a quote, `curl` is swallowed, the shell waits | 1 of 1 restored; Count after a new save was stale (50, not 51) |
| Graphiti 1.0.1, Neo4j 5.26.0 | 2 of 2 restored; comment errors; **Count right after restore: `Connection refused`** | 1 of 1 restored; the same refusal, right on retry |

Hindsight: the default database `pg0` (no `HINDSIGHT_API_DATABASE_URL`) kept its data under the trial HOME. Restore worked (a) after
`~/.pg0/instances` was moved away, 3 of 3, and (b) into a new, empty database (`pg0://guide-empty`), 1 of 1.

## Ways the page fails a reader
One trial each unless said.

| What the reader does | Seen |
|---|---|
| Restores over the existing store, 5 newer facts in it | Mem0, Hindsight, Graphiti: 50, newer facts gone. **Basic Memory: 55, all 5 back** (`rsync` removes no file) |
| Copies again into the same `~/memory-backup` after deleting 10 notes (Basic Memory) | count written down 40, after restore **50; 10 of 10 deleted notes back** |
| Has a second Basic Memory project outside `~/basic-memory` | **0 of 10** of its notes back; Count before the copy (11) does not show they are missing |
| Restores days later in a new terminal (`B`, `Q`, `gr`, `db` gone) | nothing restored. Mem0, Basic Memory: `rsync` error (Basic Memory leaves an empty `~/basic-memory`); Hindsight: `File not found: /hindsight.zip`; Graphiti: `command not found: gr` |
| Graphiti folder is not named `docker`, at copy time | `db dump` fails: `Database does not exist`. An empty volume is created |
| The same at restore time | **`db load` succeeds into a volume Neo4j does not use; exit 0, nothing changes** (55 counted, not 50) |
| Pastes a whole block, Hindsight | zsh: everything after the comment is swallowed. bash: `restore --yes` runs at once, right after the backup |
| Pastes a whole block, Graphiti (both shells) | `gr exec` reads the following pasted lines; the restore lines do not run, `Connection refused` |
| Pastes a whole block, Mem0 or Basic Memory | copy, count and restore run in one go; no harm seen |
| Runs Hindsight Count within a minute of saving | 4 after 4 more saves (8 stored); 8 after 62 s. The statistics are cached for 60 s |
| Believes Count counts facts | Graphiti: one message with 3 facts adds **1** (the graph has 3 facts). Basic Memory counts note files. Hindsight counts memory units |

Not run, from reading the line only: in a terminal where `B` is set but `Q` is not, `rsync -a "$B/qdrant/" "$Q/"` writes to `/`,
and the copy line `rsync -a "$Q/" …` copies the whole disk.

## Count: does it change or lock anything
Mem0 and Basic Memory, program quit: no file changed (sha256 before and after). Both Counts answered while the program was up and idle;
a Count during a save was not tried. Hindsight's Count needs the server running (`curl` exit 7, no output, when stopped). A misspelled bank
answers `Bank 'guidebnak' not found` with exit 0 and creates none. Graphiti's `db dump` with the database running refuses: `The database is in use`.

## The page, sentence by sentence (only what differs)
| Sentence | Seen |
|---|---|
| "If a command reports an error, the copy is bad." | In zsh the comment lines report errors and the copy is good |
| "Quit every program that uses the memory." | Hindsight's Count needs the server; its backup runs with it |
| "move the old folder away" | Which one: Basic Memory has two, and needs both moved. Hindsight and Neo4j need none |
| "Count again, then ask for the blue kettle." | Graphiti needs a wait after `gr start`. A real model may make no fact of the kettle sentence, and Graphiti's search returns facts: not tested |
| "then test the copy" | The only test given is a restore over the live store, which drops everything newer |
| "`Q` is the `path` in your config." | Nothing says to set it again in the restore terminal |
| "Graphiti with Neo4j (its Docker Compose file)" | Does not say to stand in its folder, or that the volume name depends on the folder name |

## Proposed text
`guide-proposed.md`, 289 words by `wc -w`. The smallest changes that answer the above:
1. No comment lines in code; each block is copy, count or restore, with the label as text (fixes zsh, the apostrophe and most of the paste cases).
2. "New terminal? Rerun this and `Q=`/`gr`/`db`."
3. Mem0: `"${Q:?}/"` in both `rsync` lines, so an unset `Q` stops the command.
4. "New number per copy": `~/memory-backup-1`, so an old copy is never merged.
5. Basic Memory: "Other projects are not copied. Move both folders away before restoring, or deleted notes return."
6. Graphiti: work in the compose file's folder, fix the volume name if the folder is not `docker`, retry Count after a start.
7. Hindsight: Count "may lag a minute". Count of Graphiti is labelled "messages", of Basic Memory "notes".

The rest of the edits there only shorten sentences to stay under 300 words. Mem0's "move both away" is a precaution: restoring over it was right here.
One more sentence I would add to step 4, not in the tested file: "Restoring drops newer facts." (4 words).

**The proposed text was run:** 8 of 8 main trials (4 systems, both shells) restored as typed, the only error being Graphiti's first Count
(right on retry, as the text says). In a new terminal the Mem0 restore stops with `Q: parameter not set`, zsh and bash, 1 of 1 each.
Its whole-block paste, restore over an existing store and the second-project case were not rerun.

## Substitutions and what this does not cover
- `Q=/tmp/qdrant` -> a folder of the trial. `BANK` -> `guidebank`. Port 8888 unchanged. `hindsight-admin` found through PATH.
- Graphiti: volume and compose project `memlab-guide`; a copy of the compose file with **only the neo4j service**, other host ports, 4 GB / 2 CPUs,
  nothing pulled; `DOCKER_HOST` set. So the `graphiti-mcp` container and whether `gr stop` / `gr start` handle it were not run. Graphiti ran from
  the shared install with a scripted model; the marker got one extra sentence the script turns into a fact.
- Mem0 as a library with `add(infer=False)`; Hindsight with no LLM (chunks) from the pip install, not Docker, `hindsight-embed` or an outside
  PostgreSQL. A reader whose server takes its database from a `.env` must give `hindsight-admin` the same: not tried.
- No real model, no saving during a copy (that is `docs/BACKUP.md`), about 50 facts.
- Two faults of the test itself, both in `guide.jsonl` as `trial broke` and fixed: the sandbox blocked `/bin/ps` (pg0 then thought its server
  stopped), and a wrong tool name for adding a second project.
- Containers and volumes `memlab-guide*` removed; none left.
