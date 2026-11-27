import hashlib
import json
import os
from typing import Any

import httpx
from sqlalchemy import text

from app.agent_runner import render_acceptance_report, run_drawing_agent
from app.db import engine, one
from app.deepseek_client import DeepSeekClient
from app.drawing_input import prepare_drawing
from app.ingest import put_bytes
from app.m1_sample import checked_blob, encode_json
from app.model_config import resolve_runtime_config
from app.queue import event, live_stage


def _cad_runner_build(code: str, *, timeout_seconds: int = 90) -> dict[str, Any]:
    url = os.environ.get("CAD_RUNNER_URL", "http://cad-runner:8020").rstrip("/") + "/build"
    try:
        with httpx.Client(timeout=httpx.Timeout(float(timeout_seconds + 20), connect=10.0)) as client:
            response = client.post(url, json={"code": code, "timeout_seconds": timeout_seconds})
    except httpx.TimeoutException:
        return {"ok": False, "error": f"CAD 执行器通信超时（>{timeout_seconds}s）", "stderr": ""}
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


def run_dynamic_stage(stage: dict[str, Any], *, client_factory=None, cad_executor=None) -> bool:
    with engine.connect() as conn:
        row = one(conn, """SELECT t.id AS task_id, s.filename, s.sha, b.project_id,
            r.profile_id, r.source_kind, r.user_hint, r.answer_text, f.body
            FROM product_task t
            JOIN source_file s ON s.id=t.source_id
            JOIN upload_batch b ON b.id=s.batch_id
            JOIN dynamic_run r ON r.task_id=t.id
            JOIN file_bytes f ON f.sha=s.sha
            WHERE t.id=:task""", task=stage["task_id"])
        if not row:
            return fail_dynamic_stage(stage, "找不到动态转化任务记录")
        config = resolve_runtime_config(conn, row["project_id"], profile_id=row["profile_id"])
        source_bytes = checked_blob(row["body"], row["sha"])

    if not config:
        return fail_dynamic_stage(
            stage,
            "当前项目尚未配置可用的模型供应商（或所选供应商已停用/删除）。请项目管理员在「模型供应商」中配置并启用后重试。",
        )

    try:
        drawing = prepare_drawing(source_bytes, filename=row["filename"], source_kind=row["source_kind"])
    except Exception as error:
        return fail_dynamic_stage(stage, f"图纸预处理失败：{error}")

    manifest: dict[str, Any] = {
        "schema": "dynamic-drawing-v1",
        "filename": drawing.filename,
        "source_kind": drawing.source_kind,
        "source_sha256": drawing.source_sha256,
        "pages": [{k: v for k, v in page.items() if k != "text"} for page in drawing.pages],
        "images": {},
    }
    if not _persist_progress(stage, steps=[], usage={"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
                             manifest=manifest, images=drawing.page_images):
        return False

    with engine.begin() as conn:
        if not live_stage(conn, stage):
            return False
        conn.execute(text("""UPDATE dynamic_run SET
            profile_id=:pid, provider_name=:pname, model_protocol=:proto, model_name=:model, error_text=NULL
            WHERE task_id=:task"""),
            {"pid": config.profile_id, "pname": config.provider_name or config.model_name,
             "proto": config.protocol, "model": config.model_name, "task": stage["task_id"]})
        conn.execute(text("UPDATE product_task SET state='modeling' WHERE id=:id"), {"id": stage["task_id"]})

    client = client_factory(config) if client_factory else DeepSeekClient(config)
    executor = cad_executor or _cad_runner_build

    def on_step(steps, usage):
        _persist_progress(stage, steps=steps, usage=usage)

    outcome = run_drawing_agent(
        drawing=drawing,
        client=client,
        cad_executor=executor,
        user_hint=row["user_hint"],
        confirmation_answer=row["answer_text"],
        max_steps=config.max_steps,
        on_step=on_step,
    )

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
            validation_sha=:val_sha, steps_json=:steps, pending_question=NULL,
            usage_json=:usage, error_text=NULL
            WHERE task_id=:task"""),
            {
                "part": part_number,
                "title": title,
                "model": actual_model,
                "job_sha": job_sha,
                "val_sha": validation_sha,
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
