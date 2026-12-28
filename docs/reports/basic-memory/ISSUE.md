**Title:** [BUG] Notes stay without embeddings after the stdio server gets SIGTERM/SIGKILL soon after `bm_write`; restart does not reliably repair them

## Bug Description
`bm_write` answers before the embedding exists (by design, #763). If the server is then signalled, the text is safe but the note can stay without a vector, also after a restart.

## Steps To Reproduce
Scripts below (temporary HOME and config, no LLM).
1. `basic_memory_missing_embedding.py --python VENV/bin/python --stop sigkill`
2. `basic_memory_sdk_client.py --python VENV/bin/python --notes 100 --parallel`

## Expected Behavior
A later start embeds the note. `doctor` says: "A running Basic Memory server finishes this on its own."

## Actual Behavior
One note, signal right after the answer, restart, 30 s. Trials without a vector (a race; rates vary):

| stop | 1.1.0 | main `c5cfec62` |
|---|---|---|
| SIGKILL | 14/15 | 3/10 |
| SIGTERM | 7/15 | 4/10 |
| stdin closed | 0/5 | 0/3 |

The restart repaired none. Default search finds these notes by their own words, not by a paraphrase.

Official Python SDK client (closes stdin, SIGTERM after 2 s), 100 concurrent writes, 3 trials each: 34-37 notes lack vectors at exit on 1.1.0, 65-75 on main; 60 s after a restart, 2-37 and 45-74. Sequential writes on 1.1.0: nothing lost.

## Environment
- macOS 26.7 arm64, Python 3.12.14, SQLite, FastEmbed
- Basic Memory 1.1.0, main `c5cfec62` (includes #2453)

## Additional Context
`basic-memory reindex --embeddings` repairs it. Related: #2417 (different cause), #1605. Not tested: Linux, real hosts.

## Possible Solution
At startup, also queue notes without ready vectors and without a `vector_sync_deferred_at` marker.
