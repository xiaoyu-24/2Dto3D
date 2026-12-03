import os
import subprocess
import sys
import uuid
from pathlib import Path

import pymysql
import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import IntegrityError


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


def _alembic_upgrade(backend_dir: Path, db_name: str, rev: str):
    env = {**os.environ, "DB_NAME": db_name}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", rev],
        cwd=str(backend_dir),
        env=env,
        check=True,
    )


def test_014_reading_spec_and_independent_checks_migration_idempotent_and_fks():
    """RED->GREEN test: 014 adds reading_sha/reading_version/review_diff_sha, indexes, and FKs."""
    tmp_db = "drawings_mig014_test_" + uuid.uuid4().hex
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
            _alembic_upgrade(backend_dir, tmp_db, "013_reviewer_model")
            with tmp_eng.begin() as conn:
                ws_id = int(conn.execute(text("SELECT id FROM project LIMIT 1")).scalar())
                uid = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('mig14', 'h', TRUE)")
                ).lastrowid
                sha_src = b"\x21" * 32
                sha_read = b"\x22" * 32
                sha_diff = b"\x23" * 32
                for s, body in ((sha_src, b"src"), (sha_read, b'{"v":1}'), (sha_diff, b'{"d":1}')):
                    conn.execute(
                        text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, :n, :b)"),
                        {"s": s, "n": len(body), "b": body},
                    )
                bid = conn.execute(
                    text("INSERT INTO upload_batch (project_id, user_id, request_key) VALUES (:p, :u, :k)"),
                    {"p": ws_id, "u": uid, "k": b"mig14-batch"},
                ).lastrowid
                sid = conn.execute(
                    text(
                        """INSERT INTO source_file (batch_id, client_file_key, filename, sha, selection_json, state)
                           VALUES (:b, :k, 'p.png', :s, '{}', 'accepted')"""
                    ),
                    {"b": bid, "k": b"mig14-file", "s": sha_src},
                ).lastrowid
                tid = conn.execute(
                    text(
                        "INSERT INTO product_task (source_id, scope_key, state, budget_cny) "
                        "VALUES (:s, 'file', 'queued', 10)"
                    ),
                    {"s": sid},
                ).lastrowid
                conn.execute(
                    text(
                        """INSERT INTO dynamic_run (task_id, project_id, steps_json)
                           VALUES (:t, :p, '[]')"""
                    ),
                    {"t": tid, "p": ws_id},
                )

            _alembic_upgrade(backend_dir, tmp_db, "014_reading_spec_verify")
            # Re-run head to confirm idempotency
            _alembic_upgrade(backend_dir, tmp_db, "head")

            with tmp_eng.begin() as conn:
                run_cols = {
                    r["COLUMN_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'dynamic_run'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert {"reading_sha", "reading_version", "review_diff_sha"}.issubset(run_cols)

                run_idx = {
                    r["INDEX_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'dynamic_run'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert {"idx_dynamic_run_reading_sha", "idx_dynamic_run_review_diff_sha"}.issubset(run_idx)

                run_fks = {
                    r["CONSTRAINT_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT CONSTRAINT_NAME FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'dynamic_run'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert {"fk_dynamic_run_reading_sha", "fk_dynamic_run_review_diff_sha"}.issubset(run_fks)

                existing = conn.execute(
                    text("SELECT reading_sha, reading_version, review_diff_sha FROM dynamic_run WHERE task_id = :t"),
                    {"t": tid},
                ).mappings().first()
                assert existing["reading_sha"] is None
                assert int(existing["reading_version"]) == 0
                assert existing["review_diff_sha"] is None

                # Valid FKs succeed
                conn.execute(
                    text(
                        """UPDATE dynamic_run
                           SET reading_sha = :rs, reading_version = 1, review_diff_sha = :ds
                           WHERE task_id = :t"""
                    ),
                    {"rs": sha_read, "ds": sha_diff, "t": tid},
                )

            with pytest.raises(IntegrityError):
                with tmp_eng.begin() as conn:
                    conn.execute(
                        text("UPDATE dynamic_run SET reading_sha = :bad WHERE task_id = :t"),
                        {"bad": b"\x99" * 32, "t": tid},
                    )
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
