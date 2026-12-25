-- Expected values come from the isolated PostgreSQL 16 demo source.
-- Hash every column, with deterministic timestamps and primary-key order.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';
SET LOCAL search_path = pg_catalog, public;

DO $verify$
DECLARE
  expected record;
  actual_count bigint;
  actual_hash text;
  seq_value bigint;
  called boolean;
BEGIN
  IF current_setting('server_version_num')::int / 10000 <> 16 THEN
    RAISE EXCEPTION 'Expected PostgreSQL 16';
  END IF;

  FOR expected IN SELECT * FROM (VALUES
      ('iteration_plans', 'id', 11, 11,
       'a67dbffefa2f2b28a6757ebf51bd994c0665c0d6662e8c35b38c52154d2b1466'),
      ('plan_snapshots', 'id', 11, 11,
       'f8cda7cc32dbd027a50372dee67f6a8642e39265dc1f109a5b6eaaefb617e16d'),
      ('snapshot_extractions', 'snapshot_id', 11, NULL,
       '602fdae7cf6f12ee185e411bfb3fad34e60f40fa20dfc292640a83b24d7d7284'),
      ('plan_items', 'id', 799, 799,
       'd917f804c8848eab6fdb50acbd7a5beba343f5b948bdff948137235a7b595c99'),
      ('plan_item_links', 'id', 743, 743,
       '429724d3ca3f0815dabe58174c5f2677ea6e863b1fd73aa6a21d83b7e2eb69bd'),
      ('work_items', 'id', 482, 809,
       'a2246bc6ef08e1b94ce712fe4ac7d821ead03fee607c22c10e65df3da7ba525f'),
      ('work_item_sync_state', 'work_item_id', 8, NULL,
       'ae1420939ddf17717dda44df2cabe229b15b1ec72b553f9d23c097369209004a'),
      ('work_item_snapshots', 'id', 8, 8,
       'f20408ef9b1f39eda21ed193cdeb25ff8405699f18e6e920b5d537e43a104466'),
      ('work_item_events', 'id', 63, 63,
       '6891980a37b9872825f01d4e95a55251b1b61e68d7e668a41c1c0253e174d9d9')
  ) AS source(tbl, pk, row_count, seq, digest)
  LOOP
    EXECUTE format($query$
      SELECT count(*),
             encode(sha256(convert_to(string_agg(to_jsonb(t)::text, E'\n'
                      ORDER BY %I), 'UTF8')), 'hex')
      FROM public.%I AS t
    $query$, expected.pk, expected.tbl) INTO actual_count, actual_hash;

    IF actual_count <> expected.row_count OR actual_hash IS DISTINCT FROM expected.digest THEN
      RAISE EXCEPTION '% differs from baseline (expected % rows, got %, SHA-256 match %)',
        expected.tbl, expected.row_count, actual_count, actual_hash = expected.digest;
    END IF;

    IF expected.seq IS NOT NULL THEN
      EXECUTE format('SELECT last_value, is_called FROM %s',
        pg_get_serial_sequence('public.' || expected.tbl, 'id')::regclass)
        INTO seq_value, called;
      IF seq_value <> expected.seq OR NOT called THEN
        RAISE EXCEPTION 'Unexpected sequence state for %', expected.tbl;
      END IF;
    END IF;
    RAISE NOTICE '% | % rows | verified', expected.tbl, actual_count;
  END LOOP;

  IF (SELECT count(*) FROM pg_tables WHERE schemaname = 'public') <> 9 THEN
    RAISE EXCEPTION 'Expected exactly nine public tables';
  END IF;

  IF NOT (SELECT count(*) = 62 AND bool_and(convalidated)
          AND count(*) FILTER (WHERE contype = 'p') = 9
          AND count(*) FILTER (WHERE contype = 'u') = 4
          AND count(*) FILTER (WHERE contype = 'f') = 10
          AND count(*) FILTER (WHERE contype = 'c') = 39
          FROM pg_constraint WHERE connamespace = 'public'::regnamespace) THEN
    RAISE EXCEPTION 'Unexpected or unvalidated constraints';
  END IF;

  IF NOT (SELECT count(*) = 20 AND bool_and(indisvalid AND indisready)
          FROM pg_index JOIN pg_class ON oid = indexrelid
          WHERE relnamespace = 'public'::regnamespace) THEN
    RAISE EXCEPTION 'Unexpected or invalid indexes';
  END IF;
  RAISE NOTICE 'Baseline verified: 9 tables, 7 identity sequences, 62 constraints, 20 indexes';
END
$verify$;
ROLLBACK;
