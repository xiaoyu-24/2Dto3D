import hashlib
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


def test_018_external_research_migration_idempotent_and_downgrade():
    tmp_db = "drawings_mig018_test_" + uuid.uuid4().hex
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
            _alembic(backend_dir, tmp_db, "upgrade", "017_approved_library")
            _alembic(backend_dir, tmp_db, "upgrade", "018_external_research")
            _alembic(backend_dir, tmp_db, "upgrade", "019_version_item_review")
            with tmp_eng.connect() as conn:
                assert {"version_id", "item_id", "decision", "reviewed_by", "reviewed_at", "note", "revision_token"} <= _table_columns(conn, tmp_db, "version_item_review")
                assert conn.execute(text("SELECT COUNT(*) FROM version_item_review")).scalar() == 0
            _alembic(backend_dir, tmp_db, "downgrade", "018_external_research")
            with tmp_eng.connect() as conn:
                assert not _table_exists(conn, tmp_db, "version_item_review")
                assert _table_exists(conn, tmp_db, "external_evidence_cache")
            # Re-running upgrade to head must remain idempotent
            _alembic(backend_dir, tmp_db, "upgrade", "head")

            with tmp_eng.connect() as conn:
                mp_cols = _table_columns(conn, tmp_db, "project_model_profile")
                assert {"web_search_mode", "web_search_probed_at"}.issubset(mp_cols)

                ps_cols = _table_columns(conn, tmp_db, "platform_setting")
                assert {
                    "external_research_enabled",
                    "research_profile_id",
                    "research_allowed_domains_json",
                    "research_max_searches",
                    "research_max_fetches",
                    "research_archive_fetch",
                    "research_cache_ttl_days",
                }.issubset(ps_cols)

                ps_row = conn.execute(
                    text(
                        """SELECT external_research_enabled, research_profile_id,
                                  research_allowed_domains_json, research_max_searches,
                                  research_max_fetches, research_archive_fetch,
                                  research_cache_ttl_days
                           FROM platform_setting WHERE id=1"""
                    )
                ).mappings().first()
                assert ps_row is not None
                assert int(ps_row["external_research_enabled"]) == 0
                assert ps_row["research_profile_id"] is None
                assert ps_row["research_allowed_domains_json"] is not None
                assert int(ps_row["research_max_searches"]) == 3
                assert int(ps_row["research_max_fetches"]) == 5
                assert int(ps_row["research_archive_fetch"]) == 1
                assert int(ps_row["research_cache_ttl_days"]) == 180

                assert _table_exists(conn, tmp_db, "external_evidence_cache")
                ec_cols = _table_columns(conn, tmp_db, "external_evidence_cache")
                assert {"cache_key", "part_number", "manufacturer", "snapshot_sha", "created_at", "expires_at"}.issubset(ec_cols)

                assert _table_exists(conn, tmp_db, "external_archive_blob")
                ea_cols = _table_columns(conn, tmp_db, "external_archive_blob")
                assert {"snapshot_sha", "url_sha", "blob_sha", "content_type", "byte_count"}.issubset(ea_cols)

                dr_cols = _table_columns(conn, tmp_db, "dynamic_run")
                assert {"external_research_sha", "refresh_external"}.issubset(dr_cols)

            # Verify FK inserts work cleanly
            snap_bytes = b'{"schema":"external-research-v1"}'
            snap_sha = hashlib.sha256(snap_bytes).digest()
            arch_bytes = b"%PDF-1.7 test"
            arch_sha = hashlib.sha256(arch_bytes).digest()
            ckey = hashlib.sha256(b"cache-key-018").digest()
            usha = hashlib.sha256(b"https://www.te.com/doc.pdf").digest()
            with tmp_eng.begin() as conn:
                conn.execute(
                    text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, :n, :b)"),
                    {"s": snap_sha, "n": len(snap_bytes), "b": snap_bytes},
                )
                conn.execute(
                    text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, :n, :b)"),
                    {"s": arch_sha, "n": len(arch_bytes), "b": arch_bytes},
                )
                conn.execute(
                    text(
                        """INSERT INTO external_evidence_cache
                           (cache_key, part_number, manufacturer, snapshot_sha, expires_at)
                           VALUES (:ck, 'M12-08', 'TE', :sha, DATE_ADD(UTC_TIMESTAMP(6), INTERVAL 180 DAY))"""
                    ),
                    {"ck": ckey, "sha": snap_sha},
                )
                conn.execute(
                    text(
                        """INSERT INTO external_archive_blob
                           (snapshot_sha, url_sha, blob_sha, content_type, byte_count)
                           VALUES (:snap, :usha, :bsha, 'application/pdf', :cnt)"""
                    ),
                    {"snap": snap_sha, "usha": usha, "bsha": arch_sha, "cnt": len(arch_bytes)},
                )

            # Downgrade cleanly removes all 018 tables, FKs, and columns
            _alembic(backend_dir, tmp_db, "downgrade", "017_approved_library")
            with tmp_eng.connect() as conn:
                assert not _table_exists(conn, tmp_db, "external_archive_blob")
                assert not _table_exists(conn, tmp_db, "external_evidence_cache")
                assert "web_search_mode" not in _table_columns(conn, tmp_db, "project_model_profile")
                assert "external_research_enabled" not in _table_columns(conn, tmp_db, "platform_setting")
                assert "external_research_sha" not in _table_columns(conn, tmp_db, "dynamic_run")
                assert "refresh_external" not in _table_columns(conn, tmp_db, "dynamic_run")

            # Can re-upgrade cleanly
            _alembic(backend_dir, tmp_db, "upgrade", "018_external_research")
            with tmp_eng.connect() as conn:
                assert _table_exists(conn, tmp_db, "external_evidence_cache")
                assert _table_exists(conn, tmp_db, "external_archive_blob")
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
