import os

from sqlalchemy import URL, create_engine, text


MIN_CONCURRENCY_LIMIT = 1
MAX_CONCURRENCY_LIMIT = 16


def task_concurrency_limit(default: int = 1) -> int:
    raw = os.environ.get("TASK_CONCURRENCY_LIMIT")
    if raw is None or not str(raw).strip():
        return max(MIN_CONCURRENCY_LIMIT, min(MAX_CONCURRENCY_LIMIT, default))
    try:
        parsed = int(str(raw).strip())
    except ValueError:
        parsed = default
    return max(MIN_CONCURRENCY_LIMIT, min(MAX_CONCURRENCY_LIMIT, parsed))


def make_engine():
    url = URL.create(
        "mysql+pymysql",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.environ.get("DB_HOST", "mysql"),
        database=os.environ.get("DB_NAME", "drawings"),
        query={"charset": "utf8mb4"},
    )
    limit = task_concurrency_limit()
    return create_engine(
        url,
        isolation_level="READ COMMITTED",
        pool_pre_ping=True,
        pool_size=2 * limit + 2,
        max_overflow=5,
        connect_args={"max_allowed_packet": 256 * 1024 * 1024},
    )


engine = make_engine()


def one(conn, sql, **params):
    return conn.execute(text(sql), params).mappings().first()


def rows(conn, sql, **params):
    return list(conn.execute(text(sql), params).mappings())
