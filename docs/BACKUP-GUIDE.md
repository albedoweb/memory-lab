# Copy agent memory safely

A copy made while the agent saves can be broken. **Stop, copy, test.**

1. Save "backup test, blue kettle".
2. Count; note it.
3. Quit programs using the memory. Copy. Any error: bad copy.
4. Restore, start, Count, search "kettle". Newer facts are gone.

New number per copy. New terminal: repeat this and **Set**:
```
B=~/memory-backup-1; mkdir -p "$B"
```

## Mem0 (local Qdrant)
Set (`path` from your config):
```
Q=/tmp/qdrant
```
Copy:
```
mkdir "${B:?}/qdrant" && rsync -a "${Q:?}/" "$B/qdrant/" && rsync -a ~/.mem0/ "$B/mem0/"
```
Count:
```
sqlite3 "$Q/collection/mem0/storage.sqlite" "select count(*) from points"
```
Restore:
```
ls -d "${B:?}/qdrant" && { mv "${Q:?}" "$Q-old"; mv ~/.mem0 ~/.mem0-old; rsync -a "$B/qdrant/" "$Q/" && rsync -a "$B/mem0/" ~/.mem0/; }
```

## Basic Memory
Only projects in `~/basic-memory`.

Copy:
```
mkdir "${B:?}/notes" && rsync -a ~/basic-memory/ "$B/notes/" && rsync -a ~/.basic-memory/ "$B/config/"
```
Count:
```
find ~/basic-memory -name '*.md' | wc -l
```
Restore:
```
ls -d "${B:?}/notes" && { mv ~/basic-memory ~/basic-memory-old; mv ~/.basic-memory ~/.basic-memory-old; rsync -a "$B/notes/" ~/basic-memory/ && rsync -a "$B/config/" ~/.basic-memory/; }
```

## Hindsight
Copy, Count: leave it running.

Copy:
```
mkdir "${B:?}/hindsight" && hindsight-admin backup "$B/hindsight/all.zip"
```
Count (your BANK, after a minute):
```
curl -s localhost:8888/v1/default/banks/BANK/stats
```
Restore (stopped):
```
hindsight-admin run-db-migration
hindsight-admin restore "$B/hindsight/all.zip" --yes
```

## Graphiti (Neo4j)
Set, in the compose folder:
```
gr() { docker compose -f docker-compose-neo4j.yml "$@"; }
db() { docker run --rm --volumes-from "$(gr ps -aq neo4j)" -v "${B:?}":/backup neo4j:5.26.0 neo4j-admin database "$@"; }
```
Copy:
```
gr stop
db dump neo4j --to-path=/backup
gr start
```
Count (after start, retry):
```
gr exec neo4j cypher-shell -u neo4j -p demodemo "MATCH (e:Episodic) RETURN count(e)"
```
Restore (`gr up -d` after `down`):
```
gr stop
db load neo4j --from-path=/backup --overwrite-destination=true
gr start
```
