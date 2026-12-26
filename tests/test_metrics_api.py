from datetime import date
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.metrics import MonthlyMetrics
from app.services import analytics


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client


def test_september_summary_and_target_provenance(client):
    response = client.get("/metrics?month=2025-09")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"metrics", "recurrence", "comparison"}
    assert body["comparison"] is None
    metrics = body["metrics"]
    assert metrics["month"] == "2025-09-01"
    assert metrics["total_rows"] == 56
    assert metrics["checked_non_deferred_rows"] == 15
    assert metrics["non_deferred_rows"] == 37
    assert metrics["non_deferred_completion_rate"] == 15 / 37
    summary = body["recurrence"]
    assert "recurring_targets" not in summary
    assert summary["current_target_count"] == 51
    assert summary["previous_target_count"] == 96
    assert summary["recurring_target_count"] == 46
    assert summary["newly_referenced_target_count"] == 5
    assert summary["recurrence_rate"] == 46 / 51
    assert summary["current_sources"] == metrics["sources"]
    source = metrics["sources"][0]
    assert source["source_url"] == "https://github.com/microsoft/vscode/issues/266653"
    assert source["snapshot_id"] == 9
    assert source["observed_at"] and source["parser_version"]
    assert len(source["content_hash"]) == 64

    assert client.get("/metrics?month=2025-09&include_targets=false").json() == body
    detailed = client.get("/metrics?month=2025-09&include_targets=true").json()
    targets = detailed["recurrence"].pop("recurring_targets")
    assert detailed == body
    assert len(targets) == 46
    target = next(
        t for t in targets
        if (t["owner"], t["repository"], t["number"]) == ("microsoft", "vscode", 248725)
    )
    assert target["current_references"] == [{"snapshot_id": 9, "line_number": 108}]
    assert target["previous_references"] == [{"snapshot_id": 8, "line_number": 189}]
    assert summary["previous_sources"][0]["snapshot_id"] == 8


def test_june_to_july_reads_each_month_once(client, monkeypatch):
    read = AsyncMock(wraps=analytics.get_monthly_metrics)
    monkeypatch.setattr(analytics, "get_monthly_metrics", read)
    response = client.get("/metrics?month=2025-07&compare_to=2025-06")
    assert response.status_code == 200
    assert [call.args[1] for call in read.await_args_list] == [
        date(2025, 6, 1), date(2025, 7, 1)
    ]
    body = response.json()
    comparison = body["comparison"]
    assert "current" not in comparison
    assert body["metrics"]["checked_rows"] == 63
    assert comparison["baseline"]["checked_rows"] == 32
    assert comparison["baseline"]["blocked_rows"] == 0
    assert comparison["baseline"]["sources"] == body["recurrence"]["previous_sources"]
    assert comparison["total_rows_delta"] == 29
    assert comparison["deferred_rows_delta"] == -17
    assert comparison["overall_completion_rate_delta_pp"] == (63 / 99 - 32 / 70) * 100
    assert comparison["non_deferred_completion_rate_delta_pp"] == (63 / 92 - 32 / 46) * 100
    assert comparison["deferral_rate_delta_pp"] == (7 / 99 - 24 / 70) * 100


def test_nonconsecutive_comparison_keeps_calendar_recurrence(client):
    response = client.get("/metrics?month=2025-09&compare_to=2025-06&include_targets=true")
    assert response.status_code == 200
    body = response.json()
    assert body["comparison"]["baseline"]["month"] == "2025-06-01"
    assert body["comparison"]["total_rows_delta"] == -14
    assert "current" not in body["comparison"]
    assert body["recurrence"]["previous_month"] == "2025-08-01"
    assert len(body["recurrence"]["recurring_targets"]) == 46


