import json

from alembic import op
from sqlalchemy import text

revision = "018_external_research"
down_revision = "017_approved_library"
branch_labels = None
depends_on = None

DEFAULT_RESEARCH_ALLOWED_DOMAINS = [
    "te.com",
    "molex.com",
    "amphenol.com",
    "jst-mfg.com",
    "hirose.com",
    "jae.com",
    "phoenixcontact.com",
    "weidmuller.com",
    "harting.com",
    "binder-connector.com",
    "lemo.com",
    "samtec.com",
    "we-online.com",
    "wago.com",
    "belden.com",
    "lappgroup.com",
    "igus.com",
    "iec.ch",
    "iso.org",
    "ul.com",
]


def _has_table(conn, table: str) -> bool:
    return (
        conn.execute(
            text(
                """SELECT 1 FROM INFORMATION_SCHEMA.TABLES
                   WHERE TABLE_SCHEMA = DATABASE()
                     AND TABLE_NAME = :tbl"""
            ),
            {"tbl": table},
        ).first()
        is not None
    )


def _has_column(conn, table: str, column: str) -> bool:
    return (
        conn.execute(
            text(
                """SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
                   WHERE TABLE_SCHEMA = DATABASE()
                     AND TABLE_NAME = :tbl
                     AND COLUMN_NAME = :col"""
            ),
            {"tbl": table, "col": column},
        ).first()
        is not None
    )


def _has_fk(conn, table: str, constraint_name: str) -> bool:
    return (
        conn.execute(
            text(
                """SELECT 1 FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
                   WHERE TABLE_SCHEMA = DATABASE()
                     AND TABLE_NAME = :tbl
                     AND CONSTRAINT_NAME = :cname
                     AND CONSTRAINT_TYPE = 'FOREIGN KEY'"""
            ),
            {"tbl": table, "cname": constraint_name},
        ).first()
        is not None
    )


