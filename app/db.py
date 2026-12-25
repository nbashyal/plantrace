from psycopg_pool import AsyncConnectionPool

from app.config import Settings


def create_pool(settings: Settings) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        open=False,
        min_size=0,
        max_size=settings.pool_size,
        timeout=settings.ready_timeout,
        kwargs={
            "host": settings.db_socket,
            "dbname": settings.db_name,
            "user": settings.db_user,
            "autocommit": True,
            "options": "-c default_transaction_read_only=on",
        },
    )
