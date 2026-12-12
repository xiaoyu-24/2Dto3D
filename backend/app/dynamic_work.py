import hashlib
import json
import logging
import os
from typing import Any

import httpx
from sqlalchemy import text

from app.agent_runner import (
    get_reading_pipeline_mode,
    render_acceptance_report,
    run_drawing_agent,
    run_modeling_phase,
    run_reading_phase,
)
from app.db import engine, one
from app.deepseek_client import DeepSeekAPIError, DeepSeekClient, normalize_web_search_mode
from app.drawing_input import prepare_attachments, prepare_drawing
from app.external_research import (
    _utc_now_iso,
    apply_external_research_to_reading_spec,
    archive_fetch_url,
    build_research_prompt_payload,
    compute_cache_key,
    filter_cached_external_items,
    format_external_research_for_modeling,
    has_unresolved_l2_gaps,
    lookup_external_cache,
    read_external_research_settings,
    resolve_research_model_config,
    save_external_archive_blob,
    save_external_cache,
    should_run_external_research,
    verify_external_items,
)
from app.ingest import put_bytes
from app.library import (
    compute_reading_spec_diff,
    derive_series_key,
    extract_drawing_version,
    extract_l3_inferred_reference,
    format_l2_modeling_context,
    format_l2_reading_naming_hint,
    format_l3_context,
    list_series_rules,
    match_l1_entry,
    match_l2_entry,
    match_l2_entry_for_reading,
    match_l3_entries,
    record_correction_logs,
)
from app.m1_sample import checked_blob, encode_json
from app.model_config import resolve_reviewer_config, resolve_runtime_config
from app.model_family import check_cross_family
from app.queue import event, live_stage
from app.reading_review import run_reviewer_crosscheck
from app.reading_spec import apply_user_confirmation_to_reading_spec, parse_confirmation_updates
from app.supplements import load_task_attachments

logger = logging.getLogger(__name__)


def _cad_queue_wait_seconds(default: float = 180.0) -> float:
    raw = os.environ.get("CAD_QUEUE_WAIT_SECONDS")
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(0.0, float(str(raw).strip()))
    except ValueError:
        return default


def _cad_runner_build(
    code: str,
    *,
    timeout_seconds: int = 90,
    require_part_manifest: bool = True,
    expected_part_manifest: dict[str, Any] | None = None,
    reading_spec: dict[str, Any] | None = None,
    independent_verify_mode: str = "shadow",
) -> dict[str, Any]:
    url = os.environ.get("CAD_RUNNER_URL", "http://cad-runner:8020").rstrip("/") + "/build"
    body: dict[str, Any] = {
        "code": code,
        "timeout_seconds": timeout_seconds,
        "require_part_manifest": bool(require_part_manifest),
    }
    if expected_part_manifest is not None:
        body["expected_part_manifest"] = expected_part_manifest
    if reading_spec is not None:
        body["reading_spec"] = reading_spec
        body["independent_verify_mode"] = independent_verify_mode if independent_verify_mode in ("shadow", "gate") else "shadow"
    http_timeout = float(timeout_seconds) + _cad_queue_wait_seconds() + 20.0
    try:
        with httpx.Client(timeout=httpx.Timeout(http_timeout, connect=10.0)) as client:
            response = client.post(url, json=body)
    except httpx.TimeoutException:
        return {"ok": False, "error": f"CAD 执行器通信超时（>{int(http_timeout)}s）", "stderr": ""}
    except httpx.HTTPError as error:
        return {"ok": False, "error": f"无法连接隔离 CAD 执行器：{type(error).__name__}", "stderr": ""}
    if response.status_code != 200:
        return {"ok": False, "error": f"CAD 执行器返回 HTTP {response.status_code}", "stderr": response.text[:1000]}
    try:
        return response.json()
    except ValueError:
        return {"ok": False, "error": "CAD 执行器返回无效 JSON", "stderr": response.text[:1000]}


def _persist_progress(stage: dict[str, Any], *, steps: list[dict[str, Any]], usage: dict[str, int],
                      manifest: dict[str, Any] | None = None, images: dict[str, bytes] | None = None) -> bool:
    with engine.begin() as conn:
        if not live_stage(conn, stage):
            return False
        output_sha = stage.get("output_sha")
        if manifest is not None:
            if images:
                manifest.setdefault("images", {}).update({k: put_bytes(conn, v).hex() for k, v in images.items()})
            output_sha = put_bytes(conn, encode_json(manifest))
            conn.execute(text("UPDATE task_stage SET output_sha=:out WHERE id=:id"),
                         {"out": output_sha, "id": stage["id"]})
        conn.execute(text("""UPDATE dynamic_run SET steps_json=:steps, usage_json=:usage
            WHERE task_id=:task"""),
            {"steps": json.dumps(steps, ensure_ascii=False), "usage": json.dumps(usage, ensure_ascii=False),
             "task": stage["task_id"]})
    return True


def fail_dynamic_stage(stage: dict[str, Any], reason: str, *, steps: list[dict[str, Any]] | None = None,
                       usage: dict[str, int] | None = None, job_code: str | None = None) -> bool:
    with engine.begin() as conn:
        if not live_stage(conn, stage):
            return False
        job_sha = put_bytes(conn, job_code.encode("utf-8")) if job_code else None
        conn.execute(text("""UPDATE dynamic_run SET
            steps_json=COALESCE(:steps, steps_json),
            usage_json=COALESCE(:usage, usage_json),
            job_code_sha=COALESCE(:job_sha, job_code_sha),
            error_text=:err
            WHERE task_id=:task"""),
            {
                "steps": json.dumps(steps, ensure_ascii=False) if steps is not None else None,
                "usage": json.dumps(usage, ensure_ascii=False) if usage is not None else None,
                "job_sha": job_sha,
                "err": reason[:2000],
                "task": stage["task_id"],
            })
        conn.execute(text("""UPDATE task_stage SET state='failed', error_code='dynamic_failed',
            error_text=:err, lease_until=NULL WHERE id=:id"""),
            {"err": reason[:1000], "id": stage["id"]})
        conn.execute(text("UPDATE product_task SET state='failed' WHERE id=:id"), {"id": stage["task_id"]})
        event(conn, stage, "dynamic_failed", {"reason": reason[:500]})
    return True


