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


def test_013_reviewer_model_migration_idempotent_and_fk_set_null():
    """RED->GREEN test: 013 adds reviewer columns, index, FK ON DELETE SET NULL and preserves snapshots."""
    tmp_db = "drawings_mig013_test_" + uuid.uuid4().hex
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
            _alembic_upgrade(backend_dir, tmp_db, "012_single_workspace")
            with tmp_eng.begin() as conn:
                ws_id = int(conn.execute(text("SELECT id FROM project LIMIT 1")).scalar())
                uid = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('mig13', 'h', TRUE)")
                ).lastrowid
                sha_src = b"\x11" * 32
                conn.execute(
                    text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, 4, :b)"),
                    {"s": sha_src, "b": b"1234"},
                )
                bid = conn.execute(
                    text("INSERT INTO upload_batch (project_id, user_id, request_key) VALUES (:p, :u, :k)"),
                    {"p": ws_id, "u": uid, "k": b"mig13-batch"},
                ).lastrowid
                sid = conn.execute(
                    text(
                        """INSERT INTO source_file (batch_id, client_file_key, filename, sha, selection_json, state)
                           VALUES (:b, :k, 'p.png', :s, '{}', 'accepted')"""
                    ),
                    {"b": bid, "k": b"mig13-file", "s": sha_src},
                ).lastrowid
                tid = conn.execute(
                    text(
                        "INSERT INTO product_task (source_id, scope_key, state, budget_cny) "
                        "VALUES (:s, 'file', 'queued', 10)"
                    ),
                    {"s": sid},
                ).lastrowid
                p_mod = conn.execute(
                    text(
                        """INSERT INTO project_model_profile
                           (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                           VALUES (:p, 'MainGPT', 'openai', 'openai', 'https://api.openai.com/v1', 'gpt-6.2-astra', TRUE, TRUE)"""
                    ),
                    {"p": ws_id},
                ).lastrowid
                p_rev = conn.execute(
                    text(
                        """INSERT INTO project_model_profile
                           (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                           VALUES (:p, 'DeepSeekRev', 'deepseek', 'anthropic', 'https://api.deepseek.com/anthropic', 'deepseek-flash', FALSE, TRUE)"""
                    ),
                    {"p": ws_id},
                ).lastrowid
                conn.execute(
                    text(
                        """INSERT INTO dynamic_run (task_id, project_id, profile_id, provider_name, steps_json)
                           VALUES (:t, :p, :pid, 'MainGPT', '[]')"""
                    ),
                    {"t": tid, "p": ws_id, "pid": p_mod},
                )

            _alembic_upgrade(backend_dir, tmp_db, "013_reviewer_model")
            # Second upgrade must remain idempotent
            _alembic_upgrade(backend_dir, tmp_db, "head")

            with tmp_eng.begin() as conn:
                prof_cols = {
                    r["COLUMN_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'project_model_profile'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert "is_default_reviewer" in prof_cols

                prof_idx = {
                    r["INDEX_NAME"]
                    for r in conn.execute(
                        text(
                            """SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS
                               WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'project_model_profile'"""
                        ),
                        {"db": tmp_db},
                    ).mappings()
                }
                assert "idx_project_default_reviewer" in prof_idx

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
                assert {
                    "reviewer_profile_id",
                    "reviewer_provider_name",
                    "reviewer_model_protocol",
                    "reviewer_model_name",
                }.issubset(run_cols)

                conn.execute(
                    text("UPDATE project_model_profile SET is_default_reviewer = TRUE WHERE id = :id"),
                    {"id": p_rev},
                )
                conn.execute(
                    text(
                        """UPDATE dynamic_run SET
                           reviewer_profile_id = :rid,
                           reviewer_provider_name = 'DeepSeekRev',
                           reviewer_model_protocol = 'anthropic',
                           reviewer_model_name = 'deepseek-flash'
                           WHERE task_id = :t"""
                    ),
                    {"rid": p_rev, "t": tid},
                )
                # Deleting the reviewer profile triggers ON DELETE SET NULL while keeping snapshot text columns
                conn.execute(text("DELETE FROM project_model_profile WHERE id = :id"), {"id": p_rev})
                after = conn.execute(
                    text(
                        """SELECT reviewer_profile_id, reviewer_provider_name, reviewer_model_protocol, reviewer_model_name
                           FROM dynamic_run WHERE task_id = :t"""
                    ),
                    {"t": tid},
                ).mappings().first()
                assert after["reviewer_profile_id"] is None
                assert after["reviewer_provider_name"] == "DeepSeekRev"
                assert after["reviewer_model_protocol"] == "anthropic"
                assert after["reviewer_model_name"] == "deepseek-flash"
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
