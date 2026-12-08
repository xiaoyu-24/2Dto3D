import hashlib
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


def _alembic(backend_dir: Path, db_name: str, *args: str):
    env = {**os.environ, "DB_NAME": db_name}
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(backend_dir),
        env=env,
        check=True,
    )


def _table_columns(conn, db_name: str, table: str) -> set[str]:
    return {
        r["COLUMN_NAME"]
        for r in conn.execute(
            text(
                """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                   WHERE TABLE_SCHEMA = :db AND TABLE_NAME = :tbl"""
            ),
            {"db": db_name, "tbl": table},
        ).mappings()
    }


def _table_exists(conn, db_name: str, table: str) -> bool:
    return (
        conn.execute(
            text(
                """SELECT 1 FROM INFORMATION_SCHEMA.TABLES
                   WHERE TABLE_SCHEMA = :db AND TABLE_NAME = :tbl"""
            ),
            {"db": db_name, "tbl": table},
        ).first()
        is not None
    )


def test_017_approved_library_migration_idempotent_uniqueness_and_downgrade():
    tmp_db = "drawings_mig017_test_" + uuid.uuid4().hex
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
            _alembic(backend_dir, tmp_db, "upgrade", "016_worker_concurrency")
            _alembic(backend_dir, tmp_db, "upgrade", "017_approved_library")
            # Re-running migration must remain idempotent
            _alembic(backend_dir, tmp_db, "upgrade", "head")

            with tmp_eng.connect() as conn:
                le_cols = _table_columns(conn, tmp_db, "library_entry")
                assert {
                    "id",
                    "part_number",
                    "series_key",
                    "drawing_sha",
                    "drawing_version",
                    "source_task_id",
                    "version_id",
                    "reading_sha",
                    "job_code_sha",
                    "html_sha",
                    "step_sha",
                    "report_sha",
                    "geometry_sha",
                    "validation_sha",
                    "pipeline_signature",
                    "status",
                    "active_flag",
                    "approved_by",
                    "approved_at",
                    "approval_note",
                    "revoked_by",
                    "revoked_at",
                    "revoke_reason",
                }.issubset(le_cols)

                sr_cols = _table_columns(conn, tmp_db, "library_series_rule")
                assert {"id", "pattern", "series_key", "note", "created_by", "created_at"}.issubset(sr_cols)

                cl_cols = _table_columns(conn, tmp_db, "reading_correction_log")
                assert {
                    "id",
                    "task_id",
                    "drawing_sha",
                    "part_number",
                    "drawing_version",
                    "trigger",
                    "field_path",
                    "before_json",
                    "after_json",
                    "page",
                    "bbox",
                    "reason",
                    "operator_id",
                    "created_at",
                }.issubset(cl_cols)

                dr_cols = _table_columns(conn, tmp_db, "dynamic_run")
                assert {"library_mode", "library_refs_json", "bypass_library"}.issubset(dr_cols)

            # Verify active uniqueness constraint AND multiple revoked rows allowed for same (part_number, drawing_sha)
            dsha = hashlib.sha256(b"drawing-017").digest()
            rsha = hashlib.sha256(b"reading-017").digest()
            jsha = hashlib.sha256(b"job-017").digest()
            insert_sql = text(
                """INSERT INTO library_entry
                   (part_number, drawing_sha, source_task_id, version_id, reading_sha, job_code_sha,
                    pipeline_signature, status, approved_by, approved_at)
                   VALUES (:pn, :dsha, :tid, :vid, :rsha, :jsha, 'd2d-v1.0', :st, 1, UTC_TIMESTAMP(6))"""
            )
            with tmp_eng.begin() as conn:
                e1 = conn.execute(
                    insert_sql,
                    {"pn": "PN-001", "dsha": dsha, "tid": 1, "vid": 1, "rsha": rsha, "jsha": jsha, "st": "active"},
                ).lastrowid

            # Second active row for same (part_number, drawing_sha) MUST raise IntegrityError
            with pytest.raises(IntegrityError):
                with tmp_eng.begin() as conn:
                    conn.execute(
                        insert_sql,
                        {"pn": "PN-001", "dsha": dsha, "tid": 2, "vid": 2, "rsha": rsha, "jsha": jsha, "st": "active"},
                    )

            # Revoking e1, inserting e2, revoking e2 must BOTH succeed (no duplicate revoked collision)
            with tmp_eng.begin() as conn:
                conn.execute(
                    text("UPDATE library_entry SET status='revoked', revoked_by=1, revoked_at=UTC_TIMESTAMP(6) WHERE id=:id"),
                    {"id": e1},
                )
                e2 = conn.execute(
                    insert_sql,
                    {"pn": "PN-001", "dsha": dsha, "tid": 2, "vid": 2, "rsha": rsha, "jsha": jsha, "st": "active"},
                ).lastrowid
                conn.execute(
                    text("UPDATE library_entry SET status='revoked', revoked_by=1, revoked_at=UTC_TIMESTAMP(6) WHERE id=:id"),
                    {"id": e2},
                )
                cnt = conn.execute(
                    text("SELECT COUNT(*) FROM library_entry WHERE part_number='PN-001' AND status='revoked'")
                ).scalar()
                assert int(cnt) == 2

            # Downgrade removes all 017 tables and columns cleanly
            _alembic(backend_dir, tmp_db, "downgrade", "016_worker_concurrency")
            with tmp_eng.connect() as conn:
                assert not _table_exists(conn, tmp_db, "library_entry")
                assert not _table_exists(conn, tmp_db, "library_series_rule")
                assert not _table_exists(conn, tmp_db, "reading_correction_log")
                dr_cols_after = _table_columns(conn, tmp_db, "dynamic_run")
                assert "library_mode" not in dr_cols_after
                assert "library_refs_json" not in dr_cols_after
                assert "bypass_library" not in dr_cols_after

            # Can upgrade cleanly again after downgrade
            _alembic(backend_dir, tmp_db, "upgrade", "017_approved_library")
            with tmp_eng.connect() as conn:
                assert _table_exists(conn, tmp_db, "library_entry")
                assert _table_exists(conn, tmp_db, "library_series_rule")
                assert _table_exists(conn, tmp_db, "reading_correction_log")
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
