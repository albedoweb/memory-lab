#!/bin/sh
# Part B of docs/BACKUP.md, "Fifth round": from the repository root, on a Mac with Docker (arm64).
#     LEAD_CACHE=.../lab/cache sh scripts/backup_linux/run.sh [mem0 graphiti hindsight basic-memory]
# LEAD_CACHE holds fastembed/ and hf/ (the embedding models).
set -e
: "${LEAD_CACHE:?folder with fastembed/ and hf/}"
[ $# -gt 0 ] || set -- mem0 graphiti hindsight basic-memory
mkdir -p lab/linux/out
docker build -t memlab-backup:1 scripts/backup_linux
# --add-host: Neo4j does not start if its host name does not resolve, which it does not with --network none
docker run -d --init --name memlab-backup --network none --hostname ctr0 --add-host ctr0:127.0.0.1 \
  --memory 4g --cpus 2 -v "$PWD/lab/linux/out:/mnt/out" memlab-backup:1 sleep infinity
COPYFILE_DISABLE=1 tar -chf - -C "$LEAD_CACHE" fastembed hf/hub/models--BAAI--bge-small-en-v1.5 |
  docker exec -i memlab-backup tar -xf - -C /opt/cache
docker exec memlab-backup mkdir -p /work/repo/docs/checks/backup
COPYFILE_DISABLE=1 tar -cf - memlab scripts | docker exec -i memlab-backup tar -xf - -C /work/repo
run() {
  docker exec -e MEMLAB_SYSTEMS=/opt/systems -e MEMLAB_CACHE=/opt/cache -e MEMLAB_OUT=/mnt/out memlab-backup \
    python3 /work/repo/scripts/backup_linux.py "$@"
}
for s in "$@"; do
  run --system "$s" --cases rsync:full,cp:full --trials 3 --jobs 2
  run --system "$s" --cases documented,stopped,idle --jobs 2
  run --system "$s" --cases rsync:10s-random,rsync:10s-save,cp:10s-random,cp:10s-save --trials 3 --jobs 2
done
echo "records: lab/linux/out/linux.jsonl; then: docker rm -f memlab-backup"
