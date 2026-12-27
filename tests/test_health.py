import re

import psycopg
from fastapi.testclient import TestClient

from app.main import app


def test_dashboard_and_capabilities():
    with TestClient(app) as client:
        assert client.get("/capabilities").json() == {"hosted_insights_available": False}
        page = client.get("/")
        assert page.status_code == 200 and 'id="root"' in page.text
        assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
        assert any(url.endswith(".js") for url in assets)
        assert any(url.endswith(".css") for url in assets)
        for url in assets:
            assert client.get(url).status_code == 200
        assert client.get("/assets/missing.js").status_code == 404


def test_ready_with_postgres():
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready"}
    assert app.state.pool.closed


def test_liveness_during_database_outage(monkeypatch):
    monkeypatch.setenv("PLANTRACE_DB_SOCKET", "/tmp/missing-postgresql")
    monkeypatch.setenv("PLANTRACE_READY_TIMEOUT", "0.2")
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable"}
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_database_errors_are_private(monkeypatch):
    def fail_connection():
        raise psycopg.OperationalError("private connection details")

    with TestClient(app) as client:
        monkeypatch.setattr(app.state.pool, "connection", fail_connection)
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable"}


def test_api_docs():
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 200
        paths = client.get("/openapi.json").json()["paths"]
        assert "get" in paths["/health"]
        assert "503" in paths["/ready"]["get"]["responses"]
