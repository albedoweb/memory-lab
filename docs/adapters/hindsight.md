# Hindsight: how the adapter is set up

Code: `memlab/adapters/hindsight.py`, `memlab/hosts/hindsight_host.py`. System name `hindsight`. Line numbers are those of
tag `v1.4.1`; links start with `https://github.com/hindsightai/hindsight/blob/v1.4.1/`. Below `A` is
`hindsight-api-slim/hindsight_api/`, `D` is `hindsight-docs/docs/developer/`.

Versions: hindsight-api-slim 1.4.1, pg0-embedded 0.18.1 (PostgreSQL 18.7.0, pgvector), sentence-transformers and torch
as the run record says, Python 3.12, macOS arm64.

## Install

`uv venv --python python3.12 $MEMLAB_LAB/systems/hindsight`, then
`uv pip install --only-binary :all: "hindsight-api-slim[local-ml,embedded-db]==1.4.1"` (about 2.1 GB, most of it torch and
other local-model libraries). The model once: `huggingface_hub.snapshot_download("BAAI/bge-small-en-v1.5",
ignore_patterns=["onnx/*", "pytorch_model.bin", "*.onnx"])` with `HF_HOME=$MEMLAB_CACHE/hf`; runs are offline.

## Configuration

Only these differ from the server's defaults:

