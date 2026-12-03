from alembic import op
from sqlalchemy import text

revision = "012_single_workspace"
down_revision = "011_user_and_project_permissions"
branch_labels = None
depends_on = None


def _ensure_is_eval_column(conn):
    col = conn.execute(
        text(
            """SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = 'upload_batch'
                 AND COLUMN_NAME = 'is_eval'"""
        )
    ).first()
    if col is None:
        op.execute(
            "ALTER TABLE upload_batch "
            "ADD COLUMN is_eval BOOLEAN NOT NULL DEFAULT FALSE AFTER request_key, "
            "ADD KEY idx_batch_eval (project_id, is_eval, created_at, id)"
        )


def _resolve_role_and_scope(is_admin: bool, memberships: list[dict]) -> tuple[str, str]:
    roles = {m["role"] for m in memberships}
    if is_admin or "admin" in roles:
        return "admin", "all"
    role = "operator" if "operator" in roles else "reader"
    scope = "all" if any(m.get("view_scope") == "all" for m in memberships) else "own"
    return role, scope


def unify_single_workspace(conn):
    target_id = conn.execute(text("SELECT MIN(id) FROM project")).scalar()
    if target_id is None:
        conn.execute(text("INSERT INTO project (id, name) VALUES (1, '默认工作区')"))
        target_id = 1
    else:
        target_id = int(target_id)

    # Mark historical evaluation project batches before project consolidation/rename
    conn.execute(
        text(
            """UPDATE upload_batch b
               JOIN project p ON p.id = b.project_id
               SET b.is_eval = TRUE
               WHERE p.name = '准确率测试'"""
        )
    )

    # 1. Aggregate project_member permissions across all app_user rows
    users = list(conn.execute(text("SELECT id, is_admin FROM app_user ORDER BY id")).mappings())
    member_rows = list(
        conn.execute(text("SELECT project_id, user_id, role, view_scope FROM project_member")).mappings()
    )
    members_by_user: dict[int, list[dict]] = {}
    for row in member_rows:
        members_by_user.setdefault(int(row["user_id"]), []).append(dict(row))

    resolved_members: list[tuple[int, str, str]] = []
    for u in users:
        uid = int(u["id"])
        role, scope = _resolve_role_and_scope(bool(u["is_admin"]), members_by_user.get(uid, []))
        resolved_members.append((uid, role, scope))

    conn.execute(text("DELETE FROM project_member"))
    for uid, role, scope in resolved_members:
        conn.execute(
            text(
                """INSERT INTO project_member (project_id, user_id, role, view_scope)
                   VALUES (:pid, :uid, :role, :scope)"""
            ),
            {"pid": target_id, "uid": uid, "role": role, "scope": scope},
        )
        conn.execute(
            text("UPDATE app_user SET is_admin = :is_admin WHERE id = :uid"),
            {"is_admin": role == "admin", "uid": uid},
        )

    # 2. Merge upload_batch with UNIQUE (project_id, request_key) collision handling
    seen_keys = {
        bytes(r["request_key"])
        for r in conn.execute(
            text("SELECT request_key FROM upload_batch WHERE project_id = :tid"), {"tid": target_id}
        ).mappings()
    }
    incoming_batches = list(
        conn.execute(
            text("SELECT id, project_id, request_key FROM upload_batch WHERE project_id <> :tid ORDER BY id"),
            {"tid": target_id},
        ).mappings()
    )
    for b in incoming_batches:
        rkey = bytes(b["request_key"])
        if rkey in seen_keys:
            suffix = f"-m{b['project_id']}-{b['id']}".encode("ascii")
            prefix = rkey[: max(0, 96 - len(suffix))]
            new_key = prefix + suffix
            conn.execute(text("UPDATE upload_batch SET request_key = :k WHERE id = :id"), {"k": new_key, "id": b["id"]})
            seen_keys.add(new_key)
        else:
            seen_keys.add(rkey)
    conn.execute(text("UPDATE upload_batch SET project_id = :tid WHERE project_id <> :tid"), {"tid": target_id})

    # 3. Merge m2_version with UNIQUE (project_id, part_number, version) collision handling
    seen_versions = {
        (r["part_number"], r["version"])
        for r in conn.execute(
            text("SELECT part_number, version FROM m2_version WHERE project_id = :tid"), {"tid": target_id}
        ).mappings()
    }
    incoming_versions = list(
        conn.execute(
            text("SELECT id, project_id, part_number, version FROM m2_version WHERE project_id <> :tid ORDER BY id"),
            {"tid": target_id},
        ).mappings()
    )
    for v in incoming_versions:
        pair = (v["part_number"], v["version"])
        if pair in seen_versions:
            suffix = f"-m{v['project_id']}-{v['id']}"
            new_ver = v["version"][: max(0, 192 - len(suffix))] + suffix
            conn.execute(text("UPDATE m2_version SET version = :v WHERE id = :id"), {"v": new_ver, "id": v["id"]})
            seen_versions.add((v["part_number"], new_ver))
        else:
            seen_versions.add(pair)
    conn.execute(text("UPDATE m2_version SET project_id = :tid WHERE project_id <> :tid"), {"tid": target_id})

    # 4. Merge project_model_profile with UNIQUE (project_id, name) and single active default
    has_active_default = (
        conn.execute(
            text(
                """SELECT 1 FROM project_model_profile
                   WHERE project_id = :tid AND is_default = TRUE AND enabled = TRUE LIMIT 1"""
            ),
            {"tid": target_id},
        ).first()
        is not None
    )
    seen_names = {
        r["name"]
        for r in conn.execute(
            text("SELECT name FROM project_model_profile WHERE project_id = :tid"), {"tid": target_id}
        ).mappings()
    }
    incoming_profiles = list(
        conn.execute(
            text(
                """SELECT id, project_id, name, is_default, enabled
                   FROM project_model_profile
                   WHERE project_id <> :tid
                   ORDER BY project_id ASC, id ASC"""
            ),
            {"tid": target_id},
        ).mappings()
    )
    promoted_incoming_default = False
    for prof in incoming_profiles:
        pname = prof["name"]
        if pname in seen_names:
            suffix = f" (合并自#{prof['project_id']})"
            candidate = pname[: max(0, 120 - len(suffix))] + suffix
            if candidate in seen_names:
                suffix = f" (合并自#{prof['project_id']}-#{prof['id']})"
                candidate = pname[: max(0, 120 - len(suffix))] + suffix
            conn.execute(
                text("UPDATE project_model_profile SET name = :n WHERE id = :id"),
                {"n": candidate, "id": prof["id"]},
            )
            seen_names.add(candidate)
        else:
            seen_names.add(pname)

        if prof["is_default"]:
            if not has_active_default and not promoted_incoming_default and prof["enabled"]:
                promoted_incoming_default = True
            else:
                conn.execute(
                    text("UPDATE project_model_profile SET is_default = FALSE WHERE id = :id"),
                    {"id": prof["id"]},
                )

    if promoted_incoming_default:
        conn.execute(
            text("UPDATE project_model_profile SET is_default = FALSE WHERE project_id = :tid AND enabled = FALSE"),
            {"tid": target_id},
        )
    conn.execute(text("UPDATE project_model_profile SET project_id = :tid WHERE project_id <> :tid"), {"tid": target_id})

    # 5. Merge project_model_config (PK project_id)
    has_target_cfg = (
        conn.execute(text("SELECT 1 FROM project_model_config WHERE project_id = :tid"), {"tid": target_id}).first()
        is not None
    )
    if has_target_cfg:
        conn.execute(text("DELETE FROM project_model_config WHERE project_id <> :tid"), {"tid": target_id})
    else:
        latest_pid = conn.execute(
            text("SELECT project_id FROM project_model_config ORDER BY updated_at DESC, project_id DESC LIMIT 1")
        ).scalar()
        if latest_pid is not None:
            conn.execute(text("DELETE FROM project_model_config WHERE project_id <> :keep"), {"keep": latest_pid})
            if int(latest_pid) != target_id:
                conn.execute(
                    text("UPDATE project_model_config SET project_id = :tid WHERE project_id = :keep"),
                    {"tid": target_id, "keep": latest_pid},
                )

    # 6 & 7. Update dynamic_run and m1_call
    conn.execute(text("UPDATE dynamic_run SET project_id = :tid WHERE project_id <> :tid"), {"tid": target_id})
    conn.execute(text("UPDATE m1_call SET project_id = :tid WHERE project_id <> :tid"), {"tid": target_id})

    # 8. Merge m3_route with PK (project_id, route_sha)
    seen_routes = {
        bytes(r["route_sha"])
        for r in conn.execute(
            text("SELECT route_sha FROM m3_route WHERE project_id = :tid"), {"tid": target_id}
        ).mappings()
    }
    incoming_routes = list(
        conn.execute(
            text("SELECT project_id, route_sha FROM m3_route WHERE project_id <> :tid ORDER BY project_id ASC"),
            {"tid": target_id},
        ).mappings()
    )
    for rt in incoming_routes:
        rsha = bytes(rt["route_sha"])
        if rsha in seen_routes:
            conn.execute(
                text("DELETE FROM m3_route WHERE project_id = :pid AND route_sha = :sha"),
                {"pid": rt["project_id"], "sha": rsha},
            )
        else:
            seen_routes.add(rsha)
            conn.execute(
                text("UPDATE m3_route SET project_id = :tid WHERE project_id = :pid AND route_sha = :sha"),
                {"tid": target_id, "pid": rt["project_id"], "sha": rsha},
            )

    # 9. Remove extra project rows and unify workspace name
    conn.execute(text("DELETE FROM project WHERE id <> :tid"), {"tid": target_id})
    conn.execute(text("UPDATE project SET name = '默认工作区' WHERE id = :tid"), {"tid": target_id})


def upgrade():
    conn = op.get_bind()
    _ensure_is_eval_column(conn)
    unify_single_workspace(conn)


def downgrade():
    raise RuntimeError("Single workspace unification migration cannot be automatically downgraded.")
