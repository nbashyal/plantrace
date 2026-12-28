import asyncio
from datetime import date

import pytest
from psycopg import AsyncConnection

from app.config import Settings
from app.db import create_pool
from app.services.analytics import compare_periods, get_monthly_metrics, get_recurring_targets


async def read_month(month):
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        return await get_monthly_metrics(conn, month)


async def read_comparison(baseline, current):
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        return await compare_periods(conn, baseline, current)


async def read_recurrence(month):
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        return await get_recurring_targets(conn, month)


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
            host=settings.db_socket, dbname=settings.db_name, user="plantrace_fixture"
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
            host=settings.db_socket, dbname=settings.db_name, user="plantrace_fixture"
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
            host=settings.db_socket, dbname=settings.db_name, user="plantrace_fixture"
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


@pytest.mark.parametrize(
    "month, current, previous, recurring, new",
    [
        (1, 54, None, None, None),
        (2, 52, 54, 21, 31),
        (3, 42, 52, 20, 22),
        (4, 57, 42, 20, 37),
        (5, 72, 57, 20, 52),
        (6, 69, 72, 30, 39),
        (7, 92, 69, 20, 72),
        (8, 96, 92, 32, 64),
        (9, 51, 96, 46, 5),
        (10, 86, 51, 35, 51),
        (11, 66, 86, 28, 38),
    ],
)
def test_recurrence_matches_independent_sql(month, current, previous, recurring, new):
    result = asyncio.run(read_recurrence(date(2025, month, 17)))
    assert result.current_month == date(2025, month, 1)
    assert result.current_status == "available"
    assert result.current_target_count == current
    assert result.previous_target_count == previous
    assert result.recurring_target_count == recurring
    assert result.newly_referenced_target_count == new
    if previous is None:
        assert result.previous_month == date(2024, 12, 1)
        assert result.previous_status == "missing_plan"
        assert result.previous_sources == []
        assert result.recurring_targets is None
        assert result.recurrence_rate is None
    else:
        assert result.previous_month == date(2025, month - 1, 1)
        assert result.previous_status == "available"
        assert result.recurrence_rate == recurring / current
        keys = [(t.owner, t.repository, t.number) for t in result.recurring_targets]
        assert keys == sorted(set(keys))
        assert len(keys) == recurring


def test_september_recurrence_provenance():
    result = asyncio.run(read_recurrence(date(2025, 9, 1)))
    assert result.current_sources == asyncio.run(read_month(date(2025, 9, 1))).sources
    assert result.previous_sources == asyncio.run(read_month(date(2025, 8, 1))).sources
    target = next(
        t for t in result.recurring_targets
        if (t.owner, t.repository, t.number) == ("microsoft", "vscode", 248725)
    )
    assert [(r.snapshot_id, r.line_number) for r in target.previous_references] == [(8, 189)]
    assert [(r.snapshot_id, r.line_number) for r in target.current_references] == [(9, 108)]
    assert any(t.repository != "vscode" for t in result.recurring_targets)


def test_recurrence_deduplicates_targets_but_retains_each_source_line():
    async def check():
        settings = Settings()
        async with await AsyncConnection.connect(
            host=settings.db_socket, dbname=settings.db_name, user="plantrace_fixture"
        ) as conn:
            await conn.execute("""
                CREATE TEMP VIEW iteration_plans AS
                    SELECT id, 'https://example.org/' || id AS source_url,
                           CASE WHEN id = 4 THEN 'other/plan' ELSE 'microsoft/vscode' END AS repository
                    FROM generate_series(1, 4) AS plans(id);
                CREATE TEMP VIEW plan_snapshots AS
                    SELECT id, id AS plan_id, 'test' AS content_hash, now() AS observed_at,
                           CASE WHEN id = 1 THEN DATE '2024-12-01' ELSE DATE '2025-01-01' END AS period
                    FROM iteration_plans;
                CREATE TEMP VIEW snapshot_extractions AS
                    SELECT id AS snapshot_id, 'test' AS parser_version FROM plan_snapshots;
                CREATE TEMP VIEW plan_items AS
                    SELECT * FROM (VALUES (1,1,10), (2,2,20), (3,2,21), (4,3,30), (5,4,40))
                        AS i(id, snapshot_id, line_number);
                CREATE TEMP VIEW work_items AS
                    SELECT * FROM (VALUES (1,'a','tools',7), (2,'a','editor',7),
                                          (3,'b','tools',7), (4,'x','unrelated',8))
                        AS w(id, owner, repository, number);
                CREATE TEMP VIEW plan_item_links AS
                    SELECT * FROM (VALUES (1,1), (1,2), (2,1), (2,1), (3,1), (4,1), (4,3), (5,4))
                        AS l(plan_item_id, work_item_id);
            """)
            result = await get_recurring_targets(conn, date(2025, 1, 5))
            assert result.previous_target_count == result.current_target_count == 2
            assert result.recurring_target_count == result.newly_referenced_target_count == 1
            assert result.recurrence_rate == 0.5
            assert [s.snapshot_id for s in result.current_sources] == [2, 3]
            (target,) = result.recurring_targets
            assert (target.owner, target.repository, target.number) == ("a", "tools", 7)
            assert [(r.snapshot_id, r.line_number) for r in target.current_references] == [
                (2, 20), (2, 21), (3, 30)
            ]

    asyncio.run(check())


def test_recurrence_coverage_gaps_and_empty_targets():
    async def check():
        settings = Settings()
        async with await AsyncConnection.connect(
            host=settings.db_socket, dbname=settings.db_name, user="plantrace_fixture"
        ) as conn:
            await conn.execute("""
                CREATE TEMP VIEW plan_snapshots AS
                    SELECT * FROM public.plan_snapshots WHERE period <> DATE '2025-02-01';
                CREATE TEMP VIEW snapshot_extractions AS
                    SELECT * FROM public.snapshot_extractions WHERE snapshot_id <> 4;
                CREATE TEMP VIEW plan_item_links AS
                    SELECT l.* FROM public.plan_item_links l
                    JOIN public.plan_items i ON i.id = l.plan_item_id WHERE i.snapshot_id <> 6;
            """)
            for month, status in [(2, "missing_plan"), (4, "missing_extraction")]:
                missing = await get_recurring_targets(conn, date(2025, month, 1))
                assert missing.current_status == status
                assert missing.current_target_count is None
                assert missing.previous_target_count is not None
                following = await get_recurring_targets(conn, date(2025, month + 1, 1))
                assert following.previous_status == status
                assert following.previous_target_count is None
                assert following.current_target_count is not None
                for result in (missing, following):
                    assert result.recurrence_rate is None
                    assert result.recurring_target_count is None
                    assert result.newly_referenced_target_count is None
                    assert result.recurring_targets is None

            june = await get_recurring_targets(conn, date(2025, 6, 1))
            assert june.current_status == "available"
            assert june.current_target_count == june.recurring_target_count == 0
            assert june.newly_referenced_target_count == 0
            assert june.recurrence_rate is None
            assert june.recurring_targets == []

            july = await get_recurring_targets(conn, date(2025, 7, 1))
            assert july.previous_target_count == july.recurring_target_count == 0
            assert july.newly_referenced_target_count == july.current_target_count == 92
            assert july.recurrence_rate == 0

    asyncio.run(check())