def test_january_history_is_unknown(client):
    response = client.get("/metrics?month=2025-01")
    assert response.status_code == 200
    recurrence = response.json()["recurrence"]
    assert recurrence["current_target_count"] == 54
    assert recurrence["previous_status"] == "missing_plan"
    assert recurrence["previous_month"] == "2024-12-01"
    assert recurrence["previous_target_count"] is None
    assert recurrence["recurring_target_count"] is None
    assert recurrence["newly_referenced_target_count"] is None
    assert recurrence["recurrence_rate"] is None
    assert "recurring_targets" not in recurrence
    detailed = client.get("/metrics?month=2025-01&include_targets=true").json()
    assert detailed["recurrence"]["recurring_targets"] is None


def test_missing_comparison_keeps_current_month(client):
    response = client.get("/metrics?month=2025-09&compare_to=2024-12")
    assert response.status_code == 200
    body = response.json()
    assert body["metrics"]["status"] == "available"
    assert body["recurrence"]["recurring_target_count"] == 46
    comparison = body["comparison"]
    baseline = comparison.pop("baseline")
    assert baseline["status"] == "missing_plan"
    assert baseline["total_rows"] is None
    assert len(comparison) == 11
    assert all(value is None for value in comparison.values())


def test_known_zero_overlap_preserves_empty_list(client, monkeypatch):
    read = analytics.get_recurring_targets

    async def no_previous_targets(conn, month):
        result = await read(conn, month)
        return result.model_copy(update={
            "previous_target_count": 0,
            "recurring_target_count": 0,
            "newly_referenced_target_count": result.current_target_count,
            "recurrence_rate": 0.0,
            "recurring_targets": [],
        })

    monkeypatch.setattr(analytics, "get_recurring_targets", no_previous_targets)
    body = client.get("/metrics?month=2025-09&include_targets=true").json()
    assert body["recurrence"]["recurring_targets"] == []
    assert body["recurrence"]["recurrence_rate"] == 0.0


@pytest.mark.parametrize("suffix", ["", "&compare_to=2025-07"])
def test_missing_current_plan(client, suffix):
    assert client.get("/metrics?month=2025-12" + suffix).status_code == 404


@pytest.mark.parametrize("query", [
    "", "month=", "month=2025-9", "month=2025-09-01", "month=2025-00",
    "month=2025-13", "month=0000-01", "month=2025-09%20",
    "month=2025-09&compare_to=", "month=2025-09&compare_to=2025-8",
    "month=2025-09&compare_to=2025-09", "month=2025-09&compare_to=2025-10",
    "month=2025-09&include_targets=maybe",
])
def test_invalid_query(client, query):
    assert client.get("/metrics?" + query).status_code == 422


def test_missing_current_extraction(client, monkeypatch):
    missing = MonthlyMetrics(month=date(2025, 9, 1), status="missing_extraction", sources=[])
    monkeypatch.setattr(analytics, "get_monthly_metrics", AsyncMock(return_value=missing))
    response = client.get("/metrics?month=2025-09")
    assert response.status_code == 503
    assert response.json() == {"detail": "Current planning data unavailable"}


@pytest.mark.parametrize("error", [psycopg.OperationalError, TimeoutError])
def test_database_failure_is_private(client, monkeypatch, error):
    def fail_connection():
        raise error("private connection details")

    monkeypatch.setattr(app.state.pool, "connection", fail_connection)
    response = client.get("/metrics?month=2025-09")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}


def test_failure_during_recurrence_does_not_leak_details(client, monkeypatch):
    failure = AsyncMock(side_effect=psycopg.OperationalError("private query details"))
    monkeypatch.setattr(analytics, "get_recurring_targets", failure)
    response = client.get("/metrics?month=2025-07&compare_to=2025-06")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}


def test_metrics_openapi(client):
    spec = client.get("/openapi.json").json()
    operation = spec["paths"]["/metrics"]["get"]
    params = {p["name"]: p for p in operation["parameters"]}
    assert params["month"]["required"]
    assert params["include_targets"]["schema"]["default"] is False
    assert all(p["description"] for p in params.values())
    assert set(operation["responses"]) == {"200", "404", "422", "503"}
    metrics = spec["components"]["schemas"]["MonthlyMetrics"]["properties"]
    assert "non-deferred rows" in metrics["non_deferred_completion_rate"]["description"]
