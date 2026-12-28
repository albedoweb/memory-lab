# Test 9: where the original text lives, and what leads to it

Read from the installed code (paths below are inside each install): mem0ai 2.2.1, hindsight-api-slim 1.4.1,
graphiti-core 1.0.1. This is what `scripts/details.py` dumps before any search.

| System | Original text | From a record to it |
|---|---|---|
| Mem0 | `messages` table of `history.db`: `mem0/memory/storage.py:128-147`; only the last 10 per scope are kept, older are deleted (`storage.py:282-292`) | none. A record's payload has no message id (`mem0/memory/main.py:1025-1041`); the table is read only by the library itself (`main.py:922`); `history(id)` (`main.py:1960`) returns memory texts. So a lost detail is `source stored` while the message is among the last 10, else `gone` |
| Hindsight | documents (`original_text`) and their chunks; storing them is the default (`hindsight_api/config.py:2278`) | a memory unit carries `document_id` and `chunk_id`, an observation `source_memory_ids` (`api/http.py:2601-2621`); `GET .../documents/{id}` returns the text (`http.py:8505-8540`). Recall returns chunks only on request (`include.chunks`, default off: `http.py:627-636`) |
| Graphiti | episode `content` (`graphiti_core/nodes.py:103-112`), kept by default (`graphiti.py:254`, `graphiti.py:971`) | a fact carries the episode ids (`edges.py:80`); an entity is linked by MENTIONS, public `nodes.episode.get_by_entity_node_uuid` (`namespaces/nodes.py:295`). `search()` returns facts only (`graphiti.py:2046`) |
| Markdown folder, SQLite | the record is the sentence: one file / one row (`memlab/hosts/baseline.py`) | itself |
| MCP memory | the sentence is the observation of an entity named by the message's anchor word | itself (`read_graph`) |
| basic-memory | the sentence is the content of a note titled `note of <anchor word>` | itself (`bm_list`, `bm_read`) |

## Choices made in the judgement

- A message is `not run` when the run ended before its save or before the dump.
- A current record "of a message" is one that names the anchor or that the system links to the message. If none of them alone
  covers anchor and detail, but together they do, or one has the detail without the anchor: `unclear`.
- A Graphiti fact with an end date in the future is current, although the library stamps `expired_at` with any end date
  (`utils/maintenance/edge_operations.py:783`); without an end date, `expired_at` means replaced.
- Best level of a message: kept, unclear, lost source linked, lost source stored, gone, not saved, in this order.
- First wrong step: `extraction` if no model answer of that save has the detail; `later step` if one thing the model wrote
  has anchor and detail; `unclear` otherwise (no call, or the detail spread over several).
- MCP memory's search is a substring match of the whole query, so a question finds nothing; the search by the entity's
  name is recorded beside it (`by_name`) and not counted.
- Readings by hand (`unclear`, `reversed`) go into `readings.json` in the run folder: `{"<message id>": {"<level>": "note"}}`.
