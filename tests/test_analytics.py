import asyncio
from datetime import date

import pytest
from psycopg import AsyncConnection

from app.config import Settings
from app.db import create_pool
from app.services.analytics import compare_periods, get_monthly_metrics


async def read_month(month):
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        return await get_monthly_metrics(conn, month)


async def read_comparison(baseline, current):
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        return await compare_periods(conn, baseline, current)


@pytest.mark.parametrize(
    "month, snapshot, issue, total, checked, deferred, blocked, blocked_non_deferred",
    [
        (6, 6, 251551, 70, 32, 24, 0, 0),
        (7, 7, 255701, 99, 63, 7, 3, 3),
        (9, 9, 266653, 56, 15, 19, 3, 1),
    ],
)
def test_baseline_metrics(
    month, snapshot, issue, total, checked, deferred, blocked, blocked_non_deferred
):
    result = asyncio.run(read_month(date(2025, month, 15)))
    assert result.month == date(2025, month, 1)
    assert result.status == "available"
    (source,) = result.sources
    assert source.snapshot_id == snapshot
    assert source.source_url == f"https://github.com/microsoft/vscode/issues/{issue}"
    assert result.total_rows == total
    assert result.checked_rows == checked
    assert result.deferred_rows == deferred
    assert result.non_deferred_rows == total - deferred
    assert result.checked_non_deferred_rows == checked
    assert result.blocked_rows == blocked
    assert result.blocked_non_deferred_rows == blocked_non_deferred
    assert result.overall_completion_rate == checked / total
    assert result.non_deferred_completion_rate == checked / (total - deferred)
    assert result.deferral_rate == deferred / total
    assert result.non_deferred_blocked_rate == blocked_non_deferred / (total - deferred)


def test_golden_june_vs_july():
    """Golden case 001 in evals/june_vs_july.md."""
    result = asyncio.run(read_comparison(date(2025, 6, 30), date(2025, 7, 15)))
    # Full model equality includes the normalized months and all source metadata.
    assert result.baseline == asyncio.run(read_month(date(2025, 6, 1)))
    assert result.current == asyncio.run(read_month(date(2025, 7, 1)))
    assert result.total_rows_delta == 29
    assert result.checked_rows_delta == 31
    assert result.deferred_rows_delta == -17
    assert result.non_deferred_rows_delta == 46
    assert result.checked_non_deferred_rows_delta == 31
    assert result.blocked_rows_delta == 3
    assert result.blocked_non_deferred_rows_delta == 3
    assert result.overall_completion_rate_delta_pp == pytest.approx((63 / 99 - 32 / 70) * 100)
    assert result.non_deferred_completion_rate_delta_pp == pytest.approx((63 / 92 - 32 / 46) * 100)
    assert result.deferral_rate_delta_pp == pytest.approx((7 / 99 - 24 / 70) * 100)
    assert result.non_deferred_blocked_rate_delta_pp == pytest.approx(3 / 92 * 100)


def test_nonconsecutive_comparison():
    result = asyncio.run(read_comparison(date(2025, 7, 31), date(2025, 9, 1)))
    assert result.total_rows_delta == -43
    assert result.blocked_rows_delta == 0
    assert result.blocked_non_deferred_rows_delta == -2
    assert result.non_deferred_blocked_rate_delta_pp == pytest.approx((1 / 37 - 3 / 92) * 100)


@pytest.mark.parametrize(
    "baseline, current, missing",
    [
        (date(2024, 12, 1), date(2025, 6, 1), "baseline"),
        (date(2025, 7, 1), date(2025, 12, 1), "current"),
    ],
)
def test_missing_comparison_month(baseline, current, missing):
    result = asyncio.run(read_comparison(baseline, current))
    assert getattr(result, missing).status == "missing_plan"
    available = result.current if missing == "baseline" else result.baseline
    assert available.status == "available"
    assert available.sources
    deltas = result.model_dump(exclude={"baseline", "current"})
    assert all(value is None for value in deltas.values())


@pytest.mark.parametrize("current", [date(2025, 6, 30), date(2025, 5, 31)])
def test_comparison_requires_increasing_months(current):
    with pytest.raises(ValueError, match="Baseline month must precede current month"):
        asyncio.run(read_comparison(date(2025, 6, 1), current))


def test_comparison_only_nulls_undefined_rates():
    async def check():
        settings = Settings()
        async with await AsyncConnection.connect(
            host=settings.db_socket, dbname=settings.db_name, user=settings.db_user
        ) as conn:
            # Make July entirely deferred in this session only.
            await conn.execute("""
                CREATE TEMP VIEW plan_items AS
                    SELECT snapshot_id, checked, deferred OR snapshot_id = 7 AS deferred,
                           annotations
                    FROM public.plan_items
            """)
            result = await compare_periods(conn, date(2025, 6, 1), date(2025, 7, 1))
            assert result.non_deferred_rows_delta == -46
            assert result.checked_non_deferred_rows_delta == -32
            assert result.non_deferred_completion_rate_delta_pp is None
            assert result.non_deferred_blocked_rate_delta_pp is None
            assert result.overall_completion_rate_delta_pp == pytest.approx((63 / 99 - 32 / 70) * 100)
            assert result.deferral_rate_delta_pp == pytest.approx((1 - 24 / 70) * 100)

    asyncio.run(check())


