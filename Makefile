RUN = uv run python -m
.PHONY: help setup page prove demo voice admin names smoke useful second-net spoken public load image clean

help:
	@echo "make setup       install everything and start Postgres (needs uv, Docker and Node 22+)"
	@echo "make prove       is it safe? No keys, a few minutes"
	@echo "make demo        call it in your browser with a stand-in model and speech on this machine. No keys"
	@echo "make demo SPEECH=whisper   the same, but Whisper hears. Apple Silicon only"
	@echo "make admin       print a link that makes an admin account for the dashboards (localhost:3000/admin/)"
	@echo "make voice       call it with the real model and speech (keys in server/.env)"
	@echo "make smoke       is it useful? 4 callers, once each, real model"
	@echo "make useful      is it useful? 12 callers, 10 calls each, real model"
	@echo "make second-net  does the model catch emergencies the word list misses? Real model"
	@echo "make names       are callers with Indian names found? No keys, half a minute"
	@echo "make spoken      eight spoken calls with the lying model, checked by listening. No keys, 6 minutes"
	@echo
	@echo "make public      kill the bot during a booking, and deploy during a call. No keys, 3 minutes"
	@echo "make load        how many calls at once? No keys, 8 minutes"
	@echo "make image       build the container, start it as a small free host would, and ring it. No keys, Linux only"

setup:
	uv sync
	docker compose up -d --wait
	$(RUN) tools.db
	npm --prefix trace ci --no-fund --no-audit
	npm --prefix trace run build

page:
	npm --prefix trace run build

prove:
	uv run ruff check .
	uv run mypy
	npm --prefix trace run check --silent
	npm --prefix trace test --silent
	$(RUN) tools.db
	uv run pytest -q
	$(RUN) tools.fuzz 20000
	$(RUN) evals.safety
	@cat reports/failure-table.md

demo:
	$(RUN) tools.up --stand-in

voice:
	$(RUN) tools.up

admin:
	$(RUN) tools.admin

smoke:
	$(RUN) evals.useful --smoke

useful:
	$(RUN) evals.useful

names:
	$(RUN) evals.names

second-net:
	$(RUN) evals.second_net

spoken:
	$(RUN) evals.voice

public:
	$(RUN) evals.public

load:
	$(RUN) evals.load 1 2 4 6 8 12

image:
	sh tools/image.sh

clean:
	docker compose down -v
	rm -rf reports/runs recordings
