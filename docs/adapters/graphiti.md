# Graphiti: how the adapter is set up

Code: `memlab/adapters/graphiti.py`, `memlab/hosts/graphiti_host.py`, `memlab/hosts/fake_model.py`. System name `graphiti`.
Links start with `https://github.com/getzep/graphiti/blob/v1.0.1/`.

Versions: graphiti-core 1.0.1 (PyPI), neo4j driver 6.4.1, Neo4j Community 5.26.35 (tar), Temurin JRE 21.0.13.1 (tar), Python 3.12.

## The database

What 1.0.1 documents ([README.md:165](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L165)), without Docker, sudo or brew:

| Backend | Status in the documentation | Here |
|---|---|---|
| Neo4j 5.26 | supported; the only graph driver among the core dependencies; quickstart | **taken**: tar files of Neo4j and of a Java runtime, data in the run folder |
| FalkorDB, also embedded FalkorDB Lite (`[falkordblite]`, Python 3.12+) | supported extra; Lite shown as a commented example in the quickstart | not taken |
| Relate, embedded (`[relate]`) | supported extra | not taken |
| Amazon Neptune | supported extra; a cloud service | not possible here |
| Kuzu | not in the 1.0.1 documentation or code | no |

Neo4j is also the only backend whose ingestion write the design document calls atomic
([spec/concurrent-group-ingestion.md:70](https://github.com/getzep/graphiti/blob/v1.0.1/spec/concurrent-group-ingestion.md#L70)).
A result here says nothing about FalkorDB or Relate.

## Configuration

- Library in one host process per client: `Neo4jDriver(bolt)`, `build_indices_and_constraints()`, default serial ingestion, one group `memlab`.
- Model: `OpenAIGenericClient` (default `json_schema` output), `OpenAIEmbedder`, `OpenAIRerankerClient`, all pointed at the fake, dummy key.
- Neo4j: the shipped `conf/neo4j.conf` with these changes, all written to `<run>/neo4j/conf`: data and transaction logs under
  `<run>/data/neo4j`, logs, run, import and plugins under `<run>/neo4j`; Bolt on a loopback port; HTTP off; authentication off (loopback
  only); `dbms.usage_report.enabled=false`; heap 256-512 MB, page cache 128 MB; `db.tx_log.preallocate=false` (else two 256 MB files of
  zeros, over the data limit of the harness). Started with `bin/neo4j console`.

| Operation | Call |
|---|---|
| save | `add_episode(name="memlab note", episode_body=sentence, source=EpisodeType.text, reference_time=now, group_id="memlab")`, awaited |
| confirmed | it returned; the id is `result.episode.uuid` |
| search | `search(question, group_ids=["memlab"], limit=10)`: hybrid BM25 + cosine over facts (edges), RRF; texts are the facts |
| search by meaning | the same with `search_methods=[SearchMethod.cosine_similarity]` (minimum score 0.6, the default) |
| listing | all episodes of the group (`nodes.episode.get_by_group_ids`), those whose content has the token; facts and entities with the token go to `<run>/graph.jsonl` |
| delete | `remove_episode(uuid, "memlab")` |
| change | none: there is no direct change of an episode. The documented way is a newer episode; the model decides what it invalidates ([README.md:125](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L125)). Not implemented (test 5 would measure the fake): the adapter raises `NotImplementedError`, word `no direct change`. The code also has `graphiti.edges.entity.update(uuid, fact=...)` ([namespaces/edges.py:64](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/namespaces/edges.py#L64)), which rewrites one extracted fact and leaves the episode text; we did not find it in the README and do not use it |
| settle | no-op: the library has no background work |
| stop | `graphiti.close()`, then SIGTERM to Neo4j |

`<run>/census.jsonl` counts, at every start and close of a host, the halves an interrupted `add_episode` could leave (episodes without
entities or facts, entities or facts without an episode).

A kill is SIGSTOP to the Neo4j process group and then to the host, with nothing between, then SIGKILL to both: the database does no
work after the moment of the kill.

## Seen in the trial runs (seed 1, not counted)

- 1b: an interrupted `add_episode` was either absent or complete; no start found an episode without entities or facts, or the reverse.
  The write of nodes and edges is one Neo4j transaction.
- 2b: two writers saving one sentence at the same moment left two facts and two pairs of entities; one writer saving it twice left one
  fact with two episodes. Either way there are two episodes, so the harness count of copies is equal and the result is `held`.
- 4: after `remove_episode` the token stays in Neo4j files (transaction log, then also string store and index files). No promise about
  bytes.
- At a start on an empty database, stderr has `EquivalentSchemaRuleAlreadyExists` errors: the index build that the driver schedules
  itself runs beside the explicit one. Graphiti logs them and goes on.

## The fake model

It is part of the test: a thread of the tester, outside the tested process group, never killed with it. It logs every request and answer to
`<run>/fake_model.jsonl`. The same request gets the same answer. A call it does not know is answered with HTTP 400 and fails the operation.
A "sentence" below is exactly `The <attribute> of <Name Surname> is <10 letters>.`

| Call (schema name in `response_format`) | When Graphiti makes it | Answer |
|---|---|---|
| `ExtractedEntities` | every `add_episode` | from `<TEXT>` only: for each sentence the subject and the value, type 0, episode 0 |
| `ExtractedEdges` | every `add_episode` | from `<CURRENT_MESSAGE>` only: one edge per sentence, subject to value, `HAS_<ATTRIBUTE>`, fact = the sentence, no dates |
| `NodeResolutions` | a new entity name that is not settled by name and has similar candidates | duplicate = the existing entity with the same name, ignoring case; else -1 |
| `EdgeDuplicate` | a new fact with similar facts already stored | duplicates = existing facts with the same text; contradicted = none, always |
| `EdgeTimestamps` | a new fact without dates | both null |
| `SummarizedEntities` | a summary over the length limit, or a rebuild after `remove_episode` | per entity: the old summary plus the prompt's sentences that name it |
| embeddings | names, facts, queries | 1024 numbers: each lower-case word adds +1 or -1 at a position, both from its SHA-256; unit length; base64 if asked |
| anything else (for example the reranker) | not made by the calls above | HTTP 400 |

**What such a test can show:** what the library and the database do with what the model returned: whether a saved episode survives a kill, is
half written, is duplicated, comes back after deletion, stays findable by the documented search over these vectors.
**What it cannot show:** extraction, deduplication, contradiction or summary quality; anything a real model's wrong or changing answers cause;
retrieval quality of real embeddings. Times of save are without any model time, so an interrupted save here is interrupted in the database work
and library code, not in a long model call, where a real setup spends most of its time.

## Safety

- Environment built from nothing; `GRAPHITI_TELEMETRY_ENABLED=false` (the host refuses to start otherwise,
  [telemetry.py:22](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/telemetry/telemetry.py#L22)); `HOME`, `TMPDIR` and the Java
  temp and home folders in the run folder.
- Before the adapter is ready the host asks the server for every `server.directories.*` and refuses if one that is written is outside the run
  folder or a program folder is outside the install. Every socket connect of the host goes to `<run>/network.jsonl`.
- The install is `$MEMLAB_SYSTEMS/graphiti` with `venv/`, `neo4j/`, `jre/`.

## Install

```
uv venv --python 3.12 $I/venv && uv pip install --python $I/venv/bin/python --only-binary :all: graphiti-core==1.0.1
tar -xzf neo4j-community-5.26.35-unix.tar.gz -C $I/neo4j --strip-components 1     # dist.neo4j.org, sha256 checked
tar -xzf OpenJDK21U-jre_aarch64_mac_hotspot_21.0.13.1_2.tar.gz -C $I/jre --strip-components 1   # adoptium, sha256 checked
```

## Previous version (test 6)

graphiti-core 0.32.1 in `$MEMLAB_SYSTEMS/graphiti@0.32.1/venv`, the same Neo4j and Java. Host: 0.x `search` returns a list of edges and takes
`num_results`; search by meaning goes through `search_` with cosine only. The proofs of paths are the same, with `graphiti_core` in the old venv.

## Several processes

Two hosts share one Neo4j server, which accepts both. The documentation asks for one episode at a time per group
([graphiti.py:1471](https://github.com/getzep/graphiti/blob/v1.0.1/graphiti_core/graphiti.py#L1471),
[README.md:871](https://github.com/getzep/graphiti/blob/v1.0.1/README.md#L871)). Tests 2a and 2b with default serial ingestion in two processes
go against that rule, so what they show is not a broken promise. The opt-in concurrent mode is not tested.