def _read_optional_json_blob(conn, sha: bytes | None) -> dict[str, Any] | None:
    if not sha:
        return None
    item = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=sha)
    if not item:
        return None
    raw = checked_blob(item["body"], sha)
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _reindex_steps(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for grp in groups:
        for st in grp:
            item = dict(st)
            item["index"] = len(merged) + 1
            merged.append(item)
    return merged


def run_dynamic_stage(
    stage: dict[str, Any],
    *,
    client_factory=None,
    cad_executor=None,
    archive_fetcher=None,
) -> bool:
    with engine.connect() as conn:
        row = one(conn, """SELECT t.id AS task_id, s.filename, s.sha, b.project_id,
            r.profile_id, r.reviewer_profile_id, r.source_kind, r.user_hint, r.user_notes,
            r.answer_text, r.answered_by, r.answered_at,
            r.reading_sha, r.reading_version, r.review_diff_sha, r.bypass_library,
            r.external_research_sha, r.refresh_external, f.body
            FROM product_task t
            JOIN source_file s ON s.id=t.source_id
            JOIN upload_batch b ON b.id=s.batch_id
            JOIN dynamic_run r ON r.task_id=t.id
            JOIN file_bytes f ON f.sha=s.sha
            WHERE t.id=:task""", task=stage["task_id"])
        if not row:
            return fail_dynamic_stage(stage, "找不到动态转化任务记录")
        config = resolve_runtime_config(conn, row["project_id"], profile_id=row["profile_id"])
        reviewer_config = (
            resolve_reviewer_config(conn, row["project_id"], reviewer_profile_id=row["reviewer_profile_id"])
            if row["reviewer_profile_id"] is not None
            else None
        )
        prev_reading_spec = _read_optional_json_blob(conn, row["reading_sha"])
        prev_review_diff = _read_optional_json_blob(conn, row["review_diff_sha"])
        prev_external_snapshot = _read_optional_json_blob(conn, row.get("external_research_sha"))
        prev_confirm_event = one(
            conn,
            """SELECT detail FROM stage_event
               WHERE stage_id=:sid AND kind='needs_confirmation'
               ORDER BY id DESC LIMIT 1""",
            sid=stage["id"],
        )
        last_rerun_event = one(
            conn,
            """SELECT detail FROM stage_event
               WHERE stage_id=:sid AND kind='rerun_requested'
               ORDER BY id DESC LIMIT 1""",
            sid=stage["id"],
        )
        att_rows = load_task_attachments(conn, stage["task_id"])
        att_bodies: dict[bytes, bytes] = {}
        for att in att_rows:
            asha = bytes(att["sha"])
            if asha in att_bodies:
                continue
            blob = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=asha)
            if blob and blob["body"] is not None:
                att_bodies[asha] = checked_blob(blob["body"], asha)
        source_bytes = checked_blob(row["body"], row["sha"])

        # Position 1 (before reading): check L1 exact reuse eligibility
        answer_text_clean = str(row["answer_text"] or "").strip()
        confirmation_used = bool(answer_text_clean)
        l1_match = (
            match_l1_entry(
                conn,
                bytes(row["sha"]),
                user_hint=row["user_hint"],
                user_notes=row.get("user_notes"),
                attachment_count=len(att_rows),
                bypass_library=bool(row.get("bypass_library")),
            )
            if (not confirmation_used and prev_reading_spec is None)
            else None
        )
        l1_blobs: dict[str, Any] = {}
        if l1_match is not None:
            l1_html_sha = l1_match.get("html_sha") or l1_match.get("ver_html_sha")
            l1_step_sha = l1_match.get("step_sha") or l1_match.get("ver_step_sha")
            l1_geo_sha = l1_match.get("geometry_sha") or l1_match.get("ver_geometry_sha")
            l1_val_sha = l1_match.get("validation_sha") or l1_match.get("ver_checklist_sha")
            l1_job_sha = l1_match.get("job_code_sha")
            l1_read_sha = l1_match.get("reading_sha")
            l1_rdiff_sha = l1_match.get("source_review_diff_sha")
            l1_val_obj = _read_optional_json_blob(conn, l1_val_sha)
            l1_read_obj = _read_optional_json_blob(conn, l1_read_sha)
            l1_rdiff_obj = _read_optional_json_blob(conn, l1_rdiff_sha)
            if all((l1_html_sha, l1_step_sha, l1_geo_sha, l1_val_sha, l1_job_sha, l1_val_obj)):
                l1_blobs = {
                    "html_sha": bytes(l1_html_sha),
                    "step_sha": bytes(l1_step_sha),
                    "geometry_sha": bytes(l1_geo_sha),
                    "validation_sha": bytes(l1_val_sha),
                    "job_sha": bytes(l1_job_sha),
                    "reading_sha": bytes(l1_read_sha) if l1_read_sha else None,
                    "review_diff_sha": bytes(l1_rdiff_sha) if l1_rdiff_sha else None,
                    "validation": l1_val_obj,
                    "reading_spec": l1_read_obj,
                    "review_diff": l1_rdiff_obj,
                }
            else:
                l1_match = None

    notes_rerun_prev_reading_sha: str | None = None
    notes_rerun_operator_id: int | None = None
    if last_rerun_event and last_rerun_event.get("detail") is not None:
        raw_rr = last_rerun_event["detail"]
        try:
            rr_det = raw_rr if isinstance(raw_rr, dict) else json.loads(raw_rr)
            if isinstance(rr_det, dict) and rr_det.get("notes_changed") and rr_det.get("prev_reading_sha"):
                notes_rerun_prev_reading_sha = str(rr_det["prev_reading_sha"])
                if rr_det.get("operator_id"):
                    notes_rerun_operator_id = int(rr_det["operator_id"])
        except (TypeError, ValueError):
            pass

    prev_question_text = ""
    if prev_confirm_event and prev_confirm_event.get("detail") is not None:
        raw_det = prev_confirm_event["detail"]
        if isinstance(raw_det, dict):
            prev_question_text = str(raw_det.get("question") or "").strip()
        else:
            try:
                parsed_det = json.loads(raw_det)
                if isinstance(parsed_det, dict):
                    prev_question_text = str(parsed_det.get("question") or "").strip()
            except (TypeError, ValueError):
                prev_question_text = ""

    # L1 short-circuit: zero model calls, zero CAD calls, identical delivery artifact SHAs
    if l1_match is not None and l1_blobs:
        try:
            drawing = prepare_drawing(source_bytes, filename=row["filename"], source_kind=row["source_kind"])
        except Exception as error:
            return fail_dynamic_stage(stage, f"图纸预处理失败：{error}")
        manifest = {
            "schema": "dynamic-drawing-v1",
            "filename": drawing.filename,
            "source_kind": drawing.source_kind,
            "source_sha256": drawing.source_sha256,
            "pages": [{k: v for k, v in page.items() if k not in ("text", "text_boxes")} for page in drawing.pages],
            "images": {},
        }
        approved_at_iso = (
            l1_match["approved_at"].isoformat(timespec="seconds") + "Z"
            if hasattr(l1_match.get("approved_at"), "isoformat")
            else str(l1_match.get("approved_at") or "")
        )
        l1_refs = {
            "mode": "l1",
            "entries": [
                {
                    "id": int(l1_match["id"]),
                    "part_number": l1_match["part_number"],
                    "drawing_version": l1_match.get("drawing_version"),
                    "approved_by": int(l1_match["approved_by"]),
                    "approved_by_login": l1_match.get("approved_by_login") or "",
                    "approved_at": approved_at_iso,
                }
            ],
        }
        zero_usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "phases": {
                "reading": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
                "review": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
                "research": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
                "modeling": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
            },
        }
        l1_steps = [
            {
                "index": 1,
                "kind": "library_l1_reused",
                "summary": f"命中正式库条目 #{l1_match['id']}（料号 {l1_match['part_number']}），直接复用已审核交付物（0 模型调用）",
                "elapsed_ms": 0,
            }
        ]
        part_number = l1_match["part_number"]
        title = (l1_match.get("source_title") or (l1_blobs.get("reading_spec") or {}).get("title") or part_number)[:200]
        actual_model = l1_match.get("source_model_name") or (config.model_name if config else "library-l1")
        report_bytes = render_acceptance_report(
            part_number=part_number,
            title=title,
            filename=row["filename"],
            source_sha256=drawing.source_sha256,
            model_name=actual_model,
            validation=l1_blobs["validation"],
            step_sha256=l1_blobs["step_sha"].hex(),
            html_sha256=l1_blobs["html_sha"].hex(),
            job_sha256=l1_blobs["job_sha"].hex(),
            usage=zero_usage,
            reading_spec=l1_blobs.get("reading_spec"),
            review_diff=l1_blobs.get("review_diff"),
            library_mode="l1",
            library_refs=l1_refs,
        )
        report_sha_hex = hashlib.sha256(report_bytes).hexdigest()
        html_check = {
            "passed": True,
            "dynamic": True,
            "library_l1": True,
            "geometry_sha256": l1_blobs["geometry_sha"].hex(),
            "html_sha256": l1_blobs["html_sha"].hex(),
            "offline_single_file": True,
        }
        step_check = {
            "passed": True,
            "dynamic": True,
            "library_l1": True,
            "geometry_sha256": l1_blobs["geometry_sha"].hex(),
            "step_sha256": l1_blobs["step_sha"].hex(),
            "report_sha256": report_sha_hex,
            "solids": l1_blobs["validation"].get("solids"),
            "checks": l1_blobs["validation"].get("checks"),
        }
        with engine.begin() as conn:
            if not live_stage(conn, stage):
                return False
            manifest["images"].update({k: put_bytes(conn, v).hex() for k, v in drawing.page_images.items()})
            output_sha = put_bytes(conn, encode_json(manifest))
            report_sha = put_bytes(conn, report_bytes)
            version_code = f"DYN-{stage['task_id']}-R{stage['attempts']}"
            geom_rev = f"G{stage['attempts']}"
            conn.execute(
                text(
                    """INSERT INTO m2_version
                       (task_id,project_id,part_number,version,geometry_revision,basis_sha,checklist_sha,
                        geometry_sha,snapshot_sha,html_sha,step_sha,report_sha,html_check,step_check,state,published_at)
                       VALUES (:task,:project,:part,:ver,:rev,:basis,:checks,:geo,:snap,:html,:step,:report,
                               :html_check,:step_check,'published',UTC_TIMESTAMP(6))
                       ON DUPLICATE KEY UPDATE
                        part_number=VALUES(part_number),version=VALUES(version),geometry_revision=VALUES(geometry_revision),
                        basis_sha=VALUES(basis_sha),checklist_sha=VALUES(checklist_sha),geometry_sha=VALUES(geometry_sha),
                        snapshot_sha=VALUES(snapshot_sha),html_sha=VALUES(html_sha),step_sha=VALUES(step_sha),
                        report_sha=VALUES(report_sha),html_check=VALUES(html_check),step_check=VALUES(step_check),
                        state='published',published_at=UTC_TIMESTAMP(6)"""
                ),
                {
                    "task": stage["task_id"],
                    "project": row["project_id"],
                    "part": part_number,
                    "ver": version_code,
                    "rev": geom_rev,
                    "basis": output_sha,
                    "checks": l1_blobs["validation_sha"],
                    "geo": l1_blobs["geometry_sha"],
                    "snap": l1_blobs["job_sha"],
                    "html": l1_blobs["html_sha"],
                    "step": l1_blobs["step_sha"],
                    "report": report_sha,
                    "html_check": encode_json(html_check).decode("utf-8"),
                    "step_check": encode_json(step_check).decode("utf-8"),
                },
            )
            conn.execute(
                text(
                    """UPDATE dynamic_run SET
                        part_number=:part, title=:title, model_name=:model,
                        reading_sha=:rsha, reading_version=:rver, review_diff_sha=:dsha,
                        job_code_sha=:job_sha, validation_sha=:val_sha,
                        library_mode='l1', library_refs_json=:lrefs, bypass_library=0,
                        steps_json=:steps, pending_question=NULL, usage_json=:usage, error_text=NULL
                        WHERE task_id=:task"""
                ),
                {
                    "part": part_number,
                    "title": title,
                    "model": actual_model,
                    "rsha": l1_blobs["reading_sha"],
                    "rver": int(l1_match.get("source_reading_version") or 1),
                    "dsha": l1_blobs["review_diff_sha"],
                    "job_sha": l1_blobs["job_sha"],
                    "val_sha": l1_blobs["validation_sha"],
                    "lrefs": json.dumps(l1_refs, ensure_ascii=False),
                    "steps": json.dumps(l1_steps, ensure_ascii=False),
                    "usage": json.dumps(zero_usage, ensure_ascii=False),
                    "task": stage["task_id"],
                },
            )
            conn.execute(
                text("UPDATE task_stage SET state='done', output_sha=:out, error_code=NULL, error_text=NULL, lease_until=NULL WHERE id=:id"),
                {"out": output_sha, "id": stage["id"]},
            )
            conn.execute(text("UPDATE product_task SET state='published' WHERE id=:id"), {"id": stage["task_id"]})
            event(
                conn,
                stage,
                "published",
                {
                    "part_number": part_number,
                    "version": version_code,
                    "library_mode": "l1",
                    "library_entry_id": int(l1_match["id"]),
                    "step_sha256": l1_blobs["step_sha"].hex(),
                    "html_sha256": l1_blobs["html_sha"].hex(),
                    "report_sha256": report_sha_hex,
                },
            )
        return True

    if not config:
        return fail_dynamic_stage(
            stage,
            "系统尚未配置可用的模型供应商（或所选供应商已停用/删除）。请联系管理员在「模型供应商」中配置并启用后重试。",
        )

    if row["reviewer_profile_id"] is not None:
        if not reviewer_config:
            return fail_dynamic_stage(
                stage,
                "本次任务绑定的评审模型供应商已停用、删除或缺少独立 API Key，请在任务详情重新选择不同源的评审模型（或取消评审）后重试。",
            )
        cross_ok, cross_reason = check_cross_family(
            config.model_name,
            reviewer_config.model_name,
            modeling_provider=config.provider_type,
            reviewer_provider=reviewer_config.provider_type,
            modeling_base_url=config.base_url,
            reviewer_base_url=reviewer_config.base_url,
        )
        if not cross_ok:
            return fail_dynamic_stage(stage, f"任务启动前不同源校验失败：{cross_reason}")

    try:
        drawing = prepare_drawing(source_bytes, filename=row["filename"], source_kind=row["source_kind"])
    except Exception as error:
        return fail_dynamic_stage(stage, f"图纸预处理失败：{error}")

    skipped_attachments: list[dict[str, Any]] = []
    prepared_attachments = prepare_attachments(att_rows, att_bodies, skipped=skipped_attachments)
    att_images: dict[str, bytes] = {}
    for att in prepared_attachments:
        att_images.update(att.page_images)

    manifest: dict[str, Any] = {
        "schema": "dynamic-drawing-v1",
        "filename": drawing.filename,
        "source_kind": drawing.source_kind,
        "source_sha256": drawing.source_sha256,
        "pages": [{k: v for k, v in page.items() if k not in ("text", "text_boxes")} for page in drawing.pages],
        "images": {},
    }
    if not _persist_progress(stage, steps=[], usage={"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
                             manifest=manifest, images={**drawing.page_images, **att_images}):
        return False

    with engine.begin() as conn:
        if not live_stage(conn, stage):
            return False
        update_params: dict[str, Any] = {
            "pid": config.profile_id,
            "pname": config.provider_name or config.model_name,
            "proto": config.protocol,
            "model": config.model_name,
            "task": stage["task_id"],
        }
        rev_sql = ""
        if reviewer_config is not None:
            rev_sql = (
                ", reviewer_profile_id=:rpid, reviewer_provider_name=:rpname, "
                "reviewer_model_protocol=:rproto, reviewer_model_name=:rmodel"
            )
            update_params.update(
                rpid=reviewer_config.profile_id,
                rpname=reviewer_config.provider_name or reviewer_config.model_name,
                rproto=reviewer_config.protocol,
                rmodel=reviewer_config.model_name,
            )
        conn.execute(
            text(
                f"""UPDATE dynamic_run SET
                    profile_id=:pid, provider_name=:pname, model_protocol=:proto, model_name=:model
                    {rev_sql}, error_text=NULL
                    WHERE task_id=:task"""
            ),
            update_params,
        )
        conn.execute(text("UPDATE product_task SET state='modeling' WHERE id=:id"), {"id": stage["task_id"]})

    make_client = client_factory or DeepSeekClient
    client = make_client(config)
    executor = cad_executor or _cad_runner_build
    pipeline_mode = get_reading_pipeline_mode()

    reading_spec: dict[str, Any] | None = None
    review_diff: dict[str, Any] | None = None
    reading_sha_bytes: bytes | None = row["reading_sha"]
    reading_version = int(row["reading_version"] or 0)
    review_diff_sha_bytes: bytes | None = row["review_diff_sha"]
    phase_steps: list[list[dict[str, Any]]] = []
    if skipped_attachments:
        phase_steps.append([
            {
                "index": idx,
                "kind": "attachment_skipped",
                "summary": f"跳过无法解析的附件 {s['index']}《{s['filename']}》：{s['reason']}",
                "elapsed_ms": 0,
            }
            for idx, s in enumerate(skipped_attachments, 1)
        ])
    phase_zooms: dict[str, bytes] = {}
    phase_usage: dict[str, dict[str, int]] = {
        "reading": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
        "review": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
        "research": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
        "modeling": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
    }

    def combined_usage() -> dict[str, Any]:
        phases_out = {
            k: dict(v)
            for k, v in phase_usage.items()
            if k != "research" or any(v.values())
        }
        return {
            "input_tokens": sum(p["input_tokens"] for p in phase_usage.values()),
            "output_tokens": sum(p["output_tokens"] for p in phase_usage.values()),
            "cache_read_input_tokens": sum(p["cache_read_input_tokens"] for p in phase_usage.values()),
            "phases": phases_out,
        }

    def on_step_for(phase_name: str):
        def _cb(steps, u):
            phase_usage[phase_name] = {
                "input_tokens": int(u.get("input_tokens") or 0),
                "output_tokens": int(u.get("output_tokens") or 0),
                "cache_read_input_tokens": int(u.get("cache_read_input_tokens") or 0),
            }
            _persist_progress(stage, steps=_reindex_steps(phase_steps + [steps]), usage=combined_usage())
        return _cb

    def persist_reading_and_review(*, zoom_blobs: dict[str, bytes] | None = None):
        with engine.begin() as conn:
            if not live_stage(conn, stage):
                return False
            if zoom_blobs:
                manifest["images"].update({k: put_bytes(conn, v).hex() for k, v in zoom_blobs.items()})
            r_sha = put_bytes(conn, encode_json(reading_spec)) if reading_spec is not None else reading_sha_bytes
            d_sha = put_bytes(conn, encode_json(review_diff)) if review_diff is not None else review_diff_sha_bytes
            out_sha = put_bytes(conn, encode_json(manifest))
            conn.execute(
                text("""UPDATE dynamic_run SET
                    reading_sha=:rsha, reading_version=:rver, review_diff_sha=:dsha
                    WHERE task_id=:task"""),
                {"rsha": r_sha, "rver": reading_version, "dsha": d_sha, "task": stage["task_id"]},
            )
            conn.execute(text("UPDATE task_stage SET output_sha=:out WHERE id=:id"), {"out": out_sha, "id": stage["id"]})
            return r_sha, d_sha

    outcome: dict[str, Any] | None = None
    fallback_to_legacy = pipeline_mode == "legacy"
    library_mode: str | None = None
    library_refs: dict[str, Any] | None = None
    external_snapshot: dict[str, Any] | None = prev_external_snapshot
    external_research_sha_bytes: bytes | None = row.get("external_research_sha")
    external_modeling_ctx: str | None = format_external_research_for_modeling(prev_external_snapshot) or None

    if not fallback_to_legacy:
        if prev_reading_spec is not None and confirmation_used:
            updates = parse_confirmation_updates(answer_text_clean, prev_reading_spec, review_diff=prev_review_diff)
            reading_spec = apply_user_confirmation_to_reading_spec(
                prev_reading_spec,
                answer_text_clean,
                updates,
                drawing=drawing,
                question=prev_question_text,
            )
            reading_version = int(reading_spec["version"])
            review_diff = prev_review_diff
            res_pair = persist_reading_and_review()
            if res_pair is False:
                return False
            reading_sha_bytes, review_diff_sha_bytes = res_pair
            if row.get("answered_by"):
                with engine.begin() as conn:
                    existing_conf = one(
                        conn,
                        "SELECT id FROM reading_correction_log WHERE task_id=:tid AND `trigger`='confirmation' LIMIT 1",
                        tid=stage["task_id"],
                    )
                    if not existing_conf:
                        cdiff = compute_reading_spec_diff(prev_reading_spec, reading_spec)
                        centries = [{**it, "reason": answer_text_clean} for it in cdiff["items"]] or [
                            {"field_path": "confirmation", "before": None, "after": {"answer": answer_text_clean}, "reason": answer_text_clean}
                        ]
                        record_correction_logs(
                            conn,
                            task_id=stage["task_id"],
                            drawing_sha=bytes(row["sha"]),
                            part_number=(reading_spec.get("part_number") or {}).get("value"),
                            drawing_version=extract_drawing_version(reading_spec),
                            trigger="confirmation",
                            entries=centries,
                            operator_id=int(row["answered_by"]),
                        )
            phase_steps.append([
                {
                    "index": 1,
                    "kind": "reading_revised",
                    "summary": f"已采纳人工确认并升级读图规格至 v{reading_version}",
                    "elapsed_ms": 0,
                }
            ])
        else:
            pre_reading_lib_ctx: str | None = None
            if not bool(row.get("bypass_library")):
                with engine.connect() as conn:
                    pre_l2 = match_l2_entry_for_reading(
                        conn,
                        user_hint=row["user_hint"],
                        filename=row["filename"],
                        drawing_sha=bytes(row["sha"]),
                    )
                    if pre_l2 is not None:
                        pre_reading_lib_ctx = format_l2_reading_naming_hint(pre_l2) or None
                    elif row["user_hint"]:
                        pre_rules = list_series_rules(conn)
                        pre_skey = derive_series_key(row["user_hint"], rules=pre_rules)
                        if pre_skey:
                            pre_entries = match_l3_entries(conn, pre_skey, exclude_drawing_sha=bytes(row["sha"]), limit=3)
                            if pre_entries:
                                pre_ref = extract_l3_inferred_reference(pre_entries)
                                pre_reading_lib_ctx = format_l3_context(pre_ref, phase="reading") or None

            read_res = run_reading_phase(
                drawing=drawing,
                client=client,
                user_hint=row["user_hint"],
                user_notes=row.get("user_notes"),
                attachments=prepared_attachments,
                confirmation_answer=answer_text_clean or None,
                allow_confirmation=not confirmation_used,
                library_context=pre_reading_lib_ctx,
                max_steps=min(config.max_steps, 6),
                on_step=on_step_for("reading"),
            )
            phase_usage["reading"] = {k: int((read_res.get("usage") or {}).get(k) or 0) for k in phase_usage["reading"]}
            phase_zooms.update(read_res.get("zooms") or {})
            if read_res["status"] == "needs_confirmation":
                outcome = {
                    **read_res,
                    "steps": _reindex_steps(phase_steps + [read_res.get("steps") or []]),
                    "usage": combined_usage(),
                }
            elif read_res["status"] != "succeeded":
                if pipeline_mode == "gate":
                    return fail_dynamic_stage(
                        stage,
                        read_res.get("error") or "读图阶段未能产出合法 reading_spec",
                        steps=_reindex_steps([read_res.get("steps") or []]),
                        usage=combined_usage(),
                    )
                logger.warning("reading_failed in shadow mode for task=%s: %s", stage["task_id"], read_res.get("error"))
                if read_res["status"] != "reading_skipped_legacy_tool":
                    phase_steps.append(read_res.get("steps") or [])
                fallback_to_legacy = True
            else:
                reading_spec = read_res["reading_spec"]
                if confirmation_used:
                    reading_spec = {
                        **reading_spec,
                        "confirmation_history": [
                            {"round": 1, "question": prev_question_text, "answer": answer_text_clean}
                        ],
                    }
                reading_version = int(reading_spec["version"])
                phase_steps.append(read_res.get("steps") or [])
                if reviewer_config is not None:
                    rev_res = run_reviewer_crosscheck(
                        reviewer_config,
                        drawing,
                        reading_spec,
                        client_factory=make_client,
                        user_hint=row["user_hint"],
                    )
                    review_diff = rev_res["review_diff"]
                    phase_usage["review"] = {k: int((rev_res.get("usage") or {}).get(k) or 0) for k in phase_usage["review"]}
                    phase_zooms.update(rev_res.get("crop_images") or {})
                    phase_steps.append([
                        {
                            "index": 1,
                            "kind": "review_crosscheck",
                            "summary": f"评审盲读完成（{reviewer_config.model_name}）：结论 {review_diff.get('status')}",
                            "elapsed_ms": int((rev_res.get("usage") or {}).get("elapsed_ms") or 0),
                        }
                    ])
                res_pair = persist_reading_and_review(zoom_blobs=phase_zooms)
                if res_pair is False:
                    return False
                reading_sha_bytes, review_diff_sha_bytes = res_pair

                # Log spec diff caused by human notes_rerun (never on pure LLM runs)
                if notes_rerun_prev_reading_sha and notes_rerun_operator_id:
                    try:
                        prev_sha_b = bytes.fromhex(notes_rerun_prev_reading_sha)
                    except ValueError:
                        prev_sha_b = None
                    if prev_sha_b:
                        with engine.begin() as conn:
                            old_spec_n = _read_optional_json_blob(conn, prev_sha_b)
                            if old_spec_n:
                                ndiff = compute_reading_spec_diff(old_spec_n, reading_spec)
                                if ndiff["items"]:
                                    record_correction_logs(
                                        conn,
                                        task_id=stage["task_id"],
                                        drawing_sha=bytes(row["sha"]),
                                        part_number=(reading_spec.get("part_number") or {}).get("value"),
                                        drawing_version=extract_drawing_version(reading_spec),
                                        trigger="notes_rerun",
                                        entries=[{**it, "reason": row.get("user_notes") or "修改补充资料后重跑"} for it in ndiff["items"]],
                                        operator_id=notes_rerun_operator_id,
                                    )

                if pipeline_mode == "gate" and outcome is None:
                    all_conflicts = list((review_diff or {}).get("conflicts") or []) + list(reading_spec.get("conflicts") or [])
                    rev_bad = bool(review_diff and review_diff.get("status") in ("disputed", "reviewer_error"))
                    if all_conflicts or rev_bad:
                        if not all_conflicts:
                            all_conflicts = [{"id": "review", "desc": "评审模型返回异常", "detail": review_diff.get("status")}]
                        if confirmation_used:
                            phase_steps.append([
                                {
                                    "index": 1,
                                    "kind": "review_conflicts_unconfirmed",
                                    "summary": f"本任务已用完人工确认次数：{len(all_conflicts)} 项分歧未经人工确认，按建模读数执行",
                                    "elapsed_ms": 0,
                                }
                            ])
                        else:
                            first_crop = next((c.get("crop_image_key") for c in all_conflicts if c.get("crop_image_key")), None)
                            if not first_crop or first_crop not in manifest["images"]:
                                first_crop = next(iter(manifest["images"].keys()), "page-1")
                            first_page = int((all_conflicts[0].get("page") if all_conflicts else 1) or 1)
                            outcome = {
                                "status": "needs_confirmation",
                                "pending_question": {
                                    "kind": "reading_review_conflict",
                                    "question": f"读图自洽或评审交叉复核发现 {len(all_conflicts)} 项分歧，请核对图纸后输入确认值（例如 D1=848 或「确认按原图执行」）：",
                                    "page": first_page,
                                    "image_key": first_crop,
                                    "choices": ["确认按建模读数执行", "按评审读数修正"],
                                    "conflicts": all_conflicts,
                                },
                                "steps": _reindex_steps(phase_steps),
                                "zooms": phase_zooms,
                                "usage": combined_usage(),
                                "actual_model": read_res.get("actual_model") or config.model_name,
                                "job_code": None,
                            }

        if outcome is None and not fallback_to_legacy and reading_spec is not None:
            # Position 2 (after blind review, before modeling): L2 same-part-number or L3 same-series match
            modeling_library_ctx: str | None = None
            l2_entry_matched: dict[str, Any] | None = None
            spec_pn = str((reading_spec.get("part_number") or {}).get("value") or "").strip()
            if not bool(row.get("bypass_library")):
                with engine.connect() as conn:
                    l2_entry = match_l2_entry(conn, spec_pn, bytes(row["sha"]))
                    l2_entry_matched = l2_entry
                    if l2_entry is not None:
                        spec_diff = compute_reading_spec_diff(l2_entry.get("reading_spec"), reading_spec)
                        modeling_library_ctx = format_l2_modeling_context(
                            l2_entry,
                            l2_entry.get("job_code") or "",
                            spec_diff,
                        )
                        library_mode = "l2"
                        library_refs = {
                            "mode": "l2",
                            "entries": [
                                {
                                    "id": int(l2_entry["id"]),
                                    "part_number": l2_entry["part_number"],
                                    "drawing_version": l2_entry.get("drawing_version"),
                                    "approved_by_login": l2_entry.get("approved_by_login") or "",
                                }
                            ],
                            "diff": spec_diff,
                            "changed_item_ids": spec_diff["changed_item_ids"],
                        }
                        phase_steps.append([
                            {
                                "index": 1,
                                "kind": "library_l2",
                                "summary": f"命中正式库 L2 条目 #{l2_entry['id']}（变化 {len(spec_diff['changed_item_ids'])} 项），已注入旧脚本与差异清单",
                                "elapsed_ms": 0,
                            }
                        ])
                    else:
                        rules = list_series_rules(conn)
                        series_key = derive_series_key(
                            spec_pn,
                            reading_spec=reading_spec,
                            review_diff=review_diff,
                            rules=rules,
                        )
                        if series_key:
                            l3_entries = match_l3_entries(
                                conn,
                                series_key,
                                exclude_drawing_sha=bytes(row["sha"]),
                                limit=3,
                            )
                            if l3_entries:
                                l3_ref = extract_l3_inferred_reference(l3_entries, current_spec=reading_spec)
                                if l3_ref["injected_parts"] or l3_ref["conflicts"]:
                                    modeling_library_ctx = format_l3_context(l3_ref, phase="modeling") or None
                                    library_mode = "l3"
                                    library_refs = {
                                        "mode": "l3",
                                        "series_key": series_key,
                                        "entries": l3_ref["entries"],
                                        "injected_parts": l3_ref["injected_parts"],
                                        "inferred_notes": l3_ref.get("inferred_notes") or [],
                                        "conflicts": l3_ref["conflicts"],
                                    }
                                    phase_steps.append([
                                        {
                                            "index": 1,
                                            "kind": "library_l3",
                                            "summary": (
                                                f"命中正式库 L3 同系列（{series_key}）：注入 {len(l3_ref['injected_parts'])} 项推断参考"
                                                + (f"，忽略 {len(l3_ref['conflicts'])} 项与图纸冲突参考" if l3_ref["conflicts"] else "")
                                            ),
                                            "elapsed_ms": 0,
                                        }
                                    ])

            # Phase 2.5: Controlled external research (after blind review & L2/L3 match, before modeling)
            if not (confirmation_used and prev_external_snapshot is not None):
                with engine.connect() as conn:
                    ext_settings = read_external_research_settings(conn)
                    research_cfg = resolve_research_model_config(conn, row["project_id"], config, ext_settings)
                    ext_gaps = [g for g in (reading_spec.get("knowledge_gaps") or []) if isinstance(g, dict)]
                    ext_allowed = ext_settings.get("research_allowed_domains") or []
                    ext_mfr = str(reading_spec.get("manufacturer") or "").strip()
                    cache_key = (
                        compute_cache_key(spec_pn, ext_mfr, ext_gaps, ext_allowed)
                        if (spec_pn and ext_gaps and ext_allowed)
                        else None
                    )
                    cached_hit = (
                        lookup_external_cache(conn, cache_key)
                        if (cache_key is not None and bool(ext_settings.get("external_research_enabled")))
                        else None
                    )

                l2_unresolved = has_unresolved_l2_gaps(reading_spec, l2_entry_matched) if library_mode == "l2" else False
                refresh_ext = bool(row.get("refresh_external"))
                eligible_for_ext, gate_reason = should_run_external_research(
                    settings=ext_settings,
                    reading_spec=reading_spec,
                    research_config=research_cfg,
                    library_mode=library_mode,
                    has_valid_cache=False,
                    refresh_external=refresh_ext,
                    l2_has_unresolved_gaps=l2_unresolved,
                )

                if eligible_for_ext and cached_hit is not None and not refresh_ext:
                    cached_sha, cached_snap = cached_hit
                    rechecked = filter_cached_external_items(
                        cached_snap.get("accepted_items") or [],
                        reading_spec,
                    )
                    accepted_cached = rechecked["accepted_items"]
                    new_disc = rechecked["discarded_items"]
                    new_conf = rechecked["conflicts"]
                    new_crit = rechecked["critical_conflicts"]
                    external_snapshot = {
                        **cached_snap,
                        "cached": True,
                        "accepted_items": accepted_cached,
                        "discarded_items": list(cached_snap.get("discarded_items") or []) + new_disc,
                        "conflicts": list(cached_snap.get("conflicts") or []) + new_conf,
                        "critical_conflicts": list(cached_snap.get("critical_conflicts") or []) + new_crit,
                    }
                    if accepted_cached:
                        reading_spec = apply_external_research_to_reading_spec(reading_spec, accepted_cached, drawing=drawing)
                        reading_version = int(reading_spec["version"])
                        res_pair = persist_reading_and_review()
                        if res_pair is False:
                            return False
                        reading_sha_bytes, review_diff_sha_bytes = res_pair
                    with engine.begin() as conn:
                        if not live_stage(conn, stage):
                            return False
                        if new_disc or new_conf:
                            external_research_sha_bytes = put_bytes(conn, encode_json(external_snapshot))
                        else:
                            external_research_sha_bytes = cached_sha
                        conn.execute(
                            text("UPDATE dynamic_run SET external_research_sha=:esha WHERE task_id=:task"),
                            {"esha": external_research_sha_bytes, "task": stage["task_id"]},
                        )
                    external_modeling_ctx = format_external_research_for_modeling(external_snapshot) or None
                    phase_steps.append([
                        {
                            "index": 1,
                            "kind": "external_research_cached",
                            "summary": (
                                f"命中外部资料缓存（采纳 {len(accepted_cached)} 项，"
                                f"丢弃 {len(external_snapshot.get('discarded_items') or [])} 项，"
                                f"冲突 {len(new_conf)} 项，跳过重复联网）"
                            ),
                            "elapsed_ms": 0,
                        }
                    ])
                    if new_crit and pipeline_mode == "gate":
                        if confirmation_used:
                            phase_steps.append([
                                {
                                    "index": 1,
                                    "kind": "external_conflicts_unconfirmed",
                                    "summary": f"本任务已用完人工确认次数：{len(new_crit)} 项外部资料关键冲突已以图纸为准丢弃并继续建模",
                                    "elapsed_ms": 0,
                                }
                            ])
                        else:
                            first_img = next(iter(manifest["images"].keys()), "page-1")
                            formatted_conflicts = [
                                {
                                    "id": str(c.get("dimension_id") or c.get("field") or "external"),
                                    "desc": str(c.get("desc") or c.get("field") or "外部资料冲突"),
                                    "modeling_value": c.get("drawing_value"),
                                    "reviewer_value": c.get("external_value"),
                                    "note": str(c.get("detail") or ""),
                                }
                                for c in new_crit
                            ]
                            outcome = {
                                "status": "needs_confirmation",
                                "pending_question": {
                                    "kind": "external_research_conflict",
                                    "question": f"外部资料检索发现 {len(new_crit)} 项与图纸关键尺寸/型号/接线冲突（默认以图纸为准），请确认是否按原图执行或指定数值：",
                                    "page": 1,
                                    "image_key": first_img,
                                    "choices": ["确认按原图执行"],
                                    "conflicts": formatted_conflicts,
                                },
                                "steps": _reindex_steps(phase_steps),
                                "zooms": phase_zooms,
                                "usage": combined_usage(),
                                "actual_model": config.model_name,
                                "job_code": None,
                            }
                elif eligible_for_ext and research_cfg is not None:
                    outbound_payload = build_research_prompt_payload(reading_spec, ext_allowed)
                    research_client = make_client(research_cfg)
                    try:
                        raw_res = research_client.research(
                            outbound_payload,
                            allowed_domains=ext_allowed,
                            max_searches=int(ext_settings.get("research_max_searches") or 3),
                            max_fetches=int(ext_settings.get("research_max_fetches") or 5),
                            timeout_seconds=min(int(research_cfg.timeout_seconds or 120), 120),
                        )
                    except (DeepSeekAPIError, ValueError) as exc:
                        raw_res = {
                            "supported": False,
                            "reason": f"外部检索调用异常：{exc}",
                            "raw_text": "",
                            "parsed_json": None,
                            "sources": [],
                            "citations": [],
                            "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
                            "elapsed_ms": 0,
                            "mode": normalize_web_search_mode(research_cfg.web_search_mode),
                            "model_name": research_cfg.model_name,
                        }

                    r_usage = raw_res.get("usage") or {}
                    for uk in phase_usage["research"]:
                        phase_usage["research"][uk] += int(r_usage.get(uk) or 0)

                    if not raw_res.get("supported"):
                        external_snapshot = {
                            "schema": "external-research-v1",
                            "status": "unsupported",
                            "reason": f"未执行外部检索：{raw_res.get('reason') or '所选供应商不支持联网搜索'}",
                            "cached": False,
                            "model_name": raw_res.get("model_name") or research_cfg.model_name,
                            "web_search_mode": raw_res.get("mode") or "none",
                            "retrieved_at": _utc_now_iso(),
                            "input": outbound_payload,
                            "sources": [],
                            "citations": [],
                            "accepted_items": [],
                            "discarded_items": [],
                            "conflicts": [],
                            "critical_conflicts": [],
                            "archive_warnings": [],
                            "archived_count": 0,
                        }
                        with engine.begin() as conn:
                            if not live_stage(conn, stage):
                                return False
                            external_research_sha_bytes = put_bytes(conn, encode_json(external_snapshot))
                            conn.execute(
                                text("UPDATE dynamic_run SET external_research_sha=:esha WHERE task_id=:task"),
                                {"esha": external_research_sha_bytes, "task": stage["task_id"]},
                            )
                        phase_steps.append([
                            {
                                "index": 1,
                                "kind": "external_research_skipped",
                                "summary": external_snapshot["reason"],
                                "elapsed_ms": int(raw_res.get("elapsed_ms") or 0),
                            }
                        ])
                    else:
                        parsed_obj = raw_res.get("parsed_json")
                        candidate_items = (
                            parsed_obj.get("items")
                            if isinstance(parsed_obj, dict) and isinstance(parsed_obj.get("items"), list)
                            else []
                        )
                        verified = verify_external_items(
                            candidate_items,
                            reading_spec=reading_spec,
                            sources=raw_res.get("sources") or [],
                            citations=raw_res.get("citations") or [],
                            allowed_domains=ext_allowed,
                        )
                        accepted_items = verified["accepted_items"]
                        discarded_items = verified["discarded_items"]
                        ext_conflicts = verified["conflicts"]
                        ext_critical_conflicts = verified["critical_conflicts"]

                        archive_records: list[dict[str, Any]] = []
                        archive_warnings: list[str] = []
                        if bool(ext_settings.get("research_archive_fetch")) and accepted_items:
                            fetcher = archive_fetcher or archive_fetch_url
                            seen_urls: set[str] = set()
                            for it in accepted_items:
                                u = str(it.get("url") or "").strip()
                                if not u or u in seen_urls:
                                    continue
                                seen_urls.add(u)
                                fetched = fetcher(u, allowed_domains=ext_allowed)
                                if fetched.get("ok") and fetched.get("body"):
                                    archive_records.append(fetched)
                                elif fetched.get("warning"):
                                    archive_warnings.append(str(fetched["warning"]))

                        external_snapshot = {
                            "schema": "external-research-v1",
                            "status": "completed",
                            "reason": "已完成外部资料联网检索与三道平台核验",
                            "cached": False,
                            "model_name": raw_res.get("model_name") or research_cfg.model_name,
                            "web_search_mode": raw_res.get("mode") or research_cfg.web_search_mode,
                            "retrieved_at": _utc_now_iso(),
                            "input": outbound_payload,
                            "raw_text": str(raw_res.get("raw_text") or "")[:8000],
                            "sources": raw_res.get("sources") or [],
                            "citations": raw_res.get("citations") or [],
                            "accepted_items": accepted_items,
                            "discarded_items": discarded_items,
                            "conflicts": ext_conflicts,
                            "critical_conflicts": ext_critical_conflicts,
                            "archive_warnings": archive_warnings,
                            "archived_count": len(archive_records),
                        }
                        with engine.begin() as conn:
                            if not live_stage(conn, stage):
                                return False
                            external_research_sha_bytes = put_bytes(conn, encode_json(external_snapshot))
                            for rec in archive_records:
                                bsha = put_bytes(conn, rec["body"])
                                save_external_archive_blob(
                                    conn,
                                    snapshot_sha=external_research_sha_bytes,
                                    url=rec["url"],
                                    blob_sha=bsha,
                                    content_type=rec["content_type"],
                                    byte_count=rec["byte_count"],
                                )
                            if cache_key is not None:
                                save_external_cache(
                                    conn,
                                    cache_key=cache_key,
                                    part_number=spec_pn,
                                    manufacturer=ext_mfr,
                                    snapshot_sha=external_research_sha_bytes,
                                    ttl_days=int(ext_settings.get("research_cache_ttl_days") or 180),
                                )
                            conn.execute(
                                text("UPDATE dynamic_run SET external_research_sha=:esha WHERE task_id=:task"),
                                {"esha": external_research_sha_bytes, "task": stage["task_id"]},
                            )

                        if accepted_items:
                            reading_spec = apply_external_research_to_reading_spec(reading_spec, accepted_items, drawing=drawing)
                            reading_version = int(reading_spec["version"])
                            res_pair = persist_reading_and_review()
                            if res_pair is False:
                                return False
                            reading_sha_bytes, review_diff_sha_bytes = res_pair
                            external_modeling_ctx = format_external_research_for_modeling(external_snapshot) or None

                        phase_steps.append([
                            {
                                "index": 1,
                                "kind": "external_research",
                                "summary": (
                                    f"外部资料检索完成（{external_snapshot['model_name']} · {external_snapshot['web_search_mode']}）："
                                    f"采纳 {len(accepted_items)} 项，丢弃 {len(discarded_items)} 项，冲突 {len(ext_conflicts)} 项"
                                ),
                                "elapsed_ms": int(raw_res.get("elapsed_ms") or 0),
                            }
                        ])

                        if ext_critical_conflicts and pipeline_mode == "gate":
                            if confirmation_used:
                                phase_steps.append([
                                    {
                                        "index": 1,
                                        "kind": "external_conflicts_unconfirmed",
                                        "summary": f"本任务已用完人工确认次数：{len(ext_critical_conflicts)} 项外部资料关键冲突已以图纸为准丢弃并继续建模",
                                        "elapsed_ms": 0,
                                    }
                                ])
                            else:
                                first_img = next(iter(manifest["images"].keys()), "page-1")
                                formatted_conflicts = [
                                    {
                                        "id": str(c.get("dimension_id") or c.get("field") or "external"),
                                        "desc": str(c.get("desc") or c.get("field") or "外部资料冲突"),
                                        "modeling_value": c.get("drawing_value"),
                                        "reviewer_value": c.get("external_value"),
                                        "note": str(c.get("detail") or ""),
                                    }
                                    for c in ext_critical_conflicts
                                ]
                                outcome = {
                                    "status": "needs_confirmation",
                                    "pending_question": {
                                        "kind": "external_research_conflict",
                                        "question": f"外部资料检索发现 {len(ext_critical_conflicts)} 项与图纸关键尺寸/型号/接线冲突（默认以图纸为准），请确认是否按原图执行或指定数值：",
                                        "page": 1,
                                        "image_key": first_img,
                                        "choices": ["确认按原图执行"],
                                        "conflicts": formatted_conflicts,
                                    },
                                    "steps": _reindex_steps(phase_steps),
                                    "zooms": phase_zooms,
                                    "usage": combined_usage(),
                                    "actual_model": config.model_name,
                                    "job_code": None,
                                }
                elif bool(ext_settings.get("external_research_enabled")) and ext_gaps:
                    # Enabled with gaps, but skipped (e.g., provider does not support web search) -> record transparently
                    external_snapshot = {
                        "schema": "external-research-v1",
                        "status": "unsupported" if "不支持联网搜索" in gate_reason else "skipped",
                        "reason": gate_reason,
                        "cached": False,
                        "model_name": research_cfg.model_name if research_cfg else config.model_name,
                        "web_search_mode": normalize_web_search_mode(research_cfg.web_search_mode) if research_cfg else "none",
                        "retrieved_at": _utc_now_iso(),
                        "accepted_items": [],
                        "discarded_items": [],
                        "conflicts": [],
                        "critical_conflicts": [],
                        "archive_warnings": [],
                        "archived_count": 0,
                    }
                    with engine.begin() as conn:
                        if not live_stage(conn, stage):
                            return False
                        external_research_sha_bytes = put_bytes(conn, encode_json(external_snapshot))
                        conn.execute(
                            text("UPDATE dynamic_run SET external_research_sha=:esha WHERE task_id=:task"),
                            {"esha": external_research_sha_bytes, "task": stage["task_id"]},
                        )
                    phase_steps.append([
                        {
                            "index": 1,
                            "kind": "external_research_skipped",
                            "summary": gate_reason,
                            "elapsed_ms": 0,
                        }
                    ])

            if outcome is None:
                mod_res = run_modeling_phase(
                    drawing=drawing,
                    reading_spec=reading_spec,
                    client=client,
                    cad_executor=executor,
                    user_hint=row["user_hint"],
                    user_notes=row.get("user_notes"),
                    attachments=prepared_attachments,
                    confirmation_answer=answer_text_clean or None,
                    allow_confirmation=not confirmation_used,
                    library_context=modeling_library_ctx,
                    external_context=external_modeling_ctx,
                    existing_zooms={k: v for k, v in phase_zooms.items() if k.startswith("zoom-")},
                    independent_verify_mode=pipeline_mode,
                    max_steps=config.max_steps,
                    on_step=on_step_for("modeling"),
                )
                phase_usage["modeling"] = {k: int((mod_res.get("usage") or {}).get(k) or 0) for k in phase_usage["modeling"]}
                combined_zooms = {**phase_zooms, **(mod_res.get("zooms") or {})}
                outcome = {
                    **mod_res,
                    "steps": _reindex_steps(phase_steps + [mod_res.get("steps") or []]),
                    "zooms": combined_zooms,
                    "usage": combined_usage(),
                }

    if outcome is None:
        outcome = run_drawing_agent(
            drawing=drawing,
            client=client,
            cad_executor=executor,
            user_hint=row["user_hint"],
            user_notes=row.get("user_notes"),
            attachments=prepared_attachments,
            confirmation_answer=answer_text_clean or None,
            allow_confirmation=not confirmation_used,
            max_steps=config.max_steps,
            on_step=on_step_for("modeling"),
        )
        phase_usage["modeling"] = {k: int((outcome.get("usage") or {}).get(k) or 0) for k in phase_usage["modeling"]}
        outcome = {
            **outcome,
            "steps": _reindex_steps(phase_steps + [outcome.get("steps") or []]),
            "usage": combined_usage(),
        }

    if outcome["status"] == "needs_confirmation":
        with engine.begin() as conn:
            if not live_stage(conn, stage):
                return False
            if outcome.get("zooms"):
                manifest["images"].update({k: put_bytes(conn, v).hex() for k, v in outcome["zooms"].items()})
            output_sha = put_bytes(conn, encode_json(manifest))
            conn.execute(text("""UPDATE dynamic_run SET
                steps_json=:steps, usage_json=:usage, pending_question=:question, error_text=NULL
                WHERE task_id=:task"""),
                {
                    "steps": json.dumps(outcome["steps"], ensure_ascii=False),
                    "usage": json.dumps(outcome["usage"], ensure_ascii=False),
                    "question": json.dumps(outcome["pending_question"], ensure_ascii=False),
                    "task": stage["task_id"],
                })
            conn.execute(text("""UPDATE task_stage SET state='waiting', output_sha=:out, lease_until=NULL
                WHERE id=:id"""), {"out": output_sha, "id": stage["id"]})
            conn.execute(text("UPDATE product_task SET state='needs_confirmation' WHERE id=:id"),
                         {"id": stage["task_id"]})
            event(conn, stage, "needs_confirmation", {"question": outcome["pending_question"]["question"][:300]})
        return True

    if outcome["status"] != "succeeded":
        return fail_dynamic_stage(
            stage,
            outcome.get("error") or "模型未能完成 3D 转化",
            steps=outcome.get("steps"),
            usage=outcome.get("usage"),
            job_code=outcome.get("job_code"),
        )

    step_bytes = outcome["step_bytes"]
    html_bytes = outcome["html_bytes"]
    job_bytes = outcome["job_code"].encode("utf-8")
    validation = outcome["validation"]
    validation_bytes = encode_json(validation)
    part_number = outcome["part_number"]
    title = outcome["title"]
    actual_model = outcome.get("actual_model") or config.model_name

    step_sha_hex = hashlib.sha256(step_bytes).hexdigest()
    html_sha_hex = hashlib.sha256(html_bytes).hexdigest()
    job_sha_hex = hashlib.sha256(job_bytes).hexdigest()
    validation_sha_hex = hashlib.sha256(validation_bytes).hexdigest()

    report_bytes = render_acceptance_report(
        part_number=part_number,
        title=title,
        filename=row["filename"],
        source_sha256=drawing.source_sha256,
        model_name=actual_model,
        validation=validation,
        step_sha256=step_sha_hex,
        html_sha256=html_sha_hex,
        job_sha256=job_sha_hex,
        usage=outcome["usage"],
        reading_spec=reading_spec,
        review_diff=review_diff,
        reviewer_model_name=reviewer_config.model_name if reviewer_config else None,
        user_notes=row["user_notes"],
        attachments=prepared_attachments,
        library_mode=library_mode,
        library_refs=library_refs,
        external_research=external_snapshot,
    )
    report_sha_hex = hashlib.sha256(report_bytes).hexdigest()

    geometry_manifest = {
        "schema": "dynamic-geometry-v1",
        "part_number": part_number,
        "title": title,
        "source_sha256": drawing.source_sha256,
        "job_sha256": job_sha_hex,
        "validation_sha256": validation_sha_hex,
        "step_sha256": step_sha_hex,
        "html_sha256": html_sha_hex,
    }
    geometry_bytes = encode_json(geometry_manifest)
    geometry_sha_hex = hashlib.sha256(geometry_bytes).hexdigest()

    html_check = {
        "passed": True,
        "dynamic": True,
        "geometry_sha256": geometry_sha_hex,
        "html_sha256": html_sha_hex,
        "offline_single_file": True,
    }
    step_check = {
        "passed": True,
        "dynamic": True,
        "geometry_sha256": geometry_sha_hex,
        "step_sha256": step_sha_hex,
        "report_sha256": report_sha_hex,
        "solids": validation.get("solids"),
        "checks": validation.get("checks"),
    }

    with engine.begin() as conn:
        if not live_stage(conn, stage):
            return False
        if outcome.get("zooms"):
            manifest["images"].update({k: put_bytes(conn, v).hex() for k, v in outcome["zooms"].items()})
        output_sha = put_bytes(conn, encode_json(manifest))
        job_sha = put_bytes(conn, job_bytes)
        validation_sha = put_bytes(conn, validation_bytes)
        geometry_sha = put_bytes(conn, geometry_bytes)
        html_sha = put_bytes(conn, html_bytes)
        step_sha = put_bytes(conn, step_bytes)
        report_sha = put_bytes(conn, report_bytes)

        version_code = f"DYN-{stage['task_id']}-R{stage['attempts']}"
        geom_rev = f"G{stage['attempts']}"

        conn.execute(text("""INSERT INTO m2_version
            (task_id,project_id,part_number,version,geometry_revision,basis_sha,checklist_sha,
             geometry_sha,snapshot_sha,html_sha,step_sha,report_sha,html_check,step_check,state,published_at)
            VALUES (:task,:project,:part,:ver,:rev,:basis,:checks,:geo,:snap,:html,:step,:report,
                    :html_check,:step_check,'published',UTC_TIMESTAMP(6))
            ON DUPLICATE KEY UPDATE
             part_number=VALUES(part_number),version=VALUES(version),geometry_revision=VALUES(geometry_revision),
             basis_sha=VALUES(basis_sha),checklist_sha=VALUES(checklist_sha),geometry_sha=VALUES(geometry_sha),
             snapshot_sha=VALUES(snapshot_sha),html_sha=VALUES(html_sha),step_sha=VALUES(step_sha),
             report_sha=VALUES(report_sha),html_check=VALUES(html_check),step_check=VALUES(step_check),
             state='published',published_at=UTC_TIMESTAMP(6)"""),
            {
                "task": stage["task_id"],
                "project": row["project_id"],
                "part": part_number,
                "ver": version_code,
                "rev": geom_rev,
                "basis": output_sha,
                "checks": validation_sha,
                "geo": geometry_sha,
                "snap": job_sha,
                "html": html_sha,
                "step": step_sha,
                "report": report_sha,
                "html_check": encode_json(html_check).decode("utf-8"),
                "step_check": encode_json(step_check).decode("utf-8"),
            })
        conn.execute(text("""UPDATE dynamic_run SET
            part_number=:part, title=:title, model_name=:model, job_code_sha=:job_sha,
            validation_sha=:val_sha, library_mode=:lmode, library_refs_json=:lrefs, bypass_library=0,
            refresh_external=0,
            steps_json=:steps, pending_question=NULL,
            usage_json=:usage, error_text=NULL
            WHERE task_id=:task"""),
            {
                "part": part_number,
                "title": title,
                "model": actual_model,
                "job_sha": job_sha,
                "val_sha": validation_sha,
                "lmode": library_mode,
                "lrefs": json.dumps(library_refs, ensure_ascii=False) if library_refs is not None else None,
                "steps": json.dumps(outcome["steps"], ensure_ascii=False),
                "usage": json.dumps(outcome["usage"], ensure_ascii=False),
                "task": stage["task_id"],
            })
        conn.execute(text("""UPDATE task_stage SET state='done', output_sha=:out,
            error_code=NULL, error_text=NULL, lease_until=NULL WHERE id=:id"""),
            {"out": output_sha, "id": stage["id"]})
        conn.execute(text("UPDATE product_task SET state='published' WHERE id=:id"),
                     {"id": stage["task_id"]})
        event(conn, stage, "published", {
            "part_number": part_number,
            "version": version_code,
            "step_sha256": step_sha_hex,
            "html_sha256": html_sha_hex,
            "report_sha256": report_sha_hex,
        })
    return True
