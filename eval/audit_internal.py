"""Batch read-only geometric internal self-audit over an evaluation run directory."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cad_runner.scripts.internal_audit import (  # noqa: E402
    DEFAULT_MAX_INTERSECT_PAIRS,
    DEFAULT_TIME_BUDGET_SECONDS,
    _load_metadata,
    audit_step,
)


def run_batch_audit(
    run_dir: Path,
    *,
    max_intersect_pairs: int = DEFAULT_MAX_INTERSECT_PAIRS,
    time_budget: float = DEFAULT_TIME_BUDGET_SECONDS,
) -> dict:
    case_dirs = sorted([p for p in run_dir.iterdir() if p.is_dir() and (p / "model.step").is_file()])
    entries: list[dict] = []

    for cdir in case_dirs:
        step_path = cdir / "model.step"
        detail_path = cdir / "detail.json"
        meta = _load_metadata(detail_path) if detail_path.is_file() else {}
        audit = audit_step(
            step_path,
            part_labels=meta.get("part_labels"),
            expected_solids=meta.get("expected_solids"),
            part_manifest=meta.get("part_manifest"),
            materials=meta.get("materials"),
            harness=meta.get("harness"),
            verify_labels=bool(meta.get("verify_labels", False)),
            max_intersect_pairs=max_intersect_pairs,
            time_budget_seconds=time_budget,
        )
        detail_obj = json.loads(detail_path.read_text(encoding="utf-8")) if detail_path.is_file() else {}
        entries.append(
            {
                "case": cdir.name,
                "task_id": detail_obj.get("task_id"),
                "part_number": detail_obj.get("part_number"),
                "audit": audit,
            }
        )

    passed = sum(1 for e in entries if e["audit"]["status"] == "pass")
    failed = len(entries) - passed
    elapsed_vals = [e["audit"]["elapsed_ms"] for e in entries]
    skipped_total = sum(e["audit"]["skipped_pairs"] for e in entries)
    floating_cases = [e["case"] for e in entries if e["audit"]["floating_solids"]]
    strip_cases = [e["case"] for e in entries if e["audit"]["disconnected_pin_parts"]]
    interference_cases = [e["case"] for e in entries if e["audit"]["severe_interference"]]
    warning_cases = [e["case"] for e in entries if e["audit"].get("interference_warnings")]
    budget_cases = [e["case"] for e in entries if e["audit"].get("contact_budget_exceeded")]
    manifest_cases = [e["case"] for e in entries if e["audit"]["manifest_issues"]]

    payload = {
        "schema": "internal-audit-batch-v1",
        "run_dir": str(run_dir.resolve()),
        "summary": {
            "total_cases": len(entries),
            "passed": passed,
            "failed": failed,
            "floating_cases": floating_cases,
            "disconnected_pin_cases": strip_cases,
            "severe_interference_cases": interference_cases,
            "interference_warning_cases": warning_cases,
            "contact_budget_exceeded_cases": budget_cases,
            "manifest_mismatch_cases": manifest_cases,
            "total_skipped_pairs": skipped_total,
            "avg_elapsed_ms": round(sum(elapsed_vals) / len(elapsed_vals), 1) if elapsed_vals else 0.0,
            "max_elapsed_ms": max(elapsed_vals) if elapsed_vals else 0,
        },
        "cases": entries,
    }
    (run_dir / "internal_audit.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    s = payload["summary"]
    lines = [
        "# 几何内部自查报告（`internal-audit-v1`）",
        "",
        f"- 运行目录：`{payload['run_dir']}`",
        f"- 样本总数：{s['total_cases']}（通过 {s['passed']}，检出异常 {s['failed']}）",
        f"- 孤立悬空实体（`floating_solids`）：{len(floating_cases)} 份" + (f"（`{'`, `'.join(floating_cases)}`）" if floating_cases else ""),
        f"- 虚拟剥离后插脚 0 接触导体（`disconnected_pin_parts`）：{len(strip_cases)} 份" + (f"（`{'`, `'.join(strip_cases)}`）" if strip_cases else ""),
        f"- 严重穿插（`severe_interference`）：{len(interference_cases)} 份" + (f"（`{'`, `'.join(interference_cases)}`）" if interference_cases else ""),
        f"- 中度重叠预警（`interference_warnings`，未阻断）：{len(warning_cases)} 份" + (f"（`{'`, `'.join(warning_cases)}`）" if warning_cases else ""),
        f"- 接触图预算超时（`contact_budget_exceeded`）：{len(budget_cases)} 份" + (f"（`{'`, `'.join(budget_cases)}`）" if budget_cases else ""),
        f"- 零件/实体清单不符（`manifest_issues`）：{len(manifest_cases)} 份" + (f"（`{'`, `'.join(manifest_cases)}`）" if manifest_cases else ""),
        f"- 跳过穿插检测实体对合计（`skipped_pairs`）：{s['total_skipped_pairs']}",
        f"- 单模型耗时：平均 {s['avg_elapsed_ms']} ms，最大 {s['max_elapsed_ms']} ms",
        "",
        "## 逐张结果",
        "",
        "| 用例 | 任务 | 状态 | 部件/实体 | 悬空 | 虚拟剥离（已接/总插脚） | 严重穿插 | 重叠预警 | 微小重叠 | 跳过对 | 耗时 (ms) |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for e in entries:
        a = e["audit"]
        pcs = a["pin_conductor_summary"]
        pin_str = f"{pcs['connected_pins']}/{pcs['total_pins']}" if pcs["total_pins"] else "–"
        if a["disconnected_pin_parts"]:
            pin_str += f"（0接触: {','.join(a['disconnected_pin_parts'])}）"
        lines.append(
            f"| {e['case']} | {e.get('task_id') or '–'} | **{a['status']}** | {a['part_count']}/{a['solid_count']} "
            f"| {len(a['floating_solids'])} | {pin_str} | {len(a['severe_interference'])} "
            f"| {len(a.get('interference_warnings') or [])} | {len(a['minor_overlaps'])} | {a['skipped_pairs']} | {a['elapsed_ms']} |"
        )

    abnormal = [
        e
        for e in entries
        if e["audit"]["status"] == "fail"
        or e["audit"].get("interference_warnings")
        or e["audit"]["minor_overlaps"]
        or e["audit"]["skipped_pairs"]
        or e["audit"].get("contact_budget_exceeded")
    ]
    if abnormal:
        lines += ["", "## 异常、预警、微小重叠与跳过对明细", ""]
        for e in abnormal:
            a = e["audit"]
            lines.append(f"### {e['case']}（任务 {e.get('task_id') or '–'} · {a['status']}）")
            if a["floating_solids"]:
                lines.append(f"- 悬空实体：`{json.dumps(a['floating_solids'], ensure_ascii=False)}`")
            if a["disconnected_pin_parts"] or a["virtual_strip_isolated"]:
                lines.append(
                    f"- 虚拟剥离（0接触部件={a['disconnected_pin_parts']}，孤立插脚={len(a['virtual_strip_isolated'])}）："
                    f"`{json.dumps(a['virtual_strip_isolated'][:10], ensure_ascii=False)}`"
                )
            if a["severe_interference"]:
                lines.append(f"- 严重穿插：`{json.dumps(a['severe_interference'], ensure_ascii=False)}`")
            if a.get("interference_warnings"):
                lines.append(f"- 中度重叠预警（未阻断）：`{json.dumps(a['interference_warnings'], ensure_ascii=False)}`")
            if a["minor_overlaps"]:
                lines.append(f"- 微小重叠提示：`{json.dumps(a['minor_overlaps'], ensure_ascii=False)}`")
            if a["manifest_issues"]:
                lines.append(f"- 清单不符：`{json.dumps(a['manifest_issues'], ensure_ascii=False)}`")
            if a.get("contact_budget_exceeded"):
                lines.append("- 接触图预算状态：触发 `contact_budget_exceeded=true`")
            if a["skipped_pairs"]:
                lines.append(f"- 跳过对（{a['skipped_pairs']}）：`{json.dumps(a['skipped_pair_details'][:10], ensure_ascii=False)}`")
            lines.append("")

    report_path = run_dir / "internal_audit_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="评测运行目录（含各 <case>/model.step 与 detail.json）")
    parser.add_argument("--max-intersect-pairs", type=int, default=DEFAULT_MAX_INTERSECT_PAIRS)
    parser.add_argument("--time-budget", type=float, default=DEFAULT_TIME_BUDGET_SECONDS)
    args = parser.parse_args()
    payload = run_batch_audit(args.run_dir, max_intersect_pairs=args.max_intersect_pairs, time_budget=args.time_budget)
    s = payload["summary"]
    print(
        f"{args.run_dir / 'internal_audit_report.md'} "
        f"(total={s['total_cases']}, pass={s['passed']}, fail={s['failed']}, "
        f"avg={s['avg_elapsed_ms']}ms, skipped={s['total_skipped_pairs']})"
    )


if __name__ == "__main__":
    main()
