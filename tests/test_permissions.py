import psycopg
import pytest

from app.config import Settings


def test_reader_permissions_even_in_read_write_transaction():
    settings = Settings()
    with psycopg.connect(
        host=settings.db_socket, dbname=settings.db_name, user=settings.db_user
    ) as conn:
        assert conn.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
        conn.rollback()
        conn.execute("SET TRANSACTION READ WRITE")
        assert conn.execute("""
            SELECT current_user, has_database_privilege(current_database(), 'CREATE,TEMP'),
                   has_schema_privilege('public', 'CREATE'),
                   pg_has_role('plantrace_fixture', 'MEMBER')
        """).fetchone() == ("plantrace_reader", False, False, False)
        assert conn.execute("""
            SELECT count(*), bool_and(has_table_privilege(oid, 'SELECT')),
                   bool_or(has_table_privilege(oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))
            FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
        """).fetchone() == (9, True, False)
        assert conn.execute("""
            SELECT bool_or(has_sequence_privilege(oid, 'USAGE,UPDATE,SELECT'))
            FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'S'
        """).fetchone() == (False,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE public.plan_items SET checked = checked WHERE false")


def test_socket_does_not_trust_admin_username():
    settings = Settings()
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(host=settings.db_socket, dbname=settings.db_name, user="plantrace")
