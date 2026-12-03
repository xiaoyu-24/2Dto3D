import os
import subprocess
import sys
import uuid
from pathlib import Path

import pymysql
from sqlalchemy import URL, create_engine, text


def _temp_engine(db_name: str):
    url = URL.create(
        "mysql+pymysql",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.environ.get("DB_HOST", "mysql"),
        database=db_name,
        query={"charset": "utf8mb4"},
    )
    return create_engine(url, isolation_level="READ COMMITTED", pool_pre_ping=True)


def _alembic_upgrade(backend_dir: Path, db_name: str, rev: str):
    env = {**os.environ, "DB_NAME": db_name}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", rev],
        cwd=str(backend_dir),
        env=env,
        check=True,
    )


def test_012_single_workspace_merges_projects_conflicts_eval_and_roles():
    """RED->GREEN test: 012 migration merges multi-project dirty data without loss or constraint failure."""
    tmp_db = "drawings_mig_test_" + uuid.uuid4().hex
    root_conn = pymysql.connect(
        host=os.environ.get("DB_HOST", "mysql"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        charset="utf8mb4",
    )
    try:
        with root_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE `{tmp_db}` CHARACTER SET utf8mb4")
        root_conn.commit()

        backend_dir = Path(__file__).resolve().parents[1]
        tmp_eng = _temp_engine(tmp_db)
        try:
            _alembic_upgrade(backend_dir, tmp_db, "011_user_and_project_permissions")

            with tmp_eng.begin() as conn:
                p1 = conn.execute(text("INSERT INTO project (id, name) VALUES (1, 'M12 首件项目')")).lastrowid or 1
                p2 = conn.execute(text("INSERT INTO project (id, name) VALUES (2, '准确率测试')")).lastrowid or 2
                p3 = conn.execute(text("INSERT INTO project (id, name) VALUES (3, '第三产线项目')")).lastrowid or 3

                u_sys = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('sys', 'h', TRUE)")
                ).lastrowid
                u_nomem_admin = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('nomem_admin', 'h', TRUE)")
                ).lastrowid
                u_orphan = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('orphan', 'h', FALSE)")
                ).lastrowid
                u_promoted = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('promoted', 'h', FALSE)")
                ).lastrowid
                u_widened = conn.execute(
                    text("INSERT INTO app_user (login, password_hash, is_admin) VALUES ('widened', 'h', FALSE)")
                ).lastrowid

                conn.execute(text("""INSERT INTO project_member (project_id, user_id, role, view_scope) VALUES
                    (:p1, :u_sys, 'operator', 'own'),
                    (:p1, :u_prom, 'operator', 'own'),
                    (:p2, :u_prom, 'admin', 'all'),
                    (:p1, :u_wide, 'reader', 'own'),
                    (:p2, :u_wide, 'operator', 'own'),
                    (:p3, :u_wide, 'reader', 'all')
                """), {"p1": p1, "p2": p2, "p3": p3, "u_sys": u_sys, "u_prom": u_promoted, "u_wide": u_widened})

                sha_src = b"\xaa" * 32
                sha_basis = b"\xbb" * 32
                sha_checks = b"\xcc" * 32
                for sha in (sha_src, sha_basis, sha_checks):
                    conn.execute(
                        text("INSERT INTO file_bytes (sha, byte_count, body) VALUES (:s, 4, :b)"),
                        {"s": sha, "b": b"1234"},
                    )

                long_name = "超长供应商名称-" + ("X" * 108)
                prof1 = conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                    VALUES (:p1, 'OpenAI 主力', 'openai', 'openai', 'https://api.openai.com/v1', 'gpt-6.2-astra', TRUE, TRUE)"""),
                    {"p1": p1}).lastrowid
                prof1_long = conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                    VALUES (:p1, :lname, 'custom', 'openai', 'https://x.invalid/v1', 'm1', FALSE, TRUE)"""),
                    {"p1": p1, "lname": long_name}).lastrowid
                prof2 = conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                    VALUES (:p2, 'OpenAI 主力', 'openai', 'openai', 'https://api.openai.com/v1', 'gpt-eval', TRUE, TRUE)"""),
                    {"p2": p2}).lastrowid
                prof2_long = conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                    VALUES (:p2, :lname, 'custom', 'openai', 'https://x.invalid/v1', 'm2', FALSE, TRUE)"""),
                    {"p2": p2, "lname": long_name}).lastrowid
                prof3_dup = conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                    VALUES (:p3, 'P2P3同名', 'deepseek', 'anthropic', 'https://api.deepseek.com/anthropic', 'ds', TRUE, TRUE)"""),
                    {"p3": p3}).lastrowid
                prof2_dup = conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled)
                    VALUES (:p2, 'P2P3同名', 'deepseek', 'anthropic', 'https://api.deepseek.com/anthropic', 'ds2', FALSE, TRUE)"""),
                    {"p2": p2}).lastrowid

                conn.execute(text("""INSERT INTO project_model_config
                    (project_id, protocol, base_url, model_name) VALUES
                    (:p1, 'openai', 'https://api.openai.com/v1', 'gpt-p1'),
                    (:p2, 'anthropic', 'https://api.deepseek.com/anthropic', 'ds-p2')"""),
                    {"p1": p1, "p2": p2})

                def add_batch_task_version(proj_id, user_id, rkey: bytes, part: str, ver: str, prof_id: int | None):
                    bid = conn.execute(text(
                        "INSERT INTO upload_batch (project_id, user_id, request_key) VALUES (:p, :u, :k)"
                    ), {"p": proj_id, "u": user_id, "k": rkey}).lastrowid
                    sid = conn.execute(text(
                        "INSERT INTO source_file (batch_id, client_file_key, filename, sha, selection_json, state) "
                        "VALUES (:b, :k, 'f.pdf', :s, '{}', 'accepted')"
                    ), {"b": bid, "k": rkey[:20], "s": sha_src}).lastrowid
                    tid = conn.execute(text(
                        "INSERT INTO product_task (source_id, scope_key, state, budget_cny) VALUES (:s, 'file', 'published', 10)"
                    ), {"s": sid}).lastrowid
                    st_id = conn.execute(text(
                        "INSERT INTO task_stage (task_id, stage_name, idem_key, input_sha, state) "
                        "VALUES (:t, 'dynamic_convert', :idem, :s, 'done')"
                    ), {"t": tid, "idem": os.urandom(32), "s": sha_src}).lastrowid
                    conn.execute(text(
                        "INSERT INTO dynamic_run (task_id, project_id, profile_id, provider_name, steps_json) "
                        "VALUES (:t, :p, :pid, 'prov', '[]')"
                    ), {"t": tid, "p": proj_id, "pid": prof_id})
                    conn.execute(text(
                        "INSERT INTO m2_version (task_id, project_id, part_number, version, basis_sha, checklist_sha, state) "
                        "VALUES (:t, :p, :pn, :v, :b, :c, 'published')"
                    ), {"t": tid, "p": proj_id, "pn": part, "v": ver, "b": sha_basis, "c": sha_checks})
                    return bid, tid, st_id

                long_rkey = b"K" * 92
                b1, t1, st1 = add_batch_task_version(p1, u_sys, long_rkey, "PN-1", "V1", prof1)
                b2, t2, st2 = add_batch_task_version(p2, u_promoted, long_rkey, "PN-1", "V1", prof2)
                b2b, t2b, st2b = add_batch_task_version(p2, u_promoted, b"p2-p3-dup", "PN-DUP", "V-DUP", prof2_long)
                b3, t3, st3 = add_batch_task_version(p3, u_widened, b"p2-p3-dup", "PN-DUP", "V-DUP", prof3_dup)

                r_shared = b"\x11" * 32
                r_p2_only = b"\x22" * 32
                r_p2p3_dup = b"\x33" * 32
                conn.execute(text("""INSERT INTO m1_call (stage_id, project_id, route_sha, phase, attempt, reserved_cny)
                    VALUES (:s1, :p1, :rs, 'probe', 1, 0.1), (:s2, :p2, :rs, 'probe', 1, 0.1), (:s3, :p3, :r3, 'probe', 1, 0.1)"""),
                    {"s1": st1, "s2": st2, "s3": st3, "p1": p1, "p2": p2, "p3": p3, "rs": r_shared, "r3": r_p2p3_dup})
                conn.execute(text("""INSERT INTO m3_route (project_id, route_sha) VALUES
                    (:p1, :r1), (:p2, :r1), (:p2, :r2), (:p2, :r3), (:p3, :r3)"""),
                    {"p1": p1, "p2": p2, "p3": p3, "r1": r_shared, "r2": r_p2_only, "r3": r_p2p3_dup})

            # Must upgrade to 012_single_workspace explicitly (fails in RED before 012 exists)
            _alembic_upgrade(backend_dir, tmp_db, "012_single_workspace")
            # Run head again to confirm idempotency
            _alembic_upgrade(backend_dir, tmp_db, "head")

            with tmp_eng.connect() as conn:
                projects = list(conn.execute(text("SELECT id, name FROM project ORDER BY id")).mappings())
                assert len(projects) == 1
                assert projects[0]["id"] == 1
                assert projects[0]["name"] == "默认工作区"

                users = {
                    r["login"]: dict(r)
                    for r in conn.execute(text("""
                        SELECT u.id, u.login, u.is_admin, m.project_id, m.role, m.view_scope
                        FROM app_user u
                        LEFT JOIN project_member m ON m.user_id = u.id
                    """)).mappings()
                }
                assert conn.execute(text("SELECT COUNT(*) FROM project_member")).scalar() == len(users)
                assert users["sys"]["role"] == "admin" and users["sys"]["view_scope"] == "all" and users["sys"]["is_admin"] == 1
                assert users["nomem_admin"]["role"] == "admin" and users["nomem_admin"]["view_scope"] == "all" and users["nomem_admin"]["is_admin"] == 1
                assert users["orphan"]["role"] == "reader" and users["orphan"]["view_scope"] == "own" and users["orphan"]["is_admin"] == 0
                assert users["promoted"]["role"] == "admin" and users["promoted"]["view_scope"] == "all" and users["promoted"]["is_admin"] == 1
                assert users["widened"]["role"] == "operator" and users["widened"]["view_scope"] == "all" and users["widened"]["is_admin"] == 0

                batches = {
                    int(r["id"]): dict(r)
                    for r in conn.execute(text("SELECT id, project_id, request_key, is_eval FROM upload_batch")).mappings()
                }
                assert len(batches) == 4
                assert all(b["project_id"] == 1 for b in batches.values())
                assert batches[b1]["is_eval"] == 0
                assert batches[b2]["is_eval"] == 1
                assert batches[b2b]["is_eval"] == 1
                assert batches[b3]["is_eval"] == 0
                assert len({b["request_key"] for b in batches.values()}) == 4

                vers = list(conn.execute(text("SELECT id, project_id, part_number, version FROM m2_version")).mappings())
                assert len(vers) == 4
                assert all(v["project_id"] == 1 for v in vers)
                assert len({(v["part_number"], v["version"]) for v in vers}) == 4

                profs = {
                    int(r["id"]): dict(r)
                    for r in conn.execute(text("SELECT id, project_id, name, is_default, enabled FROM project_model_profile")).mappings()
                }
                assert len(profs) == 6
                assert all(p["project_id"] == 1 for p in profs.values())
                assert len({p["name"] for p in profs.values()}) == 6
                defaults = [pid for pid, p in profs.items() if p["is_default"]]
                assert defaults == [prof1]
                assert "合并自#2" in profs[prof2]["name"]
                assert profs[prof2_long]["id"] == prof2_long
                assert profs[prof1_long]["id"] == prof1_long
                assert profs[prof2_dup]["id"] != profs[prof3_dup]["id"]

                runs = list(conn.execute(text("SELECT task_id, project_id, profile_id FROM dynamic_run")).mappings())
                assert len(runs) == 4 and all(r["project_id"] == 1 for r in runs)
                assert {r["profile_id"] for r in runs} == {prof1, prof2, prof2_long, prof3_dup}

                calls = list(conn.execute(text("SELECT project_id FROM m1_call")).mappings())
                assert len(calls) == 3 and all(c["project_id"] == 1 for c in calls)

                cfgs = list(conn.execute(text("SELECT project_id, model_name FROM project_model_config")).mappings())
                assert len(cfgs) == 1 and cfgs[0]["project_id"] == 1 and cfgs[0]["model_name"] == "gpt-p1"

                routes = list(conn.execute(text("SELECT project_id, route_sha FROM m3_route")).mappings())
                assert len(routes) == 3 and all(r["project_id"] == 1 for r in routes)
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()


