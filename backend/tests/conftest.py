import os
import uuid
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

os.environ["DB_NAME"] = "drawings_test_" + uuid.uuid4().hex
admin = pymysql.connect(host=os.environ["DB_HOST"], user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"])
with admin.cursor() as cursor:
    cursor.execute(f"CREATE DATABASE `{os.environ['DB_NAME']}` CHARACTER SET utf8mb4")

from app.auth import default_workspace_id, password_hash
from app.db import engine
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def database():
    command.upgrade(Config("alembic.ini"), "head")
    command.upgrade(Config("alembic.ini"), "head")
    yield
    engine.dispose()
    with admin.cursor() as cursor:
        cursor.execute(f"DROP DATABASE `{os.environ['DB_NAME']}`")
    admin.close()


@pytest.fixture
def account():
    suffix = uuid.uuid4().hex
    login = f"user-{suffix}"
    password = "M12-test-password-only"
    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        # Single-workspace tests share project_id=1, so reset per-workspace state between fixtures.
        for table in (
            "external_archive_blob",
            "external_evidence_cache",
            "reading_correction_log",
            "library_series_rule",
            "library_entry",
            "m3_publication",
            "m3_revision",
            "m2_version",
            "m1_delivery",
            "m2_confirmation",
            "m2_product",
            "dynamic_attachment",
            "dynamic_run",
            "m1_basis",
            "m1_call",
            "stage_event",
            "task_stage",
            "product_task",
            "source_file",
            "upload_batch",
            "m3_route",
            "project_model_profile",
            "project_model_config",
        ):
            conn.execute(text(f"DELETE FROM {table}"))
        conn.execute(
            text("UPDATE project SET daily_budget_cny=500, version_budget_cny=10 WHERE id=:p"),
            {"p": ws_id},
        )
        conn.execute(
            text(
                """INSERT INTO platform_setting (
                       id, max_concurrent_tasks, updated_by,
                       external_research_enabled, research_profile_id,
                       research_max_searches, research_max_fetches,
                       research_archive_fetch, research_cache_ttl_days
                   )
                   VALUES (1, 2, NULL, 0, NULL, 3, 5, 1, 180)
                   ON DUPLICATE KEY UPDATE
                     max_concurrent_tasks=2, updated_by=NULL,
                     external_research_enabled=0, research_profile_id=NULL,
                     research_max_searches=3, research_max_fetches=5,
                     research_archive_fetch=1, research_cache_ttl_days=180"""
            )
        )
        user_id = conn.execute(
            text("INSERT INTO app_user (login,password_hash) VALUES (:login,:hash)"),
            {"login": login, "hash": password_hash.hash(password)},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role,view_scope) VALUES (:p,:u,'operator','all')"),
            {"p": ws_id, "u": user_id},
        )
    return {"login": login, "password": password, "id": user_id, "project": ws_id}


@pytest.fixture
def client(account):
    with TestClient(app, headers={"X-Requested-With": "drawing-web"}) as client:
        response = client.post("/api/login", json={"login": account["login"], "password": account["password"]})
        assert response.status_code == 200
        yield client


@pytest.fixture(scope="session")
def m12():
    return Path(os.environ.get("M12_PDF", "/fixtures/m12.pdf")).read_bytes()
