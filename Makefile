PROJECT = plantrace-baseline
COMPOSE = docker compose -p $(PROJECT) -f compose.yaml
PSQL = psql -X -v ON_ERROR_STOP=1 -U plantrace -d plantrace

.PHONY: start stop verify psql test logs investigate test-image eval eval-saved hosted blockers

start:
	$(COMPOSE) up -d --build --wait --wait-timeout 90

hosted:
	$(COMPOSE) -f compose.live.yaml up -d --build --wait --wait-timeout 90

stop:
	$(COMPOSE) stop

verify:
	$(COMPOSE) exec -T db $(PSQL) -f - < scripts/verify.sql

psql:
	$(COMPOSE) exec db $(PSQL)

test-image:
	@$(COMPOSE) up -d --wait db >&2
	@docker build --target test -t $(PROJECT)-test . >&2

OFFLINE = docker run --rm --network none -v $(PROJECT)_socket:/var/run/postgresql:ro

test: test-image
	$(OFFLINE) $(PROJECT)-test

eval eval-saved: test-image
	@$(OFFLINE) -i -e CASE $(PROJECT)-test python -m evals.runner $(if $(filter eval-saved,$@),--saved)

logs:
	$(COMPOSE) logs --tail 100 -f

blockers:
	@curl -q --silent --show-error --fail-with-body --noproxy '*' --get \
		--data-urlencode "month=$$MONTH" http://127.0.0.1:8010/blockers/live
	@echo

investigate:
	$(COMPOSE) up -d --wait db
	$(COMPOSE) -f compose.live.yaml run --rm --no-deps --build -T \
		-e QUESTION -e MONTH -e COMPARE_TO -e CUTOFF -e TARGET \
		api python -m app.agent.live
