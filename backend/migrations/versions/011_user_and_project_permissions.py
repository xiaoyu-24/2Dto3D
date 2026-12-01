from alembic import op

revision = "011_user_and_project_permissions"
down_revision = "010_task_deletion"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE app_user "
        "ADD COLUMN display_name VARCHAR(120) NULL, "
        "ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT FALSE, "
        "ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE, "
        "ADD COLUMN created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)"
    )
    op.execute(
        "ALTER TABLE project_member "
        "ADD COLUMN view_scope ENUM('all','own') NOT NULL DEFAULT 'all'"
    )


def downgrade():
    raise RuntimeError("User and project permissions migration cannot be automatically downgraded.")
