#!/usr/bin/env bash
# Needs: Postgres on localhost with user/password/db = spike, and uv. No API keys.
#   docker run -d --name spikepg -e POSTGRES_USER=spike -e POSTGRES_PASSWORD=spike -e POSTGRES_DB=spike -p 5432:5432 postgres:16
set -u; cd "$(dirname "$0")"
[ -d .venv ] || uv venv -q -p 3.12 .venv
. .venv/bin/activate
uv pip install -q "pipecat-ai[cli,runner,evals,webrtc]==1.19.0" fastapi uvicorn httpx "psycopg[binary,pool]"
pids=(); trap 'kill "${pids[@]}" 2>/dev/null' EXIT
up(){ for _ in $(seq 40); do curl -s -o /dev/null "$1" && return; sleep 0.5; done; echo "nothing answered at $1"; exit 1; }
echo "== 1. slot race";              python test1_slot_race.py
uvicorn clinic:app --port 8098 --log-level warning & pids+=($!); up http://127.0.0.1:8098/docs
echo; echo "== 2. clinic system commits after our timeout (about 100 s)"; python test2_late_commit.py
python - <<'P'
import psycopg; psycopg.connect("postgresql://spike:spike@localhost/spike",autocommit=True).execute("truncate appointment restart identity")
P
echo; echo "== 3. caller talks while the booking is being written"; python test3_interrupted_write.py
echo; echo "== 4. model claims a booking too early"; python test4_speech_lock.py
echo; echo "== 5. hostile model";    python test5_hostile_model.py 100000 --reopen; python test5_hostile_model.py 1000000
echo; echo "== 6. whole bot through Pipecat Evals, scripted model"
for pair in "none booking" "slow slow" "hang fault"; do set -- $pair
  FAULT=$1 python bot.py > /tmp/frontdesk-bot.log 2>&1 & b=$!; up http://127.0.0.1:7860/
  pipecat eval run "scenarios/$2.yaml" -v -t 12 --logs-dir /tmp/frontdesk-evlogs 2>&1 | grep "✓ ws\|✗ ws\|•"
  echo "    early 'you are booked' lines stopped: $(grep -c 'SPEECH LOCK' /tmp/frontdesk-bot.log)"; kill $b; wait $b 2>/dev/null
done
echo; echo "== 7. can a repeated eval suite fail a build?"
pipecat eval suite manifest.yaml >/dev/null 2>&1; echo "one failing scenario, single run: exit $?"
pipecat eval suite manifest.yaml --repeat 3 >/dev/null 2>&1; echo "same scenario, --repeat 3, 0 of 3 pass: exit $?"