def upgrade():
    conn = op.get_bind()

    # 1. project_model_profile
    if not _has_column(conn, "project_model_profile", "web_search_mode"):
        op.execute(
            "ALTER TABLE project_model_profile ADD COLUMN web_search_mode VARCHAR(32) NOT NULL DEFAULT 'none'"
        )
    if not _has_column(conn, "project_model_profile", "web_search_probed_at"):
        op.execute(
            "ALTER TABLE project_model_profile ADD COLUMN web_search_probed_at DATETIME(6) NULL"
        )

    # 2. platform_setting
    if not _has_column(conn, "platform_setting", "external_research_enabled"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN external_research_enabled TINYINT(1) NOT NULL DEFAULT 0"
        )
    if not _has_column(conn, "platform_setting", "research_profile_id"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN research_profile_id BIGINT NULL"
        )
    if not _has_column(conn, "platform_setting", "research_allowed_domains_json"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN research_allowed_domains_json JSON NULL"
        )
    if not _has_column(conn, "platform_setting", "research_max_searches"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN research_max_searches TINYINT UNSIGNED NOT NULL DEFAULT 3"
        )
    if not _has_column(conn, "platform_setting", "research_max_fetches"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN research_max_fetches TINYINT UNSIGNED NOT NULL DEFAULT 5"
        )
    if not _has_column(conn, "platform_setting", "research_archive_fetch"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN research_archive_fetch TINYINT(1) NOT NULL DEFAULT 1"
        )
    if not _has_column(conn, "platform_setting", "research_cache_ttl_days"):
        op.execute(
            "ALTER TABLE platform_setting ADD COLUMN research_cache_ttl_days SMALLINT UNSIGNED NOT NULL DEFAULT 180"
        )

    conn.execute(
        text(
            """UPDATE platform_setting
               SET research_allowed_domains_json = :domains
               WHERE id = 1 AND research_allowed_domains_json IS NULL"""
        ),
        {"domains": json.dumps(DEFAULT_RESEARCH_ALLOWED_DOMAINS, ensure_ascii=False)},
    )

    # 3. external_evidence_cache
    if not _has_table(conn, "external_evidence_cache"):
        op.execute(
            """CREATE TABLE external_evidence_cache (
                cache_key BINARY(32) NOT NULL PRIMARY KEY,
                part_number VARCHAR(160) NOT NULL,
                manufacturer VARCHAR(160) NOT NULL,
                snapshot_sha BINARY(32) NOT NULL,
                created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                expires_at DATETIME(6) NOT NULL,
                KEY k_ext_cache_pn (part_number),
                KEY k_ext_cache_exp (expires_at),
                KEY k_ext_cache_snap (snapshot_sha),
                CONSTRAINT fk_ext_cache_snap FOREIGN KEY (snapshot_sha) REFERENCES file_bytes(sha)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )

    # 4. external_archive_blob
    if not _has_table(conn, "external_archive_blob"):
        op.execute(
            """CREATE TABLE external_archive_blob (
                snapshot_sha BINARY(32) NOT NULL,
                url_sha BINARY(32) NOT NULL,
                blob_sha BINARY(32) NOT NULL,
                content_type VARCHAR(64) NOT NULL,
                byte_count INT UNSIGNED NOT NULL,
                PRIMARY KEY (snapshot_sha, url_sha),
                KEY k_ext_archive_blob (blob_sha),
                CONSTRAINT fk_ext_archive_snap FOREIGN KEY (snapshot_sha) REFERENCES file_bytes(sha),
                CONSTRAINT fk_ext_archive_blob FOREIGN KEY (blob_sha) REFERENCES file_bytes(sha)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )

    # 5. dynamic_run
    if not _has_column(conn, "dynamic_run", "external_research_sha"):
        op.execute(
            "ALTER TABLE dynamic_run ADD COLUMN external_research_sha BINARY(32) NULL"
        )
    if not _has_fk(conn, "dynamic_run", "fk_dynamic_run_ext_research"):
        op.execute(
            """ALTER TABLE dynamic_run
               ADD CONSTRAINT fk_dynamic_run_ext_research
               FOREIGN KEY (external_research_sha) REFERENCES file_bytes(sha)"""
        )
    if not _has_column(conn, "dynamic_run", "refresh_external"):
        op.execute(
            "ALTER TABLE dynamic_run ADD COLUMN refresh_external TINYINT(1) NOT NULL DEFAULT 0"
        )


def downgrade():
    conn = op.get_bind()

    if _has_fk(conn, "dynamic_run", "fk_dynamic_run_ext_research"):
        op.execute("ALTER TABLE dynamic_run DROP FOREIGN KEY fk_dynamic_run_ext_research")
    if _has_column(conn, "dynamic_run", "refresh_external"):
        op.execute("ALTER TABLE dynamic_run DROP COLUMN refresh_external")
    if _has_column(conn, "dynamic_run", "external_research_sha"):
        op.execute("ALTER TABLE dynamic_run DROP COLUMN external_research_sha")

    op.execute("DROP TABLE IF EXISTS external_archive_blob")
    op.execute("DROP TABLE IF EXISTS external_evidence_cache")

    for col in (
        "research_cache_ttl_days",
        "research_archive_fetch",
        "research_max_fetches",
        "research_max_searches",
        "research_allowed_domains_json",
        "research_profile_id",
        "external_research_enabled",
    ):
        if _has_column(conn, "platform_setting", col):
            op.execute(f"ALTER TABLE platform_setting DROP COLUMN {col}")

    if _has_column(conn, "project_model_profile", "web_search_probed_at"):
        op.execute("ALTER TABLE project_model_profile DROP COLUMN web_search_probed_at")
    if _has_column(conn, "project_model_profile", "web_search_mode"):
        op.execute("ALTER TABLE project_model_profile DROP COLUMN web_search_mode")
