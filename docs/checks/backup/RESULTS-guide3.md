# The backup page, third test: December 28, 2026

`docs/BACKUP-GUIDE.md` (299 words, sha256 `f9706426c686b8c5`), its commands read from the page and typed line by line into `zsh -f` and `bash --norc`:
52 trials on one version of the page, `scripts/backup_guide_test.py` with `ROUND=guide3`, every command and output in `guide3.jsonl`.

**All 52 gave the reader their memory back, and no mistake we tried cost anything.** The second test had found two traps; both are closed.

| What the reader does | Trials | Seen |
|---|---|---|
| Copy, 5 more facts, restore over the used store | 8 of 8 | the number written down, 49 of 49 facts, the marker found, 0 of 5 later facts, a new save works |
| The live store is gone, then restore | 8 of 8 | the same |
| Restore twice in a row | 8 of 8 | the same |
| Copy and Restore blocks pasted at once | 8 of 8 | all facts, 0 of 5 later ones |
| Second copy with the same number | 8 of 8 | refused with an error, the first copy stays whole (before: replaced without a word) |
| Restore in a new terminal, nothing set, or without `B` (Mem0, Basic Memory) | 8 of 8 | an error, **nothing moved** (before: the live memory moved away, nothing put back); right after setting everything |
| The same for Graphiti, nothing set | 2 of 2 | `command not found`, store unchanged; right after setting everything |
| Graphiti: `gr down`, then `gr up -d` and restore | 2 of 2 | all facts |

Counts: 4 systems x 2 shells = 8; new terminal: Mem0 4, Basic Memory 4.

**Limits.** One trial per mistake and shell, 50 facts, one Mac, no Linux. Changed for the test: a separate home folder, the Mem0 folder, bank name, ports, project and
volume names, only the neo4j service of the compose file. Models scripted or not used. Not run: a missing `B` for Hindsight; a copy made while the agent saves (that is `../../BACKUP.md`).
Hindsight's Count lags after a save, the page says to wait a minute. The page was changed by the lead after the second test; this test was run by the lead with the other worker's harness.
