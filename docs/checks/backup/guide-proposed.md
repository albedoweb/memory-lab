# Copy your agent's memory safely

**Stop first, copy, then test the copy.**

1. Save "backup test, blue kettle".
2. Run **Count**, write the number down.
3. Quit programs using the memory. Copy. An error means a bad copy.
4. Restore, start, Count, ask for the kettle.

New terminal? Rerun this and `Q=`/`gr`/`db`. New number per copy.
```
B=~/memory-backup-1; mkdir -p "$B"
```

## Mem0 (local Qdrant)
`Q`: the `path` in your config. Move both away before restoring.

Copy:
```
Q=/tmp/qdrant
rsync -a "${Q:?}/" "$B/qdrant/" && rsync -a ~/.mem0/ "$B/mem0/"
```
Count:
```
sqlite3 "$Q/collection/mem0/storage.sqlite" "select count(*) from points"
```
Restore:
```
rsync -a "$B/qdrant/" "${Q:?}/" && rsync -a "$B/mem0/" ~/.mem0/
```

## Basic Memory
Other projects are not copied. Move both folders away before restoring, or deleted notes return.

Copy:
```
rsync -a ~/basic-memory/ "$B/notes/" && rsync -a ~/.basic-memory/ "$B/config/"
```
Count (notes):
```
find ~/basic-memory -name '*.md' | wc -l
```
Restore:
```
rsync -a "$B/notes/" ~/basic-memory/ && rsync -a "$B/config/" ~/.basic-memory/
```

## Hindsight
Copy may run while it works. Restore **deletes** the database.

Copy:
```
hindsight-admin backup "$B/hindsight.zip"
```
Count (your BANK; may lag a minute):
```
curl -s localhost:8888/v1/default/banks/BANK/stats
```
Restore, stopped:
```
hindsight-admin run-db-migration
hindsight-admin restore "$B/hindsight.zip" --yes
```

## Graphiti (Neo4j)
Work in the compose file's folder. If not named `docker`, fix the volume (`docker volume ls`).

Copy:
```
gr() { docker compose -f docker-compose-neo4j.yml "$@"; }
db() { docker run --rm -v docker_neo4j_data:/data -v "$B":/backup neo4j:5.26.0 neo4j-admin database "$@"; }
gr stop
db dump neo4j --to-path=/backup --overwrite-destination=true
gr start
```
Count (messages; after start, retry):
```
gr exec neo4j cypher-shell -u neo4j -p demodemo "MATCH (e:Episodic) RETURN count(e)"
```
Restore:
```
gr stop
db load neo4j --from-path=/backup --overwrite-destination=true
gr start
```
