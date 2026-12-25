PROJECT = plantrace-baseline
COMPOSE = docker compose -p $(PROJECT) -f compose.yaml
PSQL = psql -X -v ON_ERROR_STOP=1 -U plantrace -d plantrace

.PHONY: start stop verify psql test logs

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
