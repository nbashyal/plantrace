FROM node:24-slim AS dashboard
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm test && npm run build

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS test
COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY app/ app/
COPY evals/ evals/
COPY tests/ tests/
COPY --from=dashboard /ui/dist/ /srv/frontend/dist/
USER 10001:10001
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]

FROM base AS api
COPY app/ app/
COPY --from=dashboard /ui/dist/ /srv/frontend/dist/
USER 10001:10001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010"]
