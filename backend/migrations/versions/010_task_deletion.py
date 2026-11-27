from alembic import op

revision = "010_task_deletion"
down_revision = "009_multi_provider_models"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE product_task ADD COLUMN deleted_at DATETIME(6) NULL, "
        "ADD KEY task_active (source_id, deleted_at, state)"
    )


def downgrade():
    raise RuntimeError("Task deletion migration cannot be automatically downgraded.")
