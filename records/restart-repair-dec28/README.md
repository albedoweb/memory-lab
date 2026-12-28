# Does a restart repair a Basic Memory note that was left without its embedding? 102 trials, December 28, 2026

Behind the edit and the comment in basic-memory issue #2464. Basic Memory 1.1.0 and main `c5cfec62`, macOS, one note per trial.

- `trials.jsonl`: one line per trial: how the server was stopped, what the database held at the stop (`at_death`) and 30 s after the next start
  (`after_restart_30s`), whether search finds the note, what `doctor` says.
- `table.txt`: written by `scripts/restart_repair_table.py`, which reads the copied databases again, not only these lines.
- `reindex-repairs.jsonl`: three trials of `scripts/reindex_repairs.py` for the sentence "`reindex --embeddings` repairs it": killed right after the
  confirmed save, still without a vector 30 s after a restart, repaired by the command, found by a paraphrase, 3 of 3 (1.1.0). Repeats of
  December 28; the output of the first check was not kept.
- `sdk-client-trials.txt`: ten more trials with the MCP Python SDK as the client, 100 parallel saves each.

**Do not count the fields `lost_at_death` and `repaired`.** They are our first, wrong count (33): they took a vector as usable while its chunk was still
`pending`, and search skips such a vector. A usable embedding needs `vectors` = 1 and every entry of `chunks` = `ready`. Counted so: 44 of 102 notes
had none at the stop, a restart repaired 18.

| Store | Trials | No usable embedding at the stop | Repaired by the restart |
|---|---|---|---|
| empty | 50 | 16 | 1 |
| three notes saved in the same server run | 28 | 28 | 17 |
| three notes saved in an earlier server run | 24 | 0 | 0 |

The stops were chosen to hit the short time before the embedding is written. These are counts, not rates of ordinary use.
The databases themselves (464 MB with all copies) are kept and not published.
Run one trial: `scripts/restart_repair.py` (its first lines say how).
