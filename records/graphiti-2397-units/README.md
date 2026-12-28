# "755 selected existing unit tests pass" (Graphiti issue #2397)

The log of the first run (December 25, 2026) was not kept, only its numbers. These are repeats from December 28: Graphiti main `6a2a9da`, Python 3.12.14,
openai 2.32.0, without (`*-main.txt`) and with (`*-changed.txt`) the one-line change in `change.diff`.

| Database of the tests | main | with the change |
|---|---|---|
| Relate, embedded | 755 passed, 2 skipped, 4 xfailed | the same |
| Neo4j | 755 passed, 2 skipped, 4 failed | the same 4 |

The numbers in the issue are those of Relate. On Neo4j four tests in `tests/test_add_triplet.py` fail, with and without the change;
the project marks these four as expected failures for Relate only.

Selection: `pytest -m "not integration" tests/utils/maintenance tests/ingestion tests/llm_client tests/prompts tests/test_add_triplet.py
tests/test_graphiti_mock.py tests/test_type_hierarchy_ingestion.py tests/test_episode_group_isolation.py`,
with `DISABLE_FALKORDB=1` and `DISABLE_NEO4J=1` (Relate) or `DISABLE_RELATE=1` (Neo4j).

"I saw this with Qwen3-8B": `records/contra-1`, the three Graphiti folders `*-fault-1`, file `proxy.jsonl.gz`: 13 answers of the model name the same
fact in `duplicate_facts` and in `contradicted_facts`.