def test_missing_month_has_no_counts():
    result = asyncio.run(read_month(date(2025, 12, 1)))
    assert result.status == "missing_plan"
    assert result.sources == []
    assert result.total_rows is None
    assert result.overall_completion_rate is None


def test_july_links_do_not_multiply_or_drop_observations():
    async def check():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            july = await get_monthly_metrics(conn, date(2025, 7, 1))
            cursor = await conn.execute(
                """
                SELECT count(*), count(DISTINCT i.id), count(*) FILTER (WHERE l.id IS NULL)
                FROM plan_items i LEFT JOIN plan_item_links l ON l.plan_item_id = i.id
                WHERE i.snapshot_id = %s
                """,
                (july.sources[0].snapshot_id,),
            )
            joined, distinct, unlinked = await cursor.fetchone()
            assert joined > distinct and unlinked > 0
            assert july.total_rows == distinct == 99

    asyncio.run(check())


def test_unrelated_repository_does_not_change_monthly_metrics():
    async def check():
        settings = Settings()
        async with await AsyncConnection.connect(
            host=settings.db_socket, dbname=settings.db_name, user=settings.db_user
        ) as conn:
            june = date(2025, 6, 1)
            expected = await get_monthly_metrics(conn, june)
            # Reuse July's extracted rows as a second repository's June plan.
            await conn.execute("""
                CREATE TEMP VIEW iteration_plans AS
                    SELECT id, repository, source_url FROM public.iteration_plans
                    WHERE issue_number = 251551
                    UNION ALL
                    SELECT id, 'other/vscode', 'https://github.com/other/vscode/issues/1'
                    FROM public.iteration_plans WHERE issue_number = 255701;
                CREATE TEMP VIEW plan_snapshots AS
                    SELECT id, plan_id, DATE '2025-06-01' AS period, observed_at, content_hash
                    FROM public.plan_snapshots;
            """)
            assert await get_monthly_metrics(conn, june) == expected

    asyncio.run(check())


def test_snapshot_selection_and_zero_denominators():
    async def check():
        settings = Settings()
        # Connection-local views shadow the baseline without touching its rows.
        async with await AsyncConnection.connect(
            host=settings.db_socket, dbname=settings.db_name, user=settings.db_user
        ) as conn:
            await conn.execute("""
                CREATE TEMP VIEW iteration_plans AS
                    SELECT id, 'microsoft/vscode'::text AS repository,
                           'https://example.org/plans/' || id AS source_url
                    FROM generate_series(1, 4) AS plans(id);
                CREATE TEMP VIEW plan_snapshots AS
                SELECT id, plan_id, period, observed_at, 'test'::text AS content_hash
                FROM (VALUES
                    (11, 1, DATE '2024-01-01', TIMESTAMPTZ '2024-02-01 UTC'),
                    (12, 1, DATE '2024-02-01', TIMESTAMPTZ '2024-02-01 UTC'),
                    (13, 2, DATE '2024-02-01', TIMESTAMPTZ '2024-02-02 UTC'),
                    (14, 2, DATE '2024-02-01', TIMESTAMPTZ '2024-02-01 UTC'),
                    (15, 3, DATE '2024-03-01', TIMESTAMPTZ '2024-03-01 UTC'),
                    (16, 4, DATE '2024-04-01', TIMESTAMPTZ '2024-04-01 UTC')
                ) AS v(id, plan_id, period, observed_at);
                CREATE TEMP VIEW snapshot_extractions AS
                    SELECT id AS snapshot_id, 'test'::text AS parser_version
                    FROM plan_snapshots WHERE id <> 16;
                CREATE TEMP VIEW plan_items AS
                    SELECT id AS snapshot_id, true AS checked, true AS deferred,
                           ARRAY['blocked'] AS annotations
                    FROM plan_snapshots WHERE id <> 15;
            """)
            january = await get_monthly_metrics(conn, date(2024, 1, 1))
            assert january.status == "missing_plan"

            february = await get_monthly_metrics(conn, date(2024, 2, 1))
            assert [s.snapshot_id for s in february.sources] == [12, 13]
            assert february.total_rows == february.checked_rows == 2
            assert february.overall_completion_rate == february.deferral_rate == 1
            assert february.non_deferred_rows == february.checked_non_deferred_rows == 0
            assert february.blocked_rows == 2
            assert february.blocked_non_deferred_rows == 0
            assert february.non_deferred_completion_rate is None
            assert february.non_deferred_blocked_rate is None

            march = await get_monthly_metrics(conn, date(2024, 3, 1))
            assert march.status == "available"
            assert march.total_rows == march.checked_rows == 0
            assert march.overall_completion_rate is None
            assert march.deferral_rate is None

            comparison = await compare_periods(conn, february.month, march.month)
            assert comparison.total_rows_delta == -2
            assert comparison.overall_completion_rate_delta_pp is None
            assert comparison.deferral_rate_delta_pp is None

            april = await get_monthly_metrics(conn, date(2024, 4, 1))
            assert april.status == "missing_extraction"
            assert april.total_rows is None

    asyncio.run(check())
