import os
import subprocess
import sys
import uuid
from pathlib import Path

import pymysql
import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError


def _temp_engine(db_name: str):
    url = URL.create(
        "mysql+pymysql",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.environ.get("DB_HOST", "mysql"),
        database=db_name,
        query={"charset": "utf8mb4"},
    )
    return create_engine(url, isolation_level="READ COMMITTED", pool_pre_ping=True)


def _alembic(backend_dir: Path, db_name: str, *args: str):
    env = {**os.environ, "DB_NAME": db_name}
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(backend_dir),
        env=env,
        check=True,
    )


def test_016_worker_concurrency_migration_idempotent_and_downgrade():
    tmp_db = "drawings_mig016_test_" + uuid.uuid4().hex
    root_conn = pymysql.connect(
        host=os.environ.get("DB_HOST", "mysql"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        charset="utf8mb4",
    )
    try:
        with root_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE `{tmp_db}` CHARACTER SET utf8mb4")
        root_conn.commit()

        backend_dir = Path(__file__).resolve().parents[1]
        tmp_eng = _temp_engine(tmp_db)
        try:
            _alembic(backend_dir, tmp_db, "upgrade", "015_task_supplements")
            _alembic(backend_dir, tmp_db, "upgrade", "016_worker_concurrency")
            # Re-running migration must remain idempotent
            _alembic(backend_dir, tmp_db, "upgrade", "head")

            with tmp_eng.begin() as conn:
                cols = {
                    r["COLUMN_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'platform_setting'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert {"id", "max_concurrent_tasks", "updated_by", "updated_at"}.issubset(cols)

                row = conn.execute(
                    text("SELECT id, max_concurrent_tasks, updated_by, updated_at FROM platform_setting WHERE id = 1")
                ).mappings().first()
                assert row is not None
                assert int(row["id"]) == 1
                assert int(row["max_concurrent_tasks"]) == 2
                assert row["updated_by"] is None
                assert row["updated_at"] is not None

            # Singleton & range CHECK constraints
            with pytest.raises((IntegrityError, OperationalError)):
                with tmp_eng.begin() as conn:
                    conn.execute(text("INSERT INTO platform_setting (id, max_concurrent_tasks) VALUES (2, 2)"))

            with pytest.raises((IntegrityError, OperationalError)):
                with tmp_eng.begin() as conn:
                    conn.execute(text("UPDATE platform_setting SET max_concurrent_tasks = 0 WHERE id = 1"))

            with pytest.raises((IntegrityError, OperationalError)):
                with tmp_eng.begin() as conn:
                    conn.execute(text("UPDATE platform_setting SET max_concurrent_tasks = 17 WHERE id = 1"))

            # Downgrade drops platform_setting cleanly
            _alembic(backend_dir, tmp_db, "downgrade", "015_task_supplements")
            with tmp_eng.connect() as conn:
                exists = conn.execute(
                    text(
                        """SELECT 1 FROM INFORMATION_SCHEMA.TABLES
                           WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'platform_setting'"""
                    ),
                    {"db": tmp_db},
                ).first()
                assert exists is None

            # Can upgrade again after downgrade
            _alembic(backend_dir, tmp_db, "upgrade", "016_worker_concurrency")
            with tmp_eng.connect() as conn:
                val = conn.execute(
                    text("SELECT max_concurrent_tasks FROM platform_setting WHERE id = 1")
                ).scalar()
                assert int(val) == 2
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
