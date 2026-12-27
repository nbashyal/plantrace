PROJECT = plantrace-baseline
COMPOSE = docker compose -p $(PROJECT) -f compose.yaml
PSQL = psql -X -v ON_ERROR_STOP=1 -U plantrace -d plantrace

.PHONY: start stop verify psql test logs investigate

start:
	$(COMPOSE) up -d --build --wait --wait-timeout 90

stop:
	$(COMPOSE) stop

verify:
	$(COMPOSE) exec -T db $(PSQL) -f - < scripts/verify.sql

psql:
	$(COMPOSE) exec db $(PSQL)

test:
	$(COMPOSE) up -d --wait db
	docker build --target test -t $(PROJECT)-test .
	docker run --rm --network none -v $(PROJECT)_socket:/var/run/postgresql:ro $(PROJECT)-test

logs:
	$(COMPOSE) logs --tail 100 -f

investigate:
	$(COMPOSE) up -d --wait db
	$(COMPOSE) -f compose.live.yaml run --rm --no-deps --build -T \
		-e QUESTION -e MONTH -e COMPARE_TO -e CUTOFF -e TARGET -e PLANTRACE_OPENAI_MODEL \
		-e PLANTRACE_OPENAI_REASONING_EFFORT \
		api python -m app.agent.live
