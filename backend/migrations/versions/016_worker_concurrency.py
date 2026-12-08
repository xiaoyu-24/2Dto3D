from alembic import op
from sqlalchemy import text

revision = "016_worker_concurrency"
down_revision = "015_task_supplements"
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


def upgrade():
    conn = op.get_bind()

    if not _has_table(conn, "platform_setting"):
        op.execute(
            """CREATE TABLE platform_setting (
                id TINYINT UNSIGNED NOT NULL PRIMARY KEY,
                max_concurrent_tasks SMALLINT UNSIGNED NOT NULL DEFAULT 2,
                updated_by BIGINT NULL,
                updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
                CONSTRAINT ck_platform_setting_singleton CHECK (id = 1),
                CONSTRAINT ck_platform_setting_concurrency CHECK (max_concurrent_tasks BETWEEN 1 AND 16)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        )

    op.execute(
        "INSERT IGNORE INTO platform_setting (id, max_concurrent_tasks) VALUES (1, 2)"
    )


def downgrade():
    op.execute("DROP TABLE IF EXISTS platform_setting")
