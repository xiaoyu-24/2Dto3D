from alembic import op
from sqlalchemy import text

revision = "014_reading_spec_verify"
down_revision = "013_reviewer_model"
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


def _has_index(conn, table: str, index_name: str) -> bool:
    return (
        conn.execute(
            text(
                """SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                   WHERE TABLE_SCHEMA = DATABASE()
                     AND TABLE_NAME = :tbl
                     AND INDEX_NAME = :idx"""
            ),
            {"tbl": table, "idx": index_name},
        ).first()
        is not None
    )


def _has_constraint(conn, table: str, constraint_name: str) -> bool:
    return (
        conn.execute(
            text(
                """SELECT 1 FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
                   WHERE TABLE_SCHEMA = DATABASE()
                     AND TABLE_NAME = :tbl
                     AND CONSTRAINT_NAME = :cname"""
            ),
            {"tbl": table, "cname": constraint_name},
        ).first()
        is not None
    )


def upgrade():
    conn = op.get_bind()

    if not _has_column(conn, "dynamic_run", "reading_sha"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN reading_sha BINARY(32) NULL AFTER validation_sha")
    if not _has_column(conn, "dynamic_run", "reading_version"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN reading_version INT UNSIGNED NOT NULL DEFAULT 0 AFTER reading_sha")
    if not _has_column(conn, "dynamic_run", "review_diff_sha"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN review_diff_sha BINARY(32) NULL AFTER reading_version")

    if not _has_index(conn, "dynamic_run", "idx_dynamic_run_reading_sha"):
        op.execute("ALTER TABLE dynamic_run ADD INDEX idx_dynamic_run_reading_sha (reading_sha)")
    if not _has_index(conn, "dynamic_run", "idx_dynamic_run_review_diff_sha"):
        op.execute("ALTER TABLE dynamic_run ADD INDEX idx_dynamic_run_review_diff_sha (review_diff_sha)")

    if not _has_constraint(conn, "dynamic_run", "fk_dynamic_run_reading_sha"):
        op.execute(
            "ALTER TABLE dynamic_run ADD CONSTRAINT fk_dynamic_run_reading_sha "
            "FOREIGN KEY (reading_sha) REFERENCES file_bytes(sha)"
        )
    if not _has_constraint(conn, "dynamic_run", "fk_dynamic_run_review_diff_sha"):
        op.execute(
            "ALTER TABLE dynamic_run ADD CONSTRAINT fk_dynamic_run_review_diff_sha "
            "FOREIGN KEY (review_diff_sha) REFERENCES file_bytes(sha)"
        )


def downgrade():
    raise RuntimeError("Stage 3C reading spec migration cannot be automatically downgraded.")
