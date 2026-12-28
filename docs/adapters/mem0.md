# Mem0 open source: how the adapter is set up

Code: `memlab/adapters/mem0_oss.py`, `memlab/hosts/mem0_host.py`. System name `mem0`. Line numbers are those of tag
`v2.2.1`; links start with `https://github.com/mem0ai/mem0/blob/v2.2.1/`.

Versions: mem0ai 2.2.1, qdrant-client 1.21.0, fastembed 0.10.0, Python 3.12.

## Configuration

`Memory.from_config` gets exactly this; everything else is Mem0's default:

```python
{"vector_store": {"provider": "qdrant", "config": {"path": "<run>/data/qdrant", "embedding_model_dims": 384}},
 "embedder": {"provider": "fastembed", "config": {"model": "BAAI/bge-small-en-v1.5", "embedding_dims": 384}},
 "history_db_path": "<run>/data/history.db"}
```

| Choice | Reason | Source |
|---|---|---|
| Qdrant in local folder mode, collection `mem0`, `on_disk` default | It is the default store. Only `path` is moved, from `/tmp/qdrant` | [configs/vector_stores/qdrant.py:16](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/vector_stores/qdrant.py#L16) |
| SQLite history, default settings | Default; only the path is moved | [configs/base.py:42](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/base.py#L42) |
| FastEmbed, `BAAI/bge-small-en-v1.5`, 384 dimensions | The default embedder is a paid API. FastEmbed is a documented local one. Its default model in Mem0 is `thenlper/gte-large`; we use the small one, which was in the cache | [docs: fastembed](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/components/embedders/models/fastembed.mdx), [embeddings/fastembed.py:15](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/embeddings/fastembed.py#L15) |
| `embedding_model_dims: 384` | The store's default is 1536 | [configs/vector_stores/qdrant.py:12](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/vector_stores/qdrant.py#L12) |
| `add(text, user_id=..., infer=False)` | Raw storage, no model. The docs warn that duplicates can then land | [main.py:882](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L882), [add.mdx:42](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/add.mdx#L42) |
| Confirmed = one result with `event: "ADD"` and an id | An empty or other answer is an error, not a confirmation | [main.py:760](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L760) |
| `search(query, filters={"user_id": ...}, top_k=10)`, default threshold 0.1 | Documented form | [main.py:1393](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L1393) |
| Listing: `get_all(filters=..., top_k=10001)` | The default `top_k` is 20. A full answer is treated as an error | [main.py:1273](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L1273) |
| `update(id, text=...)`, `delete(id)` | Documented operations | [main.py:1829](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L1829), [main.py:1883](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L1883) |
| Stop: `Memory.close()`, then the process ends | `close()` closes only the SQLite history; it does not close the Qdrant client, whose folder lock goes with the process | [main.py:2176](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L2176) |
| `settle`: no-op | `add` with `infer=False`, `update` and `delete` write the store and the history before they return; we found no background queue in these paths | [main.py:882](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L882) |

## Environment and safety

- `MEM0_DIR=<run>/data/mem0`, `HOME=<run>/home`, so `~/.mem0` is not used ([setup.py:11](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/setup.py#L11)).
  The host prints every resolved path to stderr and refuses to start if one is outside the run folder.
- `MEM0_TELEMETRY=False` ([telemetry.py:14](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/telemetry.py#L14)); the host refuses to start if it is on.
- `HF_HUB_OFFLINE=1`, `FASTEMBED_CACHE_PATH=$MEMLAB_CACHE/fastembed` (default `$MEMLAB_LAB/cache`). The install is
  `$MEMLAB_SYSTEMS/mem0` (default `$MEMLAB_LAB/systems`). The cache is shared and outside the run folder; FastEmbed keeps lock files in it.
- Mem0 builds its default OpenAI client even when it is never used ([main.py:499](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L499)),
  so it gets a dummy key and `OPENAI_BASE_URL=http://127.0.0.1:9/v1`.
- No model call: the host replaces `memory.llm.generate_response` with a function that writes `<run>/model_calls.log`
  and raises; the operation then answers with an error. An audit hook writes every socket connect to `<run>/network.log`.
  Checked once by hand: `add(infer=True)` raised `LLMError` and wrote the first file, a connect to port 9 wrote the second.
  Neither file appeared in the trial runs.

## What differs from a normal install

- **BM25 keyword scoring is on.** Mem0 loads `Qdrant/bm25` through FastEmbed on the first insert. The model files are in the shared model cache
  since 2026-12-25 04:41 UTC; the seed 1 trial runs before that had vector search only. Without the files Mem0 logs a failure and goes on without it.
- spaCy (`mem0ai[nlp]`) is not installed, as in a plain `pip install mem0ai`: no lemmatization, no entity links.

## Several processes

The default does not allow it. The second `Memory` on the same folder fails at start:
`RuntimeError: Storage folder <run>/data/qdrant is already accessed by another instance of Qdrant client. If you require
concurrent access, use Qdrant server instead.` The adapter does not work around this.
