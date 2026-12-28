# basic-memory 1.1.0: a note without an embedding after a stop (independent check, Dec 25 2026)

Script: `scripts/check_embedding_after_kill.py` (own stdio client, one store per trial, dry run plus
`sandbox-exec` denying Basic Memory's default folders). Each step ran under the run lock. The task was to show
that the claim is wrong or caused by the test setup.

## Verdicts
1. Kill right after `bm_write` answered: **stands**. The setup is not the cause as far as tested: the same
   setup loses nothing when stdin is closed. The window is short (tens of ms after the answer here).
2. Two servers without a kill: **not as stated**. The `UNIQUE constraint` error is real (1 of 5 two-server
   runs, and 2 of 3 single-server controls with a burst of 10 notes), so two servers are not needed. It left
   "pending" until a restart; no note ended without vectors. Upstream issue #2417 (open) describes it.

## Stops (trials with a note lacking a vector / trials; in brackets notes)
"Restart" is after a new server ran 60 s. Scenarios: `one-cold` one note in a fresh server; `one-warm` one note
after three embedded ones; `burst` ten notes (several sentences); `short` ten one-sentence notes.

| stop | scenario | at death | after restart |
|---|---|---|---|
| close stdin | one-cold | 0/5 (0/5) | 0/5 (0/5) |
| close stdin | one-warm | 0/3 (0/12) | 0/3 (0/12) |
| close stdin | burst | 0/3 (0/30) | 0/3 (0/30) |
| SIGTERM | one-cold | 4/5 (4/5) | 4/5 (4/5) |
| SIGTERM | one-warm | 3/3 (3/12) | 0/3 (0/12) |
| SIGTERM | burst | 3/3 (5/30) | 1/3 (2/30) |
| SIGKILL 0 ms | one-cold | 3/3 (3/3) | 3/3 (3/3) |
| SIGKILL 0 ms | one-warm | 3/3 (3/12) | 0/3 (0/12) |
| SIGKILL 0 ms | burst | 3/3 (6/30) | 1/3 (2/30) |
| SIGKILL 0 ms | short | 3/3 (6/30) | 2/3 (3/30) |
| SIGKILL 20 ms | one-cold | 0/3 | 0/3 |
| SIGKILL 20 ms | one-warm | 3/3 (3/12) | 2/3 (2/12) |
| SIGKILL 100 ms | one-cold, one-warm, short | 0/9 | 0/9 |
| SIGKILL 100 ms | burst | 1/3 (1/30) | 1/3 (1/30) |
| SIGKILL 1000 ms | one-cold, one-warm, short | 0/9 | 0/9 |

The signal is sent without any process listing before it. Measured delay from reading the answer to the
signal: 0.0-0.2 ms at "0", 21-30 ms at "20", 100-110 ms at "100", 1003-1010 ms at "1000".
Why the first restart repairs some cases and not others was not established here. Corrected December 28, 2026: it depends on what the stop left in
the database, and also occurs in a store that is not empty (102 more trials; 44 notes were left without a usable embedding, a restart repaired 18).

Control (10 notes, idle, close, start): 3/3 had all 10 embedded. In 2 of 3, `status --wait --timeout 120`
still said `pending` before the close (deferred marker after the `UNIQUE` error); the restart cleared it.

## Search (top 3), all notes of the control, stop and kill trials
| note | default, own words | default, paraphrase | vector, own words | vector, paraphrase |
|---|---|---|---|---|
| with vector | 317/317 | 317/317 | 317/317 | 317/317 |
| without | 17/17 | 0/17 | 0/17 | 0/17 |

## Repair of a note left by SIGKILL on a cold server
Not repaired: restarts 1-3; 5 minutes of a running server; writing another note; touching the file;
`basic-memory doctor`; `reindex --search`; `reindex --search --full`.
Repaired: editing the file (server running, or before a start); `bm_write` with `overwrite=true`;
`basic-memory reindex --embeddings` (also while a server runs); `basic-memory reindex`; `reindex --full`.
`basic-memory project index main` also repairs it, and it is what `doctor` prints as the fix.

## Two servers in turns (10+10 notes)
Two servers: `UNIQUE` error in 1 of 5 runs; 0 of 5 ended without vectors or pending after restart.
One server, 20 notes: 0 of 3 errors.

## What is promised
- `services/project_doctor.py:96-97`: "Indexing is still catching up (pending: ...). A running Basic Memory
  server finishes this on its own." Not true for the killed case.
- `docs/DOCTOR.md:31-32`: "Search rows, embeddings and note saves are derived state that catches up in the
  background".
- `index/note_content_materialization.py:930-931`: "the next write or a reindex re-embeds the note".
  Writing another note did not.
- `docs/semantic-search.md:801-802`: "the pending row is not searchable and the next sync safely retries".
- `indexing/embedding_index_planning.py:137-141`: a later pass resumes entities marked
  `vector_sync_deferred_at`; "an unchanged note produces no file-index target and would otherwise stay
  partly embedded forever (#1605)". A killed process writes no marker.
- `mcp/server.py:217-223`: shutdown drains pending writes and embeddings. It ran on closed stdin; there is
  no SIGTERM handling in the MCP server, and the process died with signal 15.
- The MCP specification (lifecycle, stdio) has a client close stdin first, then SIGTERM, then SIGKILL.
- `status --wait` exits 0 on timeout (`cli/commands/status.py:132-139`); read `readiness.phase`.

## Upstream issues (public API search, read only)
#2417 open (concurrent syncs, `UNIQUE`, pending until restart); #1605 closed, fixed by #1700 (resume of
marked entities at the next index pass); #1016 closed (watcher writes, another path). No issue found about an
embedding lost on SIGKILL or SIGTERM.

**December 27:** main `c5cfec62` has the fix of #2417 (#2453, `BEGIN IMMEDIATE` before the manifest is read again) and still loses the vector:
SIGKILL 3/10, SIGTERM 4/10, stdin closed 0/3. The next index pass still lists only entities with `vector_sync_deferred_at`
(`embedding_index_planning.py`, `list_deferred_embedding_targets`), although `ENTITY_EMBEDDING_NOT_CURRENT_PREDICATE` in `models/knowledge.py`
is meant to describe every note without a current embedding (read in the code, not tried). Also near: #763, closed as intended (the early answer).

## Not covered
Delays 50 and 300 ms; 5 repeats outside one-cold close/SIGTERM; a run without `sandbox-exec`; other
embedding models, Postgres, HTTP transport; how real MCP clients stop servers.

## Run
    python3 ONE_RUN_PY python3.12 scripts/check_embedding_after_kill.py --install VENV \
      --cache FASTEMBED_CACHE --out lab/NEW graceful --scenarios one-cold --reps 3
