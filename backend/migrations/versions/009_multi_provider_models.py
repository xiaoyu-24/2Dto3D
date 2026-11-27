from alembic import op

revision = "009_multi_provider_models"
down_revision = "008_dynamic_cad_pipeline"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE project_model_profile (
        id BIGINT PRIMARY KEY AUTO_INCREMENT,
        project_id BIGINT NOT NULL,
        name VARCHAR(120) NOT NULL,
        provider_type VARCHAR(48) NOT NULL DEFAULT 'custom',
        protocol ENUM('anthropic','openai') NOT NULL DEFAULT 'openai',
        base_url VARCHAR(512) NOT NULL,
        model_name VARCHAR(160) NOT NULL,
        api_key_ciphertext VARBINARY(1024),
        api_key_hint VARCHAR(32),
        enable_thinking BOOLEAN NOT NULL DEFAULT TRUE,
        max_steps INT UNSIGNED NOT NULL DEFAULT 10,
        timeout_seconds INT UNSIGNED NOT NULL DEFAULT 180,
        is_default BOOLEAN NOT NULL DEFAULT FALSE,
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        last_test_status VARCHAR(32),
        last_test_message TEXT,
        last_tested_at DATETIME(6),
        updated_by BIGINT,
        updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
        UNIQUE KEY uq_project_profile_name (project_id, name),
        KEY idx_project_default (project_id, is_default, enabled),
        FOREIGN KEY (project_id) REFERENCES project(id),
        FOREIGN KEY (updated_by) REFERENCES app_user(id)
    ) ENGINE=InnoDB""")

    op.execute("""INSERT INTO project_model_profile
        (project_id,name,provider_type,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
         enable_thinking,max_steps,timeout_seconds,is_default,enabled,last_test_status,last_test_message,
         last_tested_at,updated_by)
        SELECT project_id, CONCAT('默认 · ', model_name),
         IF(base_url LIKE '%deepseek%', 'deepseek', IF(protocol='anthropic', 'anthropic', 'openai')),
         protocol, base_url, model_name, api_key_ciphertext, api_key_hint,
         enable_thinking, max_steps, timeout_seconds, TRUE, TRUE,
         last_test_status, last_test_message, last_tested_at, updated_by
        FROM project_model_config""")

    op.execute("ALTER TABLE dynamic_run ADD COLUMN profile_id BIGINT NULL AFTER project_id")
    op.execute("ALTER TABLE dynamic_run ADD COLUMN provider_name VARCHAR(120) NULL AFTER profile_id")
    op.execute("""ALTER TABLE dynamic_run ADD CONSTRAINT fk_dynamic_run_profile
        FOREIGN KEY (profile_id) REFERENCES project_model_profile(id) ON DELETE SET NULL""")


def downgrade():
    raise RuntimeError("Retained multi-provider configs and runs require restoring a backup to downgrade.")
