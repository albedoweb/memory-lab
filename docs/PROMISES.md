# What each system promises

Read December 24, 2026. Quotes from the repositories are in `promises.json` and checked by `scripts/check_quotes.py`
(clones in `lab/src/`). Quotes from web pages are marked "web" and are not machine-checked. "no promise" means: nothing found
in the places listed. A sentence about what the code does is not a promise; it is marked "code".

## Summary

| System | Save: "success" means | Two writers | Delete | Change | Upgrade |
|---|---|---|---|---|---|
| basic-memory 1.1.0 | accepted in SQLite; file and index later | no promise (advice: one writer for read-only setups; checksum guard) | cannot be undone; nothing about bytes | overwrite or edit in place; contradictions: no promise | auto migrations; no local backup advice |
| MCP memory 2.2.4 | file saved atomically (kill-safe); no fsync | supported by lock file: "none is lost" | removed from the file; unreadable lines stay | delete + add; no history | legacy file renamed; versions may share a file |
| Mem0 2.2.1 | ADD answer = stored in the vector store (code comment); durability: no promise | no promise for processes; local Qdrant is one-process (issues) | "user erasure"; old text stays in history (code) | `add` never overwrites; `update` does | breaking-change guide; history table auto-migrates |
| Hindsight 1.4.1 | sync: processing done; async: queued; consolidation later | one server; "multiple workers ... without conflicts"; facts: no promise | permanent for documents; invalidate is reversible | same `document_id` replaces; model reconciles | auto migrations; backup tool, no upgrade advice |
| Graphiti 1.0.1 | no promise; MCP server: "queued" | one episode at a time per group; concurrent mode opt-in | removes episode and what only it supports | old facts invalidated, not deleted | semver from 1.0; 0.x not forced to move |

## basic-memory 1.1.0

Repository tag `v1.1.0`. Looked at: README, `docs/`, the bundled manual (`src/basic_memory/man/`), CHANGELOG, code, docs.basicmemory.com.

### 1. Save

No promise that a success answer means "file written" or "searchable". The code says the opposite for the file (comments and docstrings):

