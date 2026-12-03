from alembic import op
from sqlalchemy import text

revision = "013_reviewer_model"
down_revision = "012_single_workspace"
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

    if not _has_column(conn, "project_model_profile", "is_default_reviewer"):
        op.execute(
            "ALTER TABLE project_model_profile "
            "ADD COLUMN is_default_reviewer BOOLEAN NOT NULL DEFAULT FALSE AFTER is_default"
        )
    if not _has_index(conn, "project_model_profile", "idx_project_default_reviewer"):
        op.execute(
            "ALTER TABLE project_model_profile "
            "ADD KEY idx_project_default_reviewer (project_id, is_default_reviewer, enabled)"
        )

    if not _has_column(conn, "dynamic_run", "reviewer_profile_id"):
        op.execute("ALTER TABLE dynamic_run ADD COLUMN reviewer_profile_id BIGINT NULL AFTER provider_name")
    if not _has_column(conn, "dynamic_run", "reviewer_provider_name"):
        op.execute(
            "ALTER TABLE dynamic_run ADD COLUMN reviewer_provider_name VARCHAR(120) NULL AFTER reviewer_profile_id"
        )
    if not _has_column(conn, "dynamic_run", "reviewer_model_protocol"):
        op.execute(
            "ALTER TABLE dynamic_run ADD COLUMN reviewer_model_protocol VARCHAR(32) NULL AFTER reviewer_provider_name"
        )
    if not _has_column(conn, "dynamic_run", "reviewer_model_name"):
        op.execute(
            "ALTER TABLE dynamic_run ADD COLUMN reviewer_model_name VARCHAR(160) NULL AFTER reviewer_model_protocol"
        )
    if not _has_constraint(conn, "dynamic_run", "fk_dynamic_run_reviewer_profile"):
        op.execute(
            "ALTER TABLE dynamic_run ADD CONSTRAINT fk_dynamic_run_reviewer_profile "
            "FOREIGN KEY (reviewer_profile_id) REFERENCES project_model_profile(id) ON DELETE SET NULL"
        )


def downgrade():
    raise RuntimeError("Reviewer model migration cannot be automatically downgraded.")
