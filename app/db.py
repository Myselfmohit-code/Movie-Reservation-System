from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config

pool = ConnectionPool(
    config.DATABASE_URL,
    min_size=1,
    max_size=20,
    open=False,
    kwargs={"row_factory": dict_row},
)


@contextmanager
def transaction():
    """One connection, one transaction: commits on success, rolls back on any exception.

    Endpoints use this explicitly so the commit happens before the response is sent.
    """
    with pool.connection() as conn:
        with conn.transaction():
            yield conn
