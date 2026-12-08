"""Collect conversion results for the accuracy test set, then score them (see eval/README.md).

python eval/run.py existing
python eval/run.py convert --profile <id> [--strict-cross-family]
"""
import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from eval.model_family import check_cross_family, detect_model_family  # noqa: E402

EVAL = ROOT / "eval"
DONE = ("published", "failed", "needs_confirmation")
HOLDOUT_DRAWING_SHAS = frozenset(
    {
        "a99425986b8e6e483afb18b3a63f5dde00d78f9d0912f651333732a101050173",
        "444ef188bccc08bba1ebc55306c6c277aa7f5e673c459f96a4f94ed46059cc32",
        "18d1fc59b0ec5ee8249bbbcafd61c425cc034ddd16edb7c8c55915465760f293",
        "4be8db2ac55e9aab912eebe4c6731c5f632f26d9b91846ed1ad1762bb75a8183",
        "cb668bcb1a3c11d887d794f848396e4efb615a21125c0f6d415cc92cee86ffcf",
    }
)


def login(base: str) -> httpx.Client:
    env = dict(
        line.split("=", 1)
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    client = httpx.Client(base_url=base, headers={"X-Requested-With": "drawing-web"}, timeout=120)
    client.post(
        "/api/login",
        json={"login": env["BOOTSTRAP_LOGIN"].strip(), "password": env["BOOTSTRAP_PASSWORD"].strip()},
    ).raise_for_status()
    return client


def resolve_global_profiles(client: httpx.Client) -> list[dict]:
    return client.get("/api/model-profiles").raise_for_status().json()


def format_enabled_profiles(profiles: list[dict]) -> str:
    lines = []
    for p in profiles:
        if not p.get("enabled"):
            continue
        fam = detect_model_family(p.get("model_name"), p.get("provider_type"))
        default_mark = " [默认]" if p.get("is_default") else ""
        lines.append(f"  - id={p['id']} | {p.get('name')} | model={p.get('model_name')} | family={fam}{default_mark}")
    return "\n".join(lines) or "  （无已启用的全局模型供应商）"


def pick_global_profile(
    profiles: list[dict],
    *,
    profile_id: int | None = None,
    profile_name: str | None = None,
) -> dict:
    enabled = [p for p in profiles if p.get("enabled")]
    if not enabled:
        raise ValueError("全局工作区尚未配置可用的模型供应商，请先在「模型供应商」中配置并启用")

    if profile_id is not None:
        matched = next((p for p in enabled if int(p["id"]) == int(profile_id)), None)
        if not matched:
            raise ValueError(
                f"不存在已启用的全局模型配置 profile_id={profile_id}。\n可用列表：\n{format_enabled_profiles(profiles)}"
            )
        return matched

    if profile_name is not None:
        target = profile_name.strip()
        exact = [p for p in enabled if str(p.get("name", "")).strip() == target]
        if not exact:
            exact = [p for p in enabled if str(p.get("name", "")).strip().lower() == target.lower()]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise ValueError(f"名称「{target}」匹配到多个供应商，请改用 --profile <id>。\n{format_enabled_profiles(profiles)}")
        raise ValueError(f"未找到名称为「{target}」的已启用供应商。\n可用列表：\n{format_enabled_profiles(profiles)}")

    defaults = [p for p in enabled if p.get("is_default")]
    return defaults[0] if defaults else enabled[0]


def find_reviewer_models(cases: list[dict]) -> list[tuple[str, str | None]]:
    pairs: set[tuple[str, str | None]] = set()
    for case in cases:
        pn_rev = case.get("part_number_review") or {}
        if pn_rev.get("model"):
            pairs.add((str(pn_rev["model"]), pn_rev.get("model_family")))
        for item in case.get("items") or []:
            rev = item.get("review") or {}
            if rev.get("model"):
                pairs.add((str(rev["model"]), rev.get("model_family")))
        verified_by = str(case.get("verified_by") or "")
        if not pairs and verified_by.startswith("ai-crosscheck:"):
            raw_model = verified_by.split(":", 1)[1].split("@", 1)[0].strip()
            if raw_model:
                pairs.add((raw_model, None))
    return sorted(pairs, key=lambda x: (x[0], x[1] or ""))


def validate_preflight_cross_family(profile_info: dict, cases: list[dict], *, strict: bool = False) -> bool:
    reviewers = find_reviewer_models(cases)
    if not reviewers:
        return True
    failures: list[str] = []
    for rev_model, rev_family in reviewers:
        ok, reason = check_cross_family(
            profile_info.get("model_name"),
            rev_model,
            modeling_provider=profile_info.get("provider_type"),
            reviewer_provider=rev_family,
        )
        if not ok:
            failures.append(reason)
    if failures:
        msg = "；".join(dict.fromkeys(failures))
        if strict:
            print(f"[不同源前置校验失败] 所选模型「{profile_info.get('name')} ({profile_info.get('model_name')})」：{msg}", flush=True)
            raise SystemExit(2)
        print(f"[警告] 不同源前置校验未通过：{msg}", flush=True)
        return False
    return True


def save(client: httpx.Client, task_id: int, folder: Path, *, provider_type: str | None = None) -> tuple[str, dict]:
    """Keep the task detail and, when published, the delivered STEP."""
    detail = client.get(f"/api/tasks/{task_id}/dynamic").raise_for_status().json()
    if provider_type and not detail.get("provider_type"):
        detail["provider_type"] = provider_type
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "detail.json").write_text(json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")
    step = ((detail.get("version") or {}).get("files") or {}).get("step")
    if detail["state"] == "published" and step:
        (folder / "model.step").write_bytes(
            client.get(f"/api/artifacts/{step['id']}/download").raise_for_status().content
        )
    return detail["state"], detail


def existing(client: httpx.Client, cases: list[dict], out: Path, profiles_by_id: dict[int, dict]) -> dict:
    latest: dict[str, int] = {}
    for batch in client.get("/api/batches", params={"include_eval": "false"}).raise_for_status().json():
        for file in client.get(f"/api/batches/{batch['id']}").raise_for_status().json()["files"]:
            if file["workflow"] == "dynamic" and file["state"] == "published":
                latest[file["sha256"]] = max(latest.get(file["sha256"], 0), file["task_id"])
    saved_details: list[dict] = []
    for case in cases:
        task_id = latest.get(case["drawing_sha256"])
        if task_id:
            state, detail = save(client, task_id, out / case["id"])
            ptype = (profiles_by_id.get(detail.get("profile_id") or -1) or {}).get("provider_type")
            if ptype and not detail.get("provider_type"):
                detail["provider_type"] = ptype
                (out / case["id"] / "detail.json").write_text(
                    json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8"
                )
            saved_details.append(detail)
            print(case["id"], state, flush=True)
        else:
            print(case["id"], "没有已发布的结果", flush=True)
    return {
        "total_input_tokens": sum((d.get("usage") or {}).get("input_tokens") or 0 for d in saved_details),
        "total_output_tokens": sum((d.get("usage") or {}).get("output_tokens") or 0 for d in saved_details),
    }


def convert(client: httpx.Client, cases: list[dict], args: argparse.Namespace, out: Path, profile_info: dict) -> dict:
    batch = client.post(
        "/api/batches",
        json={"request_key": f"eval-{out.name}", "is_eval": True},
    ).raise_for_status().json()["id"]
    pending: dict[str, int] = {}
    profile_id = int(profile_info["id"])
    reviewer_id = getattr(args, "reviewer_profile", None)
    for case in cases:
        drawing = next((EVAL / "drawings").glob(f"{case['drawing_sha256']}.*"))
        form = {
            "client_file_key": re.sub(r"[^A-Za-z0-9_-]", "-", case["id"])[:96],
            "workflow": "dynamic",
            "profile_id": str(profile_id),
        }
        if reviewer_id is not None:
            form["reviewer_profile_id"] = str(int(reviewer_id))
        else:
            form["disable_reviewer"] = "true"
        if case.get("hint"):
            form["user_hint"] = case["hint"]
        bypass_all = bool(getattr(args, "bypass_library", False))
        bypass_non_holdout = bool(getattr(args, "bypass_non_holdout_library", False))
        if bypass_all or (bypass_non_holdout and str(case.get("drawing_sha256") or "").lower() not in HOLDOUT_DRAWING_SHAS):
            form["bypass_library"] = "true"
        sent = client.post(
            f"/api/batches/{batch}/files",
            data=form,
            files={"file": (case["filename"], drawing.read_bytes())},
        ).raise_for_status().json()
        pending[case["id"]] = sent["task_id"]
        print("已上传", case["id"], "任务", sent["task_id"], flush=True)

    provider_type = profile_info.get("provider_type")
    saved_details: list[dict] = []
    deadline = time.monotonic() + args.timeout * 60
    while pending:
        for case_id, task_id in list(pending.items()):
            try:
                state = client.get(f"/api/tasks/{task_id}/dynamic").raise_for_status().json()["state"]
            except httpx.HTTPError as exc:
                print("轮询异常", case_id, exc, flush=True)
                continue
            if state in DONE or time.monotonic() > deadline:
                final_state, detail = save(client, task_id, out / case_id, provider_type=provider_type)
                saved_details.append(detail)
                print(case_id, final_state, flush=True)
                del pending[case_id]
        if pending:
            time.sleep(20)
    return {
        "total_input_tokens": sum((d.get("usage") or {}).get("input_tokens") or 0 for d in saved_details),
        "total_output_tokens": sum((d.get("usage") or {}).get("output_tokens") or 0 for d in saved_details),
    }


def library_export(client: httpx.Client, out: Path) -> int:
    """Export active non-holdout approved library entries into `eval/cases` JSON files."""
    resp = client.get("/api/library/export").raise_for_status().json()
    cases = resp.get("cases") if isinstance(resp, dict) else resp
    out.mkdir(parents=True, exist_ok=True)
    exported = 0
    for case in cases or []:
        if not isinstance(case, dict):
            continue
        sha_hex = str(case.get("drawing_sha256") or "").lower().strip()
        if not sha_hex or sha_hex in HOLDOUT_DRAWING_SHAS:
            continue
        cid = re.sub(r"[^A-Za-z0-9._-]+", "-", str(case.get("id") or sha_hex[:12])).strip("-") or sha_hex[:12]
        target = out / f"{cid}.json"
        target.write_text(json.dumps(case, ensure_ascii=False, indent=1), encoding="utf-8")
        exported += 1
    return exported


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="收集准确率测试集的转换结果并打分，或导出正式库回归集")
    parser.add_argument("mode", choices=("existing", "convert", "library-export"))
    parser.add_argument("--profile", type=int, help="convert 模式使用的全局模型配置 id（未传时默认使用全局默认配置）")
    parser.add_argument("--profile-name", help="按名称选择已启用的全局模型配置")
    parser.add_argument("--reviewer-profile", type=int, default=None, help="convert 模式使用的异家族评审模型配置 id（不传则禁用评审）")
    parser.add_argument("--timeout", type=int, default=240, help="convert 模式最长等待分钟数")
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--cad-python", default=r"D:\projects\3D\.venv-cad\Scripts\python.exe")
    parser.add_argument("--cases", "--cases-dir", dest="cases", type=Path, default=EVAL / "cases")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "eval" / "library-cases", help="library-export 导出目录")
    parser.add_argument("--include-drafts", action="store_true", help="未核对的草稿也计入指标")
    parser.add_argument("--strict-cross-family", action="store_true", help="检测同源或未知家族时报错退出（并在上传前阻断）")
    parser.add_argument("--bypass-library", action="store_true", help="上传评测任务时绕过正式库 L1/L2/L3")
    parser.add_argument("--bypass-non-holdout-library", action="store_true", help="仅对非保留集用例绕过正式库，保留集照常允许 L3 匹配")
    parser.add_argument("--compare", type=Path, help="上一次运行的 results.json")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.mode == "library-export":
        client = login(args.base)
        try:
            count = library_export(client, args.out)
        finally:
            client.close()
        print(f"已从正式库导出 {count} 条回归用例至 {args.out}", flush=True)
        return

    cases = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.cases.glob("*.json"))]
    out = ROOT / "output" / "eval" / f"{time.strftime('%Y%m%d-%H%M%S')}-{args.mode}"
    started_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    t0 = time.monotonic()

    client = login(args.base)
    try:
        profiles = resolve_global_profiles(client)
        profiles_by_id = {int(p["id"]): p for p in profiles}
        profile_info = None

        if args.mode == "convert":
            print("当前全局已启用模型供应商：\n" + format_enabled_profiles(profiles), flush=True)
            try:
                profile_info = pick_global_profile(
                    profiles,
                    profile_id=args.profile,
                    profile_name=args.profile_name,
                )
            except ValueError as err:
                client.close()
                parser.error(str(err))
            args.profile = int(profile_info["id"])
            print(
                f"已选用建模供应商：id={args.profile} {profile_info.get('name')} "
                f"({profile_info.get('model_name')}, family={detect_model_family(profile_info.get('model_name'), profile_info.get('provider_type'))})",
                flush=True,
            )
            reviewer_info = None
            if args.reviewer_profile is not None:
                reviewer_info = profiles_by_id.get(int(args.reviewer_profile))
                if not reviewer_info or not reviewer_info.get("enabled"):
                    client.close()
                    parser.error(f"评审供应商 id={args.reviewer_profile} 不存在或未启用")
                ok_cross, cross_msg = check_cross_family(
                    profile_info.get("model_name"),
                    reviewer_info.get("model_name"),
                    modeling_provider=profile_info.get("provider_type"),
                    reviewer_provider=reviewer_info.get("provider_type"),
                    modeling_base_url=profile_info.get("base_url"),
                    reviewer_base_url=reviewer_info.get("base_url"),
                )
                if not ok_cross:
                    if args.strict_cross_family:
                        client.close()
                        parser.error(f"建模与评审模型不同源校验失败：{cross_msg}")
                    print(f"[警告] {cross_msg}", flush=True)
                print(
                    f"已选用评审供应商：id={args.reviewer_profile} {reviewer_info.get('name')} "
                    f"({reviewer_info.get('model_name')}, family={detect_model_family(reviewer_info.get('model_name'), reviewer_info.get('provider_type'))})",
                    flush=True,
                )
            validate_preflight_cross_family(profile_info, cases, strict=args.strict_cross_family)

        out.mkdir(parents=True)
        if args.mode == "existing":
            stats = existing(client, cases, out, profiles_by_id)
        else:
            stats = convert(client, cases, args, out, profile_info)
    finally:
        client.close()

    wall_seconds = round(time.monotonic() - t0, 2)
    meta = {
        "mode": args.mode,
        "is_eval": args.mode == "convert",
        "profile_id": args.profile,
        "reviewer_profile_id": getattr(args, "reviewer_profile", None),
        "profile_name": (profile_info or {}).get("name"),
        "modeling_model": (profile_info or {}).get("model_name"),
        "provider_type": (profile_info or {}).get("provider_type"),
        "modeling_family": (
            detect_model_family(profile_info.get("model_name"), profile_info.get("provider_type"))
            if profile_info
            else None
        ),
        "started_at": started_at,
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "wall_seconds": wall_seconds,
        "cases": len(cases),
        **stats,
    }
    (out / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    extra = (
        ["--cases", str(args.cases)]
        + (["--include-drafts"] if args.include_drafts else [])
        + (["--strict-cross-family"] if args.strict_cross_family else [])
        + (["--compare", str(args.compare)] if args.compare else [])
    )
    subprocess.run([args.cad_python, str(EVAL / "score.py"), str(out), *extra], check=True)


if __name__ == "__main__":
    main()
