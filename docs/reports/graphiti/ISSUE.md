**Title:** [Bug] New fact is not stored when dedupe marks the old one as duplicate and contradicted

**Affected component:** graphiti-core

## Bug description
I save "Dana Reyes works at Northwind Freight as a software engineer", then "... as a senior software engineer". Both facts join the same two entities. If the dedupe answer puts the old one in **both** `duplicate_facts` and `contradicted_facts`, the new fact is lost without a warning (only the episode keeps its text).

The prompt's own example says this sentence is contradiction only, though another line allows both for "an explicit incompatible change". I saw this with one small local model (Qwen3-8B, 4-bit), then reproduced it with a scripted answer.

## Minimal reproduction
`reproduce.py` below: control and bug case, no model.

## Expected behavior
README: "When information changes, old facts are invalidated — not deleted. Query what's true now". The old fact ends; the new one is stored.

## Actual behavior
`search()` returns only the old title, `invalid_at` empty, with both episodes as sources.

## Environment
graphiti-core 1.0.1 and main `6a2a9da`; Python 3.12.14, macOS arm64, uv pip, Neo4j Community 5.26.35; scripted OpenAI-compatible endpoint.

## Cause and possible fix
In `utils/maintenance/edge_operations.py` the duplicate replaces the new edge (lines 1127-1130) and stays in the contradiction list, so it is compared with itself (line 833). Changing line 1027 as follows fixed the script's case; 755 existing unit tests pass:

`duplicates=[related_edges[i] for i in duplicate_fact_ids if i not in contradicted_facts],`