def test_012_single_workspace_picks_single_incoming_default_and_latest_legacy_config():
    """When target_id has no default profile or legacy config, 012 promotes one incoming default and latest config."""
    tmp_db = "drawings_mig_edge_" + uuid.uuid4().hex
    root_conn = pymysql.connect(
        host=os.environ.get("DB_HOST", "mysql"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        charset="utf8mb4",
    )
    try:
        with root_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE `{tmp_db}` CHARACTER SET utf8mb4")
        root_conn.commit()

        backend_dir = Path(__file__).resolve().parents[1]
        tmp_eng = _temp_engine(tmp_db)
        try:
            _alembic_upgrade(backend_dir, tmp_db, "011_user_and_project_permissions")
            with tmp_eng.begin() as conn:
                p1 = conn.execute(text("INSERT INTO project (id, name) VALUES (1, '旧空间1')")).lastrowid or 1
                p2 = conn.execute(text("INSERT INTO project (id, name) VALUES (2, '旧空间2')")).lastrowid or 2
                p3 = conn.execute(text("INSERT INTO project (id, name) VALUES (3, '旧空间3')")).lastrowid or 3

                conn.execute(text("""INSERT INTO project_model_profile
                    (project_id, name, provider_type, protocol, base_url, model_name, is_default, enabled) VALUES
                    (:p1, '已停用默认', 'custom', 'openai', 'https://a.invalid/v1', 'm-off', TRUE, FALSE),
                    (:p2, 'P2主力', 'openai', 'openai', 'https://b.invalid/v1', 'm-p2', TRUE, TRUE),
                    (:p3, 'P3主力', 'anthropic', 'anthropic', 'https://c.invalid', 'm-p3', TRUE, TRUE)"""),
                    {"p1": p1, "p2": p2, "p3": p3})

                conn.execute(text("""INSERT INTO project_model_config
                    (project_id, protocol, base_url, model_name, updated_at) VALUES
                    (:p2, 'openai', 'https://old.invalid/v1', 'old-cfg', '2026-01-01 00:00:00'),
                    (:p3, 'anthropic', 'https://new.invalid', 'newest-cfg', '2026-02-01 00:00:00')"""),
                    {"p2": p2, "p3": p3})

            _alembic_upgrade(backend_dir, tmp_db, "012_single_workspace")

            with tmp_eng.connect() as conn:
                profs = list(conn.execute(text(
                    "SELECT name, project_id, is_default, enabled FROM project_model_profile ORDER BY id"
                )).mappings())
                assert len(profs) == 3
                assert all(p["project_id"] == 1 for p in profs)
                active_defaults = [p["name"] for p in profs if p["is_default"]]
                assert len(active_defaults) == 1
                assert active_defaults[0] in ("P2主力", "P3主力")

                cfgs = list(conn.execute(text("SELECT project_id, model_name FROM project_model_config")).mappings())
                assert len(cfgs) == 1
                assert cfgs[0]["project_id"] == 1
                assert cfgs[0]["model_name"] == "newest-cfg"
        finally:
            tmp_eng.dispose()
    finally:
        with root_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{tmp_db}`")
        root_conn.commit()
        root_conn.close()