| Setting | Value | Reason | Source |
|---|---|---|---|
| `HINDSIGHT_API_LLM_PROVIDER` | `none` (default `openai`) | The documented mode "No LLM (chunk storage + semantic search only, no API key needed)": "Retain automatically uses chunks mode (no fact extraction)", reflect answers 400, consolidation is off | [D configuration.mdx:595](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L595) |
| `HINDSIGHT_API_RERANKER_PROVIDER` | `rrf`; the system `hindsight-rerank` (test 7 only) uses `local` (default `local`, model `hindsight-ai/hs-rerank-1`) | The documented option without a neural reranker: results keep the order of rank fusion | [D configuration.mdx:1305](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L1305), [D retrieval.md:272](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/retrieval.md#L272) |
| `HINDSIGHT_API_DATABASE_URL` | `pg0://hindsight:<port>?data_dir=<run>/data/pg&listen_addresses=127.0.0.1&unix_socket_directories=%20` (default `pg0`) | The embedded database, moved into the run folder, TCP on loopback only, no Unix socket (the default place is outside the run folder, and a socket path inside it is too long for macOS) | [D configuration.mdx:39](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L39) |
| `HINDSIGHT_API_HOST`, `_PORT` | `127.0.0.1`, a free port of the run | | |

Left at the default: embeddings `local`, `BAAI/bge-small-en-v1.5`, 384 dimensions, which the server runs on the CPU
([A config.py:1503](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L1503)); one server
process with its worker inside; migrations at start; the four search arms; PostgreSQL settings of pg0.

**pg0 starts PostgreSQL with `-F`, that is `fsync=off`** (seen in `pg_settings` of a run; `synchronous_commit` and
`full_page_writes` are on). We keep it: it is what a user of the default gets. A SIGKILL of the processes does not test
it, because the operating system keeps the written pages; a real power loss or kernel crash is **not** covered by these tests.

## Operations

| Harness | Call | Note and source |
|---|---|---|
| save | `POST /v1/default/banks/memlab/memories` `{"items":[{"content", "document_id":"fact-<token>"}], "async":false}` | Synchronous retain waits for processing ([A api/http.py:10707](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/api/http.py#L10707)). One document per fact, so a repeated save is an upsert, not a second copy |
| confirmed | `success: true`, `items_count: 1`, `async: false` | `success` is "whether the operation completed without errors" ([D api/retain.mdx:282](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/retain.mdx#L282)) |
| search | `POST .../memories/recall` `{"query"}`, first 10 results | Recall has no result count, it is limited by tokens (`max_tokens` 4096, budget `mid`, both default) |
| listing | `GET .../memories/list?q=<token>&limit=1000`, counts records whose text has the token | "Case-insensitive substring filter on memory text and context" ([A api/http.py:492](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/api/http.py#L492)) |
| delete | `DELETE .../documents/{document_id}` | "Deleting a document permanently removes all memories extracted from it" ([D api/documents.mdx:169](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/documents.mdx#L169)) |
| change | the same retain with the same `document_id` | `replace` is the default: old document and memories are deleted first ([D api/retain.mdx:140](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/retain.mdx#L140)) |
| settle | wait until `GET .../operations?status=pending` and `?status=processing` both have `total: 0` | Background work is rows in this table ([A api/http.py:8813](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/api/http.py#L8813)) |
| search_meaning | not implemented | Recall has no per-request choice of search. Keyword, time and graph search can be switched off only as bank or server settings (`enable_text_search` and others, [D configuration.mdx:1975](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L1975)) |
| start | `GET /health` answers 200; limit 180 s | The bank is made once, with `PUT .../banks/memlab`; a later start must find it |

**When nothing was stored.** Content `.` is answered exactly like a fact (`success: true`, `items_count: 1`, no count of
memories), while the server logs `Rejected degenerate fact text` and `GET .../documents` shows `memory_unit_count: 0`.
The docs say a document with zero memories cannot be found
([D retain.md, "When a mission excludes everything"](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/retain.md#L317)).
Empty content is refused with 422. The facts of the tests are ordinary sentences, and each must appear in the listing.

## Clients and the process tree

One server per run; a client is one HTTP client of it, inside the tester (not a process of its own, unlike HARNESS.md's
usual client). Both writers of 2a and 2b are two such clients of one server: the way a server is used.

The other documented setup, **not built**: two API servers (or `hindsight-worker` processes) on one database.
"Multiple workers can run simultaneously without conflicts"
([D services.md:34](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/services.md#L34)); the sentence
is about workers that take background tasks. It would need one PostgreSQL given to both by a `postgresql://` URL, or
both pointed at the same pg0 instance.

The tested tree is the API server and PostgreSQL. `pg_ctl` makes PostgreSQL leave the server's process group, and each
of its processes is a session of its own. `kill()` freezes (SIGSTOP) the server, then the postmaster, then its children,
and SIGKILLs all of them; each is verified dead. A graceful stop is SIGTERM to the server, which stops pg0 itself.

## Environment and safety

- `HOME=<run>/home`: pg0 unpacks its PostgreSQL binaries (about 90 MB) and keeps its instance file in `<run>/home/.pg0`;
  `~/.pg0` and `~/.hindsight` of the user are not used. The launcher prints every resolved path and refuses to start if one
  is outside the run folder; after the start the adapter checks that the running `postgres` binary is inside it.
- The server loads the first `.env` found upwards from its folder, so the run folder has an empty one.
- A System V shared memory segment stays after a kill. The next start recycles it (PostgreSQL's own recovery). If no start
  follows, the adapter removes it, by the id and key in its own `postmaster.pid` only (`shmem.log` in the run folder).
  A small POSIX dynamic-memory segment of a killed server that is never restarted cannot be listed on macOS.
- `HF_HUB_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `LITELLM_LOCAL_MODEL_COST_MAP=True`, `FASTMCP_CHECK_FOR_UPDATES=off`.
  The model cache `$MEMLAB_CACHE/hf` is shared and outside the run folder.
- Telemetry: we found no usage reporting in Hindsight itself; OpenTelemetry tracing is off by default. The launcher writes
  Python socket connects that leave the machine to `<run>/network.log` (it does not see connects of native code or of uvloop;
  the proxy variables point nowhere).

## Seen in the trial runs (seed 1, 2026-12-24, not counted)

- Start to healthy answer: 10.5-15 s (the first start on the machine took 46 s): pg0 unpacks PostgreSQL, the model loads,
  migrations run. A run folder takes 90-160 MB, most of it the unpacked binaries and the empty database.
- Save median 24-41 ms, search median 17-23 ms.
- After a delete the token stays in the write-ahead log, and after a restart or stop also in the table and index files
  (PostgreSQL keeps dead row versions until it vacuums). No promise about bytes was found (PROMISES.md).
- The log of a restart after `kill()` shows PostgreSQL's crash recovery, so the database was killed too.
