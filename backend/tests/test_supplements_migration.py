import os
import subprocess
import sys
import uuid
from pathlib import Path

import pymysql
from sqlalchemy import URL, create_engine, text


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


def test_015_task_supplements_migration_idempotent_and_cascade():
    tmp_db = "drawings_mig015_test_" + uuid.uuid4().hex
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
            _alembic_upgrade(backend_dir, tmp_db, "014_reading_spec_verify")
            with tmp_eng.begin() as conn:
                ws_id = int(conn.execute(text("SELECT id FROM project LIMIT 1")).scalar())
                uid = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('mig15', 'h', TRUE)")
                ).lastrowid
                sha_src = b"\x22" * 32
                sha_att = b"\x33" * 32
                conn.execute(
                    text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, 4, :b)"),
                    {"s": sha_src, "b": b"1234"},
                )
                conn.execute(
                    text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, 5, :b)"),
                    {"s": sha_att, "b": b"56789"},
                )
                bid = conn.execute(
                    text("INSERT INTO upload_batch (project_id, user_id, request_key) VALUES (:p, :u, :k)"),
                    {"p": ws_id, "u": uid, "k": b"mig15-batch"},
                ).lastrowid
                sid = conn.execute(
                    text(
                        """INSERT INTO source_file (batch_id, client_file_key, filename, sha, selection_json, state)
                           VALUES (:b, :k, 'p.png', :s, '{}', 'accepted')"""
                    ),
                    {"b": bid, "k": b"mig15-file", "s": sha_src},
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

            _alembic_upgrade(backend_dir, tmp_db, "015_task_supplements")
            # Re-running migration must remain idempotent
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
                assert "user_notes" in run_cols

                att_cols = {
                    r["COLUMN_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'dynamic_attachment'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert {
                    "id",
                    "task_id",
                    "sha",
                    "filename",
                    "source_kind",
                    "note",
                    "sort_order",
                    "created_by",
                    "created_at",
                }.issubset(att_cols)

                conn.execute(
                    text("UPDATE dynamic_run SET user_notes = '法兰宽度按 12.5mm' WHERE task_id = :t"),
                    {"t": tid},
                )
                conn.execute(
                    text(
                        """INSERT INTO dynamic_attachment (task_id, sha, filename, source_kind, note, sort_order, created_by)
                           VALUES (:t, :s, 'spec.png', 'png', '规格表', 0, :u)"""
                    ),
                    {"t": tid, "s": sha_att, "u": uid},
                )
                assert int(
                    conn.execute(
                        text("SELECT COUNT(*) FROM dynamic_attachment WHERE task_id = :t"),
                        {"t": tid},
                    ).scalar()
                ) == 1

                # Deleting dynamic_run then product_task cascades to dynamic_attachment
                conn.execute(text("DELETE FROM dynamic_run WHERE task_id = :t"), {"t": tid})
                conn.execute(text("DELETE FROM product_task WHERE id = :t"), {"t": tid})
                assert int(
                    conn.execute(
                        text("SELECT COUNT(*) FROM dynamic_attachment WHERE task_id = :t"),
                        {"t": tid},
                    ).scalar()
                ) == 0
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
