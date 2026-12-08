from alembic import op
from sqlalchemy import text

revision = "017_approved_library"
down_revision = "016_worker_concurrency"
branch_labels = None
depends_on = None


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


def upgrade():
    conn = op.get_bind()

    if not _has_table(conn, "library_entry"):
        op.execute(
            """CREATE TABLE library_entry (
                id BIGINT PRIMARY KEY AUTO_INCREMENT,
                part_number VARCHAR(160) NOT NULL,
                series_key VARCHAR(160) NULL,
                drawing_sha BINARY(32) NOT NULL,
                drawing_version VARCHAR(64) NULL,
                source_task_id BIGINT NOT NULL,
                version_id BIGINT NOT NULL,
                reading_sha BINARY(32) NOT NULL,
                job_code_sha BINARY(32) NOT NULL,
                html_sha BINARY(32) NULL,
                step_sha BINARY(32) NULL,
                report_sha BINARY(32) NULL,
                geometry_sha BINARY(32) NULL,
                validation_sha BINARY(32) NULL,
                pipeline_signature VARCHAR(64) NOT NULL,
                status ENUM('active','revoked') NOT NULL DEFAULT 'active',
                active_flag TINYINT GENERATED ALWAYS AS (IF(status = 'active', 1, NULL)) STORED,
                approved_by BIGINT NOT NULL,
                approved_at DATETIME(6) NOT NULL,
                approval_note TEXT NULL,
                revoked_by BIGINT NULL,
                revoked_at DATETIME(6) NULL,
                revoke_reason TEXT NULL,
                UNIQUE KEY uq_active_exact (part_number, drawing_sha, active_flag),
                KEY k_series (series_key, status),
                KEY k_pn (part_number, status),
                KEY k_drawing (drawing_sha, status),
                KEY k_task (source_task_id, status),
                KEY k_version (version_id, status)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )

    if not _has_table(conn, "library_series_rule"):
        op.execute(
            """CREATE TABLE library_series_rule (
                id BIGINT PRIMARY KEY AUTO_INCREMENT,
                pattern VARCHAR(160) NOT NULL,
                series_key VARCHAR(160) NOT NULL,
                note VARCHAR(255) NULL,
                created_by BIGINT NOT NULL,
                created_at DATETIME(6) NOT NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )

    if not _has_table(conn, "reading_correction_log"):
        op.execute(
            """CREATE TABLE reading_correction_log (
                id BIGINT PRIMARY KEY AUTO_INCREMENT,
                task_id BIGINT NOT NULL,
                drawing_sha BINARY(32) NOT NULL,
                part_number VARCHAR(160) NULL,
                drawing_version VARCHAR(64) NULL,
                `trigger` ENUM('confirmation','notes_rerun','review_revision','library_revoke') NOT NULL,
                field_path VARCHAR(255) NOT NULL,
                before_json JSON NULL,
                after_json JSON NULL,
                page INT NULL,
                bbox JSON NULL,
                reason TEXT NULL,
                operator_id BIGINT NOT NULL,
                created_at DATETIME(6) NOT NULL,
                KEY k_task (task_id),
                KEY k_pn (part_number),
                KEY k_trigger (`trigger`, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )

    if not _has_column(conn, "dynamic_run", "library_mode"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN library_mode ENUM('l1','l2','l3') NULL")
    if not _has_column(conn, "dynamic_run", "library_refs_json"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN library_refs_json JSON NULL")
    if not _has_column(conn, "dynamic_run", "bypass_library"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN bypass_library TINYINT(1) NOT NULL DEFAULT 0")


def downgrade():
    conn = op.get_bind()

    if _has_column(conn, "dynamic_run", "bypass_library"):
        op.execute("ALTER TABLE dynamic_run DROP COLUMN bypass_library")
    if _has_column(conn, "dynamic_run", "library_refs_json"):
        op.execute("ALTER TABLE dynamic_run DROP COLUMN library_refs_json")
    if _has_column(conn, "dynamic_run", "library_mode"):
        op.execute("ALTER TABLE dynamic_run DROP COLUMN library_mode")

    op.execute("DROP TABLE IF EXISTS reading_correction_log")
    op.execute("DROP TABLE IF EXISTS library_series_rule")
    op.execute("DROP TABLE IF EXISTS library_entry")
