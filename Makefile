COMPOSE = docker compose -p plantrace-baseline -f compose.yaml
PSQL = psql -X -v ON_ERROR_STOP=1 -U plantrace -d plantrace

.PHONY: start stop verify psql

start:
	$(COMPOSE) up -d --wait --wait-timeout 90 db

stop:
	$(COMPOSE) stop db

verify:
	$(COMPOSE) exec -T db $(PSQL) -f - < scripts/verify.sql

psql:
	$(COMPOSE) exec db $(PSQL)
