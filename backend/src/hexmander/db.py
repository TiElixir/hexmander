import psycopg
from psycopg_pool import ConnectionPool

from hexmander.config import get_settings


def connect(autocommit: bool = False) -> psycopg.Connection:
    return psycopg.connect(get_settings().database_url, autocommit=autocommit)


def make_pool() -> ConnectionPool:
    return ConnectionPool(get_settings().database_url, min_size=1, max_size=8, open=False)
