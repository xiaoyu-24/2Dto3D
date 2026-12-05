from alembic import op
from sqlalchemy import text

revision = "015_task_supplements"
down_revision = "014_reading_spec_verify"
branch_labels = None
depends_on = None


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


def upgrade():
    conn = op.get_bind()

    if not _has_column(conn, "dynamic_run", "user_notes"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN user_notes TEXT NULL AFTER user_hint")

    if not _has_table(conn, "dynamic_attachment"):
        op.execute(
            """CREATE TABLE dynamic_attachment (
                id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                task_id BIGINT NOT NULL,
                sha BINARY(32) NOT NULL,
                filename VARCHAR(255) NOT NULL,
                source_kind VARCHAR(16) NOT NULL,
                note VARCHAR(200) NULL,
                sort_order INT NOT NULL DEFAULT 0,
                created_by BIGINT NULL,
                created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                KEY idx_dynamic_attachment_task (task_id, sort_order),
                KEY idx_dynamic_attachment_sha (sha),
                CONSTRAINT fk_dyn_att_task FOREIGN KEY (task_id) REFERENCES product_task(id) ON DELETE CASCADE,
                CONSTRAINT fk_dyn_att_sha FOREIGN KEY (sha) REFERENCES file_bytes(sha)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )


def downgrade():
    raise NotImplementedError("015_task_supplements migration cannot be automatically downgraded.")
