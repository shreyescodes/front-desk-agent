#!/bin/sh
# Builds the image and starts it the way a small free host would: half a gigabyte, one processor, a disk it cannot
# write to, and no rights. Then rings it. The model is a stand-in and the voice is silent, so it needs no keys.
#
# Linux only: the call needs the host's own network. CI runs it on every push.
set -eu
KEY=a-key-for-one-check
DB=${DATABASE_URL:-postgresql://frontdesk:frontdesk@localhost:5433/frontdesk}

docker build -t frontdesk-agent .
ID=$(docker run -d --network host --memory 512m --memory-swap 512m --cpus 1 --read-only --tmpfs /tmp --cap-drop ALL \
  -e DATABASE_URL="$DB" -e GUEST_KEY=$KEY -e OWNER_KEY=$KEY-owner -e PORT=3200 -e SPEECH=silent \
  -e OPENAI_BASE_URL=http://127.0.0.1:8003/v1 -e OPENAI_MODEL=careful frontdesk-agent)
trap 'docker logs "$ID" 2>&1 | tail -20; docker rm -f "$ID" > /dev/null' EXIT

for _ in $(seq 60); do
  curl -sf http://localhost:3200/health > /dev/null && break
  sleep 1
done
uv run python -m tools.check "http://localhost:3200/?key=$KEY" --silent
docker stats --no-stream --format 'memory: {{.MemUsage}}' "$ID"