> A local note write returns 202 before its markdown file is written;
> — [server.py:217 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/mcp/server.py#L217)

> A local note write returns before its markdown file is written; a crash between accepting the DB snapshot and writing the file leaves note_content stuck in writing/pending (a transient write error leaves it failed) and the source-of-truth file missing.
> — [initialization.py:61 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/services/initialization.py#L61)

> Runs once at startup, before the initial index, so these durable states converge. Non-fatal: a recovery failure must not block startup, so it is logged and startup continues.
> — [initialization.py:67 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/services/initialization.py#L67)

What is promised about search:

> Observations and relations are indexed after the write, so they show up in bm_context and bm_search moments later.
> — [bm-write(3).md:43 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/man/man3/bm-write%283%29.md#L43)

So success = accepted in the SQLite index database; the Markdown file and the full index follow in the background. About that database (setting description):

> safe with WAL " "(survives app crashes; only an OS crash/power loss can lose the last " "transactions).
> — [config_models.py:525 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L525)

The documented authority is still the file, which does not yet exist at the moment of the answer:

> The Markdown file is the durable authority.
> — [DOMAIN_MODEL.md:216 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/docs/DOMAIN_MODEL.md#L216)

Code: recovery of unwritten files runs inside the file watcher. With `BASIC_MEMORY_INDEX_CHANGES=false` the MCP server does not start it.
`if not self.should_watch:` [watch_coordinator.py:51 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/index/watch_coordinator.py#L51), `return self.config.index_changes and not self.mode.is_test and not self.mode.is_cloud` [container.py:61 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/mcp/container.py#L61)

### 2. Two writers

No promise for two local processes on one store, and no prohibition. Documented advice, for read-only secondary clients:

> When one vault is shared by several MCP clients and only one of them should write, also set `BASIC_MEMORY_INDEX_CHANGES=false` on the read-only ones. That leaves a single indexing writer and no redundant watchers, while the primary client keeps indexing.
> — [README.md:584 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/README.md#L584)

> SQLite remains a supported local/test backend, but its single-writer behavior is not evidence that a PostgreSQL row-lock protocol is correct.
> — [TRANSACTION_ISOLATION.md:4 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/docs/TRANSACTION_ISOLATION.md#L4)

A guard the caller has to ask for:

> Pass `expected_checksum` (from bm_read) to edit only the revision you read; a changed note is a `REVISION_CONFLICT` error carrying the current checksum.
> — [bm-edit(3).md:41 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/man/man3/bm-edit%283%29.md#L41)

Web (docs.basicmemory.com/llms-full.txt, section "v0.24", read December 24, 2026):

> Writes are now safe for many agents. `write_note` and `edit_note` accept `expected_checksum` and apply only to the revision the caller read.

(1.x renamed these tools to `bm_write` and `bm_edit`. The sentence is about many agents, not about many server processes.)

### 3. Delete

> A delete cannot be undone.
> — [bm-delete(3).md:32 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/man/man3/bm-delete%283%29.md#L32)

> A delete removes canonical content through the service that owns the storage boundary, then removes or reconciles its derived entity, graph, materialization, and search state.
> — [DOMAIN_MODEL.md:269 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/docs/DOMAIN_MODEL.md#L269)

No promise that the text leaves the database file. Reported: [#2405](https://github.com/basicmachines-co/basic-memory/issues/2405).

### 4. Change

> Writing over an existing note is an `ALREADY_EXISTS` error unless `overwrite=true`.
> — [bm-write(3).md:34 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/man/man3/bm-write%283%29.md#L34)

> Overwriting replaces the body and merges the frontmatter.
> — [bm-write(3).md:38 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/man/man3/bm-write%283%29.md#L38)

`bm_edit` changes part of a note. The old text is replaced; no local history is promised (file history is a Cloud feature).
Contradictions between notes: no promise (looked at README, manual, DOMAIN_MODEL.md).

### 5. Upgrade

> Alembic tracks which migrations have been applied via the alembic_version table, so it's safe to call this multiple times - it will only run pending migrations.
> — [db.py:545 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/db.py#L545)

> Users on 1.0.0 receive 1.1 through background auto-update. From 1.1 on, auto-update installs only patch releases
> — [CHANGELOG.md:11 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/CHANGELOG.md#L11)

> CLI installs check for updates every 24 hours by default and apply them silently
> — [README.md:626 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/README.md#L626)

Backup advice for a local install: no promise (README, docs.basicmemory.com local pages; snapshots are Cloud only). Turn auto-update off in every run.

### 6. For the adapter

- Start: `basic-memory mcp` (stdio). `basic-memory = "basic_memory.cli.main:app"` [pyproject.toml:91 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/pyproject.toml#L91), `transport: str = typer.Option("stdio", help="Transport type: stdio, streamable-http, or sse"),` [mcp.py:56 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/cli/commands/mcp.py#L56)
- Stop: no documented command. Code: the server lifespan drains pending writes when it ends (`await drain_pending_materializations() await drain_background_tasks()` [server.py:222 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/mcp/server.py#L222)). For stdio, closing stdin should end it; **not verified by running**. What SIGTERM does to a stdio server: not verified.
- Wait for background work: no MCP tool. CLI `bm status --wait --timeout N` (`help="Poll until every readiness stage settles (or --timeout elapses)",` [status.py:154 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/cli/commands/status.py#L154)). It is a second process on the same store.
- Data folders: config and database `if basic_memory_dir := os.getenv("BASIC_MEMORY_CONFIG_DIR"):` [config_models.py:77 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L77); default project's notes `path=str(Path(os.getenv("BASIC_MEMORY_HOME", Path.home() / "basic-memory")))` [config_models.py:198 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L198).
- Every setting has an env name with this prefix: `env_prefix="BASIC_MEMORY_",` [config_models.py:931 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L931)
- Without a model: semantic search cannot be switched off: `Semantic search is always on. If the SQLite vector extension cannot load (for example under a Python build without extension loading), Basic Memory logs why and falls back to keyword-only search.` [semantic-search.md:30 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/docs/semantic-search.md#L30)
  Default provider is local (no paid model): `semantic_embedding_provider: str = Field( default="fastembed",` [config_models.py:290 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L290)
  Model cache: `if env_override := os.getenv("FASTEMBED_CACHE_PATH"):` [config_models.py:101 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L101) or `BASIC_MEMORY_SEMANTIC_EMBEDDING_CACHE_DIR`. The harness blocks the network, so the model must be in the cache before a run. What a write and a hybrid search do with no model in the cache: not verified.
  Text-only search: `BASIC_MEMORY_DEFAULT_SEARCH_TYPE=text` (`default_search_type: Literal["text", "vector", "hybrid"] | None = Field(` [config_models.py:435 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L435)). Whether text search needs all words of the question: see #2429 (retries with any word).
- Telemetry off: `BASIC_MEMORY_NO_PROMOS=1`
  > export BASIC_MEMORY_NO_PROMOS=1 ``` This disables promos and all telemetry.
> — [README.md:655 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/README.md#L655)
  Auto-update off: `BASIC_MEMORY_AUTO_UPDATE=false` (`auto_update: bool = Field(` [config_models.py:724 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L724)).
- Never set `BASIC_MEMORY_ENV=test`: it changes behaviour (no file watcher). `or os.getenv("BASIC_MEMORY_ENV", "").lower() == "test"` [config_models.py:814 @v1.1.0](https://github.com/basicmachines-co/basic-memory/blob/v1.1.0/src/basic_memory/config_models.py#L814)

## MCP memory server 2.2.4

npm `@modelcontextprotocol/server-memory@2.2.4`, published December 18, 2026. Source: tag `v2.9.0` (commit `27190e14`), where
`src/memory/package.json` says 2.2.4. The tarball ships only `dist/` and was not compared with a build of the tag.
Looked at: `src/memory/README.md`, CHANGELOG, code.

### 1. Save

No sentence defines what a success answer means. The promise about the file:

> Saves are atomic. Every write tool writes the whole graph to a temporary file in the same directory and renames it over the memory file, so a server stopped or killed mid-save leaves the previous graph intact rather than a half-written file.
> — [README.md:299 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L299)

Code: the write is awaited before the answer; there is no `fsync` in `index.ts`, and no promise about power loss or an OS crash.

### 2. Two writers

Supported, with a lock. This is the strongest promise of the five:

> Every write tool takes an exclusive lock file, `<memory file>.lock`, next to the memory file while it reads, changes and saves the graph, so writes from different processes take turns and none is lost.
> — [README.md:303 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L303)

> A lock left behind by a server that crashed mid-write is removed automatically: at once if its process is known to have exited on the same machine, otherwise once it has gone 30 seconds without being refreshed
> — [README.md:306 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L306)

> A write that cannot get the lock within 60 seconds fails with a tool error rather than overwriting the file.
> — [README.md:309 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L309)

Limits of the promise: `a network filesystem that does not honour it cannot be shared safely this way.` [README.md:310 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L310) and

> A server at 2.2.1 or earlier takes the `.lock.break` file only to break a stale lock, so its own releases and acquisitions are not ordered this way
> — [README.md:308 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L308)

### 3. Delete

> Remove whole entities, with all their observations
> — [README.md:99 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L99)

> "Delete whole entities from the knowledge graph, together with every relation that points to or from them and all their observations. Use it only to remove an entity entirely; to remove a link between two entities and keep both, use delete_relations, and to remove facts from an entity, use delete_observations. Cannot be undone.",
> — [index.ts:2100 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L2100)

The file is rewritten without the deleted records. Exception: a line the server cannot parse is kept and written back. `**No tool can reach a skipped line.**` [README.md:330 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L330)
Code: the temporary file of a save is ``${path.basename(this.memoryFilePath)}.${randomBytes(16).toString("hex")}.tmp`,` [index.ts:1421 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L1421) and is removed only when the save throws; after a kill it can stay, with old content. Nothing found that cleans it up later.

### 4. Change

There is no update tool: `delete_observations` then `add_observations` (two calls, not one transaction). No history.

> Ignores entities with existing names (and repeats of a name earlier in the same call); their observations are not added
> — [README.md:75 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L75)

Contradictions: no promise.

### 5. Upgrade

> When `MEMORY_FILE_PATH` is not set and the server directory still holds a legacy `memory.json` but no `memory.jsonl`, the server renames `memory.json` to `memory.jsonl` at startup.
> — [README.md:289 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L289)

> Servers of different versions can share a memory file: the lock file, what it holds and the `.lock.break` file are the same in every version.
> — [README.md:308 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L308)

> reinstalling or updating the server, or clearing the npx cache, can delete the file and the knowledge graph in it.
> — [README.md:293 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L293)

Backup advice: no promise.

### 6. For the adapter

- Start: `mcp-server-memory` (stdio). `"mcp-server-memory": "dist/index.js"` [package.json:19 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/package.json#L19), Node `"node": ">=24"` [package.json:16 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/package.json#L16)
- Stop: close stdin, or SIGTERM / SIGINT (`process.on(signal, () => process.exit(code));` [index.ts:777 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L777)).
  > A server stopped mid-write by `SIGINT` or `SIGTERM` (Ctrl-C, `docker stop`, a client shutting it down), or exiting normally, removes the lock it holds before it exits
> — [README.md:305 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/README.md#L305)
- Background work: none; `settle` is a no-op.
- Data file: `MEMORY_FILE_PATH`, absolute; its folder must exist. `if (process.env.MEMORY_FILE_PATH) {` [index.ts:68 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L68)
- Model: none. Telemetry: none found in `index.ts` or `http.ts`.
- Optional limits, leave unset: `maxFileBytes: "MEMORY_MAX_FILE_BYTES",` [index.ts:254 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L254)
- **Search is a substring match of the whole query**, so the harness question will never match a stored sentence. `o.toLowerCase().includes(query.toLowerCase()),` [index.ts:1704 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L1704)
  > "Search the knowledge graph for entities whose name, type or observations contain the query (case-insensitive).
> — [index.ts:2266 @27190e14](https://github.com/modelcontextprotocol/servers/blob/27190e142ff46b7795382ebdb54bff916d751726/src/memory/index.ts#L2266)

## Mem0 OSS 2.2.1

Repository tag `v2.2.1`, library use (`mem0.Memory`). The docs mix Platform (cloud) and OSS; a Platform-only sentence is not used.
Looked at: `docs/core-concepts`, `docs/open-source`, `docs/migration`, README, code.

### 1. Save

No promise about durability or about when a fact is findable. A code comment states what an ADD answer means:

> # Only records confirmed to be stored make it into history, entity # links, and the returned results — a record the store rejected must # never be reported back as a successful ADD.
> — [main.py:1052 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L1052)

Code: `add` is synchronous (embed, insert into the vector store, then the history row in SQLite). With `infer=True`, an empty or unreadable model answer returns `[]` without an error: `extracted_memories = [] if not extracted_memories:` [main.py:986 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L986)

The default vector store is local Qdrant, by default under `/tmp`:

> path: Optional[str] = Field("/tmp/qdrant", description="Path for local Qdrant database")
> — [qdrant.py:16 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/vector_stores/qdrant.py#L16)

> on_disk: Optional[bool] = Field(False,description="Enables persistent storage. Vectors are kept on disk (True) or in memory (False). Does not delete the local database path.")
> — [qdrant.py:23 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/vector_stores/qdrant.py#L23)

(Do not read `on_disk=False` as "nothing is saved": with `path` the store is a folder. What it does after a kill is for test 1.)

### 2. Two writers

No promise for several processes on one store, no prohibition, no recommended server mode in the OSS SDK docs (looked at `docs/open-source`, `docs/components/vectordbs/dbs/qdrant.mdx`). One sentence on concurrent calls inside one program:

> When concurrency works correctly, successful tasks return memory IDs while failures surface as exceptions in the `results` list.
> — [async-memory.mdx:121 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/open-source/features/async-memory.mdx#L121)

Reported: local Qdrant cannot be opened twice (#7605, #7665).

### 3. Delete

> Satisfies user erasure (GDPR/CCPA) without touching the rest of your data.
> — [delete.mdx:15 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/delete.mdx#L15)

> Works for both the managed Platform API and the OSS SDK.
> — [delete.mdx:17 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/delete.mdx#L17)

> Confirm the response message, then re-run `search` or check the dashboard/logs to ensure the memory is gone.
> — [delete.mdx:37 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/delete.mdx#L37)

Code: delete removes the vector record and writes the **old text** into the SQLite history (`old_memory`):

> self.vector_store.delete(vector_id=memory_id) self.db.add_history( memory_id, prev_value, None, "DELETE",
> — [main.py:2125 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L2125)

History is a documented feature: `Fetches change log for auditing.` [async-memory.mdx:42 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/open-source/features/async-memory.mdx#L42) So "erasure" and the text in `history.db` can be compared directly. Raw input messages are also kept in that database (last 10 per scope, `infer=True`); see #7452.

### 4. Change

> New memories are added without overwriting or deleting existing memories.
> — [add.mdx:34 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/add.mdx#L34)

> Mem0 overwrites the stored value and adjusts indexes.
> — [update.mdx:29 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/update.mdx#L29)

> When you switch to `infer=False`, Mem0 stores your payload exactly as provided, so duplicates can land.
> — [add.mdx:42 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/core-concepts/memory-operations/add.mdx#L42)

The documented way to change a fact is `memory.update(memory_id, text=...)`; `add` never replaces. Contradictions found by `add`: no promise in the OSS docs (see #7535 on ranking old above new).

### 5. Upgrade

> **Breaking changes ahead.** This release includes renamed parameters, removed parameters, changed defaults, and a fundamentally different extraction model. Read this guide before upgrading.
> — [oss-v2-to-v3.mdx:9 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/docs/migration/oss-v2-to-v3.mdx#L9)

Code: the history table is migrated automatically at start:

> If a pre-existing history table had the old group-chat columns, rename it, create the new schema, copy the intersecting data, then drop the old table.
> — [storage.py:22 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/storage.py#L22)

Code: an older Qdrant collection is kept, with keyword search off:

> "BM25 keyword scoring will be disabled for this collection; semantic search works normally. " "To enable hybrid search, use a fresh collection."
> — [qdrant.py:148 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/vector_stores/qdrant.py#L148)

Backup advice for the SDK: no promise (backup steps exist only for the self-hosted server with pgvector).

### 6. For the adapter

- Start: `Memory.from_config(...)` in our host script. Stop: `def close(self): """Release resources held by this Memory instance (SQLite connections, etc.)."""` [main.py:2176 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L2176). Code: `close()` closes SQLite only, not the Qdrant client (#7605); end the process.
- Background work: none found; `add` returns after the writes. `settle` is a no-op.
- Data: `mem0_dir = os.environ.get("MEM0_DIR") or os.path.join(home_dir, ".mem0")` [base.py:13 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/base.py#L13); history path is the config field `history_db_path` (`history_db_path: str = Field(` [base.py:42 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/configs/base.py#L42)); set `vector_store.config.path` inside the run folder. With telemetry on, a second store appears at `MEM0_DIR` + `provider_path = f"migrations_{self.config.vector_store.provider}"` [main.py:534 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py#L534)
- Without a model: `add(..., infer=False)` stores raw text. The LLM object is still built at start, so give a dummy `OPENAI_API_KEY`; fake endpoint through `openai_base_url` or `base_url = self.config.openai_base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1"` [openai.py:51 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/llms/openai.py#L51)
- Local embeddings: `embedder.provider` = `"fastembed",` [configs.py:27 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/embeddings/configs.py#L27) (also `huggingface`, `ollama`). Set `embedding_model_dims` of the vector store to match (default 1536).
- Code: spaCy may try to download a model at run time (`download("en_core_web_sm")` [spacy_models.py:35 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/utils/spacy_models.py#L35)); install it beforehand. Also install `fastembed`, or keyword search is silently off.
- Telemetry off: `MEM0_TELEMETRY=False`. `MEM0_TELEMETRY = os.environ.get("MEM0_TELEMETRY", "True")` [telemetry.py:14 @v2.2.1](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/telemetry.py#L14)

## Hindsight 1.4.1

Repository tag `v1.4.1`. PyPI `hindsight-api` 1.4.1 is a wrapper that depends on `hindsight-api-slim[all]==1.4.1`; the code is in `hindsight-api-slim/`.
Looked at: `hindsight-docs/docs/developer`, README, code.

### 1. Save

Synchronous retain (default), API description:

> "**When `async=false` (default):** Waits for processing to complete.\n\n"
> — [http.py:10701 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/api/http.py#L10701)

> - `success` — whether the operation completed without errors
> — [retain.mdx:286 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/retain.mdx#L286)

Asynchronous retain (`async: true`) means queued only:

> When an API call needs background work, the request handler writes a row to the `async_operations` table with `status=pending` and returns immediately.
> — [operations.mdx:27 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/operations.mdx#L27)

Consolidation (observations) is always later:

> This happens asynchronously — your `retain()` call returns immediately while consolidation runs in the background.
> — [retain.md:347 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/retain.md#L347)

A stored document is not always searchable:

> The document itself is still stored, but `recall` and `reflect` search memories, so a document with zero memories cannot be found by either.
> — [retain.md:317 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/retain.md#L317)

No sentence promises "durable" or "searchable at once" (looked at `retain.md`, `api/retain.mdx`, `retrieval.md`). The embedded database is described as for development. A queued task can be stranded by a restart with a new worker name:

> That value changes on every restart, so any task that was being processed when the container went down stays parked under the old ID with no way for the new container to recognize it as its own.
> — [installation.md:130 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/installation.md#L130)

### 2. Two writers

Clients talk to one server over HTTP; concurrent requests are the normal case, but there is no sentence promising that concurrent retains lose or duplicate nothing. About worker processes:

> Workers use PostgreSQL as a task broker, polling for pending tasks. Multiple workers can run simultaneously without conflicts.
> — [services.md:34 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/services.md#L34)

Code: processes of one deployment may share an embedded database: `# The API and the worker of one deployment share an instance, and each starts it: the` [pg0.py:113 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/pg0.py#L113)

Duplicates are documented:

> If you omit `document_id`, Hindsight assigns a random UUID, so re-ingesting the same content will create duplicate memories.
> — [retain.mdx:122 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/retain.mdx#L122)

### 3. Delete

> Deleting a document permanently removes all memories extracted from it. This action cannot be undone.
> — [documents.mdx:169 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/documents.mdx#L169)

Softer operation, "invalidate":

> Retired facts are moved out of the active set, so recall never returns them, while remaining fully recoverable.
> — [memories.mdx:124 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/memories.mdx#L124)

> - **stays in the bank** for audit (visible via the memory and document views), and
> — [memories.mdx:201 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/memories.mdx#L201)

No promise about bytes in the Postgres files (dead rows, WAL).

### 4. Change

> When you provide a `document_id`, Hindsight upserts the document: if a document with that ID already exists in the bank, it and all its associated memories are deleted before the new content is processed and inserted.
> — [retain.mdx:120 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/retain.mdx#L120)

> Memory is append-only by design — but sometimes a stored fact is **wrong**, has gone **stale**, or is a **duplicate**.
> — [memories.mdx:124 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/api/memories.mdx#L124)

Contradictions (needs a model):

> The consolidation engine doesn't blindly overwrite — it **reconciles** the contradiction by capturing the evolution:
> — [observations.mdx:111 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/observations.mdx#L111)

### 5. Upgrade

> | `HINDSIGHT_API_RUN_MIGRATIONS_ON_STARTUP` | Run database migrations on API startup | `true` |
> — [configuration.mdx:31 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L31)

> Create a backup of all Hindsight data to a zip file.
> — [admin-cli.md:290 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/admin-cli.md#L290)

No sentence found that tells the user to back up before an upgrade, or that promises old data is kept (looked at `installation.md`, `admin-cli.md`).

### 6. For the adapter

- Start: `hindsight-api` (`hindsight-api = "hindsight_api.main:main"` [pyproject.toml:20 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api/pyproject.toml#L20)), HTTP; port `ENV_PORT = "HINDSIGHT_API_PORT"` [config.py:845 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L845)
- Stop: SIGTERM.
  > On SIGTERM a worker (the API's embedded one included) stops claiming at once, then waits this long for in-flight tasks before cancelling them and handing them back to `pending` for another worker.
> — [configuration.mdx:2886 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L2886)
- Wait for background work: poll `GET /v1/default/banks/{bank_id}/operations` until nothing is `pending` or `processing`; keep synchronous retain.
- Set a stable `ENV_WORKER_ID = "HINDSIGHT_API_WORKER_ID"` [config.py:1176 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L1176)
- Data: `ENV_DATABASE_URL = "HINDSIGHT_API_DATABASE_URL"` [config.py:162 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L162) (default `pg0`, embedded Postgres).
  > `data_dir` is the one exception: `pg0://hindsight?data_dir=/path/to/folder` keeps the database's files in that folder instead of `~/.pg0/instances/<name>/data`.
> — [configuration.mdx:39 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L39)
  `installation.md` also says `~/.hindsight/data/`: the two docs disagree; give `data_dir` explicitly.
- Without a model: `ENV_LLM_PROVIDER = "HINDSIGHT_API_LLM_PROVIDER"` [config.py:169 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L169) = `none`.
  > # Retain automatically uses chunks mode (no fact extraction) # Recall works normally (semantic search, BM25, graph retrieval) # Reflect returns HTTP 400 (requires an LLM) # Consolidation/observations are disabled
> — [configuration.mdx:596 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L596)
  Also available: `ENV_ENABLE_OBSERVATIONS = "HINDSIGHT_API_ENABLE_OBSERVATIONS"` [config.py:1092 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L1092)
- Local models are the default and are downloaded on first use: `DEFAULT_EMBEDDINGS_LOCAL_MODEL = "BAAI/bge-small-en-v1.5"` [config.py:1503 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L1503), `DEFAULT_RERANKER_LOCAL_MODEL = "hindsight-ai/hs-rerank-1"` [config.py:1568 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-api-slim/hindsight_api/config.py#L1568). Fill the cache before a run.
- Telemetry: tracing is off by default. `| `HINDSIGHT_API_OTEL_TRACES_ENABLED` | Enable distributed tracing for LLM calls | `false` |` [configuration.mdx:3089 @v1.4.1](https://github.com/hindsightai/hindsight/blob/v1.4.1/hindsight-docs/docs/developer/configuration.mdx#L3089) No other usage telemetry found by searching the code for "posthog", "anonymous", "telemetry".

## Graphiti 1.0.1

Repository tag `v1.0.1`, library `graphiti-core`. The `mcp_server/` in the same tag has its own version (2.0.0 in its `pyproject.toml`).
Looked at: README, MIGRATION.md, `spec/concurrent-group-ingestion.md`, code, help.getzep.com/v4/graphiti (web).

### 1. Save

No promise about durability or visibility. `add_episode` returns after its own processing; durability is the graph database's. What the docstring asks:

> It is recommended to run this method as a background process, such as in a queue. It's important that each episode is added sequentially and awaited before adding the next one.
> — [graphiti.py:1471 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L1471)

The bundled MCP server answers before processing:

> message=f"Episode '{name}' queued for processing in group '{group_id}'"
> — [graphiti_mcp_server.py:499 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/mcp_server/src/graphiti_mcp_server.py#L499)

Embedded Relate without a path keeps nothing:

> # ':memory:' (the default) is ephemeral; pass a file path to persist the graph
> — [README.md:239 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L239)

### 2. Two writers

> By default, Graphiti ingests the episodes of one graph (`group_id`) one at a time, because each episode must see the entities and the facts of the episodes before it.
> — [README.md:871 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L871)

> It is recommended to run this method as a background process, such as in a queue. It's important that each episode is added sequentially and awaited before adding the next one.
> — [graphiti.py:1471 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L1471)

Opt-in concurrent mode:

> - The default state store is in memory and is for one process. `SQLiteIngestionStateStore` keeps the state in a file, so that more than one process on one machine can ingest into the same graph.
> — [README.md:900 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L900)

> - The tests of this mode run on an in-memory graph and on embedded FalkorDB. The mode is not tested on Neo4j or Amazon Neptune.
> — [README.md:907 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L907)

Design document on atomicity (not a user promise):

`| Ingestion write is atomic only on Neo4j |` [concurrent-group-ingestion.md:70 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/spec/concurrent-group-ingestion.md#L70)

> On a backend with no transaction, a part of the write can be in the graph.
> — [concurrent-group-ingestion.md:687 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/spec/concurrent-group-ingestion.md#L687)

Web (help.getzep.com/v4/graphiti/core-concepts/concurrent-ingestion, read December 24, 2026):

> Do not use serial ingestion and concurrent ingestion for one graph at the same time.

> If more than one process ingests into one graph, set a time limit for writes on the database. On FalkorDB, set the server setting `TIMEOUT_MAX` to a value that is not zero.

So two processes in default (serial) mode on one `group_id` go against the "one at a time" rule; whether that is "forbidden" is not stated.

### 3. Delete

> """Remove an episode and its related nodes and edges.
> — [graphiti.py:2338 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L2338)

> # Keep edges that other episodes also support.
> — [graphiti.py:2368 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L2368)

Code: summaries of surviving entities are rebuilt with the model; if that fails, the old summary (which may hold the removed text) stays:

> except Exception: node.summary = old_summary
> — [graphiti.py:2440 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L2440)

No promise about bytes in the database files. Removing an episode is not stated to restore facts it had invalidated (not verified).

### 4. Change

> - **Temporal Fact Management:** Facts have validity windows. When information changes, old facts are invalidated — not deleted. Query what's true now, or what was true at any point in time.
> — [README.md:125 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L125)

The way to change a fact is to add a newer episode; the model decides what is invalidated. Code: `search` adds no default date filter; whether invalidated facts come back in results must be checked by running.

### 5. Upgrade

> Graphiti uses semantic versioning starting with 1.0.0. Breaking changes will appear only in a new major version. Minor versions from 1.1 onward will add features and internal changes without breaking the public API.
> — [README.md:923 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L923)

> You can stay on 0.x. Graphiti does not force a migration or a service cutoff.
> — [MIGRATION.md:9 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/MIGRATION.md#L9)

> Before you run the query, make a backup of the database.
> — [MIGRATION.md:80 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/MIGRATION.md#L80)

(That sentence is about the `group_id` data move from 0.x.) Automatic data migration: no promise; 1.0 removed the `graphiti_core.migrations` package.

### 6. For the adapter

- Start: `Graphiti(graph_driver=...)` in our host script. Embedded option without a server:
  > Relate is an embedded graph database that runs inside your Python process, so it needs no separate server.
> — [README.md:225 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L225)
- Data: the driver's path or server. `database: str | PathLike[str] = ':memory:',` [relate_driver.py:182 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/driver/relate_driver.py#L182) Call `build_indices_and_constraints()` first (#2329 reports that Relate does not do it at start).
- Stop: `await graphiti.close()`. `async def close(self): """Close the graph driver and the configured ingestion state store.` [graphiti.py:445 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L445)
- Background work: none in the library; `settle` is a no-op.
- A model is required for `add_episode`; there is no model-free mode (`add_triplet` still resolves with the model). Fake or local endpoint: `llm_client = OpenAIGenericClient(config=llm_config)` [README.md:593 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L593) passed through `llm_runtime`.
- Embedder and reranker default to OpenAI and are built in the constructor if not given: `self.embedder = OpenAIEmbedder()` [graphiti.py:343 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L343), `self.cross_encoder = OpenAIRerankerClient()` [graphiti.py:347 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L347). Pass our own.
- Telemetry off: `GRAPHITI_TELEMETRY_ENABLED=false`. `TELEMETRY_ENV_VAR = 'GRAPHITI_TELEMETRY_ENABLED'` [telemetry.py:22 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/telemetry/telemetry.py#L22); anonymous id under `CACHE_DIR = Path.home() / '.cache' / 'graphiti'` [telemetry.py:25 @v1.0.1](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/telemetry/telemetry.py#L25)

## Known issues

Searched with `gh search issues` on December 24, 2026; titles and state as then. "Version" is what the report names. Reports were read, not reproduced. "before 1.0" and "before 1.4.1" are inferred from dates; no fix was checked in code unless said.

### basic-memory

| # | State | Version | One line |
|---|---|---|---|
| [2405](https://github.com/basicmachines-co/basic-memory/issues/2405) | open | none named (filed after 1.1.0) | Deleted note text stays in the SQLite file (no `secure_delete`, no vacuum). Matches DESIGN.md and CANDIDATES.md. |
| [2417](https://github.com/basicmachines-co/basic-memory/issues/2417) | closed 2026-12-27 (#2453) | 1.1.0 | Two vector syncs of one note at once: UNIQUE error, note stays "pending embeddings" until a later index pass. |
| [2438](https://github.com/basicmachines-co/basic-memory/issues/2438) | open | main b8d4b542 | `bm_write` accepts a note whose file can never be written (parent is a file): "phantom note". |
| [2435](https://github.com/basicmachines-co/basic-memory/issues/2435) | open | main b8d4b54 vs 1.1.0 | A path from a multi-project search makes `bm_write` create a second note. Not a concurrency duplicate (CANDIDATES.md says only "duplicate note"). |
| [2429](https://github.com/basicmachines-co/basic-memory/issues/2429) | open | main b8d4b542 | Hybrid search ranks a one-word match above the note that answers. |
| [2181](https://github.com/basicmachines-co/basic-memory/issues/2181) | closed 2026-12-04 | before 1.1.0 | `config.json` rewritten without an inter-process lock by concurrent MCP processes. |
| [1684](https://github.com/basicmachines-co/basic-memory/issues/1684) | closed 2026-10-09 | main before 0.24 | A concurrent append reported as refused still landed. |
| [1771](https://github.com/basicmachines-co/basic-memory/issues/1771) | closed 2026-11-12 | before 1.0 | Duplicate rows in the SQLite search index. |

No issue found about notes lost after a kill, or deleted notes coming back.

### MCP memory server

| # | State | Version | One line |
|---|---|---|---|
| [4797](https://github.com/modelcontextprotocol/servers/issues/4797) | closed 2026-10-05 | npm 2026.8.31 and main | Two processes on one file discarded each other's writes (10 of 20 survived). Fixed by the lock file. Matches CANDIDATES.md. |

No open memory report about lost, duplicated or returning data found.

### Mem0

| # | State | Version | One line |
|---|---|---|---|
| [6515](https://github.com/mem0ai/mem0/issues/6515) | open | before 2.2.1 (July 2026) | Two concurrent `add` calls store the same extracted fact twice (check and insert are not atomic; `infer=True`). The 2.2.1 code still checks a snapshot. Matches DESIGN.md. |
| [7665](https://github.com/mem0ai/mem0/issues/7665) | open | 2.2.1 | With telemetry on, a second local-Qdrant `Memory` fails: all share `~/.mem0/migrations_qdrant`. |
| [7605](https://github.com/mem0ai/mem0/issues/7605) | open | main, Oct 2026 | `close()` leaves the local Qdrant client open. |
| [7452](https://github.com/mem0ai/mem0/issues/7452) | open | not named | `delete_all()` leaves the session messages, which go to the model on the next `add`. |
| [8254](https://github.com/mem0ai/mem0/issues/8254) | open | source at 2.2.1 | Concurrent partial updates restore old text and lose metadata. |
| [8252](https://github.com/mem0ai/mem0/issues/8252) | open | source at 2.2.1 | FAISS: concurrent inserts swap ids. |
| [7196](https://github.com/mem0ai/mem0/issues/7196) | open | 2.0.19 | SQLite "database is locked" under concurrent sessions. |
| [7535](https://github.com/mem0ai/mem0/issues/7535) | open | main, files same as 2.2.1 | An outdated memory can rank above its update. |
| [8309](https://github.com/mem0ai/mem0/issues/8309) | open | cloud client | `delete_all()` without ids is sent unscoped. It is the Platform `MemoryClient`, **not the OSS library** (CANDIDATES.md does not say so). |

### Hindsight

| # | State | Version | One line |
|---|---|---|---|
| [7689](https://github.com/hindsightai/hindsight/issues/7689) | open | 1.3.0 and main | Bank deleted while a retain is in the model call: its documents and facts stay and reappear if the bank is created again. |
| [7036](https://github.com/hindsightai/hindsight/issues/7036) | open | not checked | 11 contradicted observations stayed valid after correction documents. |
| [6021](https://github.com/hindsightai/hindsight/issues/6021), [5611](https://github.com/hindsightai/hindsight/issues/5611), [6068](https://github.com/hindsightai/hindsight/issues/6068) | closed Oct 2026 | before 1.4.1 | SIGTERM did not hand back claimed tasks. |
| [7060](https://github.com/hindsightai/hindsight/issues/7060) | closed 2026-11-30 | before 1.4.1 | Ordinary restarts could use up retries and fail operations. |
| [7031](https://github.com/hindsightai/hindsight/issues/7031) | closed 2026-11-28 | before 1.4.1 | Failed startup left embedded Postgres running. |
| [3196](https://github.com/hindsightai/hindsight/issues/3196) | closed | before 1.4.1 | `delete_document` left orphan entities. |

No report found about confirmed facts lost after a kill, or duplicates from concurrent retain.

### Graphiti

| # | State | Version | One line |
|---|---|---|---|
| [2159](https://github.com/getzep/graphiti/issues/2159) | open | before 1.0 (Nov 2026) | `remove_episode` during `add_episode` on one group loses the new fact and entity (Neo4j). Matches DESIGN.md. |
| [2210](https://github.com/getzep/graphiti/issues/2210) | open | before 1.0 | `add_episode_bulk`: contradictions inside a batch missed; copies of one edge overwrite each other. |
| [2366](https://github.com/getzep/graphiti/issues/2366) | open | commit 4c32cfe9 | A soft deadline is kept as `invalid_at`. |
| [2260](https://github.com/getzep/graphiti/issues/2260) | open | before 1.0 | `remove_episode` can leave a surviving entity with an empty summary. |
| [2329](https://github.com/getzep/graphiti/issues/2329) | open | before 1.0 | RelateDriver does not build indices at start. |
| [1083](https://github.com/getzep/graphiti/issues/1083) | open | 0.x | Orphaned entities left after episode deletion. |
