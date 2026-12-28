-- Applied after the baseline and on Make startup for pre-existing volumes.
BEGIN;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'plantrace_reader') THEN
        CREATE ROLE plantrace_reader LOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'plantrace_fixture') THEN
        CREATE ROLE plantrace_fixture LOGIN;
    END IF;
    IF NOT pg_has_role('plantrace_fixture', 'plantrace_reader', 'MEMBER') THEN
        GRANT plantrace_reader TO plantrace_fixture;
    END IF;
END $$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE TEMPORARY ON DATABASE plantrace FROM PUBLIC;
GRANT CONNECT ON DATABASE plantrace TO plantrace_reader;
GRANT USAGE ON SCHEMA public TO plantrace_reader;
GRANT SELECT ON public.iteration_plans, public.plan_snapshots, public.snapshot_extractions,
    public.plan_items, public.plan_item_links, public.work_items, public.work_item_snapshots,
    public.work_item_events, public.work_item_sync_state TO plantrace_reader;
ALTER ROLE plantrace_reader SET default_transaction_read_only = on;

-- Only synthetic analytics fixtures need temporary views.
GRANT TEMPORARY ON DATABASE plantrace TO plantrace_fixture;
COMMIT;
