from alembic import op

revision = "008_dynamic_cad_pipeline"
down_revision = "007_m3_recovery"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE project_model_config (
        project_id BIGINT PRIMARY KEY,
        protocol ENUM('anthropic','openai') NOT NULL DEFAULT 'anthropic',
        base_url VARCHAR(512) NOT NULL,
        model_name VARCHAR(160) NOT NULL,
        api_key_ciphertext VARBINARY(1024),
        api_key_hint VARCHAR(32),
        enable_thinking BOOLEAN NOT NULL DEFAULT TRUE,
        max_steps INT UNSIGNED NOT NULL DEFAULT 8,
        timeout_seconds INT UNSIGNED NOT NULL DEFAULT 180,
        last_test_status VARCHAR(32),
        last_test_message TEXT,
        last_tested_at DATETIME(6),
        updated_by BIGINT,
        updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
        FOREIGN KEY (project_id) REFERENCES project(id),
        FOREIGN KEY (updated_by) REFERENCES app_user(id)
    ) ENGINE=InnoDB""")
    op.execute("""CREATE TABLE dynamic_run (
        task_id BIGINT PRIMARY KEY,
        project_id BIGINT NOT NULL,
        source_kind ENUM('pdf','image') NOT NULL DEFAULT 'pdf',
        user_hint TEXT,
        part_number VARCHAR(160),
        title VARCHAR(255),
        model_protocol VARCHAR(32),
        model_name VARCHAR(160),
        job_code_sha BINARY(32),
        validation_sha BINARY(32),
        steps_json LONGTEXT NOT NULL,
        pending_question JSON,
        answer_text TEXT,
        answered_by BIGINT,
        answered_at DATETIME(6),
        usage_json JSON,
        error_text TEXT,
        updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
        FOREIGN KEY (task_id) REFERENCES product_task(id),
        FOREIGN KEY (project_id) REFERENCES project(id),
        FOREIGN KEY (job_code_sha) REFERENCES file_bytes(sha),
        FOREIGN KEY (validation_sha) REFERENCES file_bytes(sha),
        FOREIGN KEY (answered_by) REFERENCES app_user(id)
    ) ENGINE=InnoDB""")


def downgrade():
    raise RuntimeError("Retained model configs and conversion runs require restoring a backup to downgrade.")
