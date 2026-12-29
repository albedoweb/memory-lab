# Image for scripts/backup_linux.py: the four systems at the versions installed on the Mac (the *.txt files are the
# package lists of those installs; mlx is macOS only, torch is the CPU build). Build context: this folder.
FROM python:3.12.16-slim
RUN apt-get update && apt-get install -y --no-install-recommends rsync sqlite3 procps curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY *.txt /req/
RUN set -e; for s in basic-memory mem0; do python -m venv /opt/systems/$s; \
   /opt/systems/$s/bin/pip install --no-cache-dir -q -r /req/$s.txt; done; \
 python -m venv /opt/systems/graphiti/venv; /opt/systems/graphiti/venv/bin/pip install --no-cache-dir -q -r /req/graphiti.txt
RUN set -e; python -m venv /opt/systems/hindsight; \
 /opt/systems/hindsight/bin/pip install --no-cache-dir -q torch==2.16.0 torchvision==0.29.2 --index-url https://download.pytorch.org/whl/cpu; \
 /opt/systems/hindsight/bin/pip install --no-cache-dir -q -r /req/hindsight.txt
# Neo4j Community 5.26.35 and the same Java build as on the Mac (Temurin 21.0.13.1+2), from their tar files
RUN set -e; cd /opt/systems/graphiti; mkdir -p neo4j jre/Contents/Home; \
 curl -fsSL https://dist.neo4j.org/neo4j-community-5.26.35-unix.tar.gz | tar xz -C neo4j --strip-components=1; \
 curl -fsSL https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jre_aarch64_linux_hotspot_21.0.13.1_2.tar.gz \
   | tar xz -C jre/Contents/Home --strip-components=1
RUN useradd -m runner && mkdir /work /opt/cache && chown runner /work /opt/cache
USER runner
