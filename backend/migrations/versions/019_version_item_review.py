"""Store human decisions separately from the published verification data."""

from alembic import op

revision = "019_version_item_review"
down_revision = "018_external_research"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE IF NOT EXISTS version_item_review (
        version_id BIGINT NOT NULL,
        item_id VARCHAR(512) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
        revision_token BINARY(32) NOT NULL,
        decision ENUM('confirmed', 'flagged') NOT NULL,
        note TEXT NULL,
        reviewed_by BIGINT NOT NULL,
        reviewed_at DATETIME(6) NOT NULL,
        PRIMARY KEY (version_id, item_id),
        FOREIGN KEY (version_id) REFERENCES m2_version(id) ON DELETE CASCADE,
        FOREIGN KEY (reviewed_by) REFERENCES app_user(id)
    ) ENGINE=InnoDB""")


def downgrade():
    op.execute("DROP TABLE IF EXISTS version_item_review")
