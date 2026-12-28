# The two bug reports

| Folder | Report | Filed |
|---|---|---|
| `basic-memory/` | [basicmachines-co/basic-memory#2464](https://github.com/basicmachines-co/basic-memory/issues/2464) | December 27, 2026 |
| `graphiti/` | [getzep/graphiti#2397](https://github.com/getzep/graphiti/issues/2397) | December 27, 2026 |

**Correction, December 28, 2026:** in the Basic Memory report the sentence "The restart repaired none" holds for its trials (one note in an empty store), not in general. In 102 more
trials a restart repaired 18 of 44 notes that had no usable embedding; it depends on what the stop left in the database.

`BODY.md` is the text as sent, `ISSUE.md` the same without the folded-in scripts. `logs/` has the output of every trial, also the odd ones.
The checks behind them: `docs/checks/basic-memory-embedding.md`, `docs/checks/graphiti-duplicate-and-contradicted.md`.

How much they matter. Basic Memory: the text of a note was never lost, and a client that saves notes one after another and leaves normally loses nothing; the case needs a
server stopped right after "saved". Graphiti: it needs both facts between the same two entities and a wrong answer of the model; how often real models give it was
not measured.
