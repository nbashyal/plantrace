PROJECT = plantrace-baseline
export PLANTRACE_VOLUME ?= $(if $(filter plantrace-baseline,$(PROJECT)),plantrace_baseline,$(PROJECT)_baseline)
COMPOSE = docker compose -p $(PROJECT) -f compose.yaml
LIVE = PLANTRACE_HOST_UID=$$(id -u) $(COMPOSE) -f compose.live.yaml
PSQL = psql -X -v ON_ERROR_STOP=1 -U plantrace -d plantrace

.PHONY: start stop verify psql test logs investigate test-image eval eval-saved hosted blockers db setup-ai check-ai

start: db
	$(COMPOSE) up -d --build --wait --wait-timeout 90

setup-ai:
	@bash scripts/setup-ai.sh

check-ai:
	@keyfile="$${PLANTRACE_OPENAI_KEY_FILE:-$$HOME/.config/plantrace/openai_api_key}"; \
	test -f "$$keyfile" && test -s "$$keyfile" && test -r "$$keyfile" || { \
		echo "Run make setup-ai or set PLANTRACE_OPENAI_KEY_FILE to a readable, nonempty key file." >&2; exit 1; }
	@case "$$(id -u)" in 0|70|65534) echo "Run hosted mode as a regular non-system user." >&2; exit 1;; esac

# A key-file path change alone may leave Compose using the previous secret mount.
hosted: check-ai db
	$(LIVE) up -d --build --no-deps --force-recreate --wait --wait-timeout 90 api
	@$(COMPOSE) exec -T api python -c 'import json, urllib.request as u; \
		json.load(u.urlopen("http://127.0.0.1:8010/capabilities", timeout=3))["hosted_insights_available"] or \
		exit("Hosted mode unavailable. Check the key file permissions and database readiness.")'

db:
	@$(COMPOSE) up -d --wait --wait-timeout 90 db >&2
	@$(COMPOSE) exec -T -u postgres db $(PSQL) -q -f - < scripts/roles.sql >&2

stop:
	$(COMPOSE) stop

verify:
	$(COMPOSE) exec -T -u postgres db $(PSQL) -f - < scripts/verify.sql

psql:
	$(COMPOSE) exec -u postgres db $(PSQL)

test-image: db
	@docker build --target test -t $(PROJECT)-test . >&2

OFFLINE = docker run --rm --network none -v $(PROJECT)_socket:/var/run/postgresql:ro

# UID 65534 can connect as plantrace_fixture for temporary test views.
test: test-image
	$(OFFLINE) --user 65534:65534 $(PROJECT)-test
	@docker build --target dashboard -t $(PROJECT)-dashboard .
	docker run --rm --network none $(PROJECT)-dashboard npm test

eval eval-saved: test-image
	@$(OFFLINE) -i -e CASE $(PROJECT)-test python -m evals.runner $(if $(filter eval-saved,$@),--saved)

logs:
	$(COMPOSE) logs --tail 100 -f

blockers:
	@curl -q --silent --show-error --fail-with-body --noproxy '*' --get \
		--data-urlencode "month=$$MONTH" "http://127.0.0.1:$${PLANTRACE_PORT:-8010}/blockers/live"
	@echo

investigate: check-ai db
	$(LIVE) run --rm --no-deps --build -T \
		-e QUESTION -e MONTH -e COMPARE_TO -e CUTOFF -e TARGET \
		api python -m app.agent.live
