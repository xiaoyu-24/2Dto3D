"""Score delivered STEP files against cross-checked answer files in eval/cases (see eval/README.md).

Run with the CadQuery 2.8 environment:
    <cad python> eval/score.py <run dir> [--include-drafts] [--strict-cross-family] [--compare <old results.json>]
Each <run dir>/<case id>/ holds detail.json (the /api/tasks/{id}/dynamic response) and, when published, model.step.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import cadquery as cq

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from cad_runner.scripts.build_cad import _aabb_gap, bounds, placed_parts  # noqa: E402
from cad_runner.scripts.independent_verify import (  # noqa: E402
    VALID_AXES,
    VALID_FACES,
    VALID_HOLE_PITCH_MODES,
    VALID_HOLE_TO_FACE_SELECTS,
    VALID_SIGNED_AXES,
    _format_tol,
    measure_brep_gap,
    measure_face_offset,
    measure_hole_diameter,
    measure_hole_pitch,
    measure_hole_to_face,
    measure_solid_span,
)
from cad_runner.scripts.part_contract import is_valid_part_manifest  # noqa: E402
from eval.model_family import check_cross_family  # noqa: E402

SOURCES = {"drawing": "图纸标注", "omitted": "图纸未示", "drawing_error": "图纸有误"}
REQUIRED = {
    "extent": ("parts", "rank", "value", "tol"),
    "count": ("parts", "value"),
    "pitch": ("parts", "value", "tol"),
    "exists": ("parts",),
    "touch": ("parts", "to"),
    "face_offset": ("parts", "of_face", "to", "to_face", "value", "tol"),
    "gap": ("parts", "to", "value", "tol"),
    "hole_diameter": ("parts", "axis", "value", "tol"),
    "hole_pitch": ("parts", "axis", "mode", "value", "tol"),
    "hole_to_face": ("parts", "axis", "to", "to_face", "value", "tol"),
    "solid_span": ("parts", "direction", "value", "tol"),
    "manual": (),
}
RANKS = ("min", "mid", "max")
REVIEW_STATUSES = frozenset({"consistent", "disputed", "manual_skip"})
PN_REVIEW_STATUSES = frozenset({"consistent", "disputed"})
TOUCH_GAP_MM = 0.05


def problems(case):
    found = [f"缺少 {key}" for key in ("id", "drawing_sha256", "filename", "part_numbers", "items") if key not in case]
    pn_rev = case.get("part_number_review")
    if pn_rev is not None:
        if not isinstance(pn_rev, dict) or pn_rev.get("status") not in PN_REVIEW_STATUSES:
            found.append("part_number_review：格式或 status 无效")
    seen = set()
    for item in case.get("items", []):
        label = item.get("id", "?")
        if label in seen:
            found.append(f"{label}：id 重复")
        seen.add(label)
        if item.get("source") not in SOURCES:
            found.append(f"{label}：source 无效")
        if item.get("kind") not in REQUIRED:
            found.append(f"{label}：kind 无效")
            continue
        found += [f"{label}：缺少 {key}" for key in REQUIRED[item["kind"]] if key not in item]
        if item["kind"] == "extent" and item.get("rank") not in RANKS:
            found.append(f"{label}：rank 无效")
        if item["kind"] == "face_offset":
            f1 = str(item.get("of_face") or "").strip().lower()
            f2 = str(item.get("to_face") or "").strip().lower()
            if f1 not in VALID_FACES or f2 not in VALID_FACES or f1[1] != f2[1]:
                found.append(f"{label}：of_face/to_face 无效或不同轴")
        if item["kind"] in ("hole_diameter", "hole_pitch"):
            ax = str(item.get("axis") or "").strip().lower()
            if ax not in VALID_AXES:
                found.append(f"{label}：axis 无效")
        if item["kind"] == "hole_pitch":
            md = str(item.get("mode") or "").strip().lower()
            if md not in VALID_HOLE_PITCH_MODES:
                found.append(f"{label}：mode 无效")
        if item["kind"] == "hole_to_face":
            ax = str(item.get("axis") or "").strip().lower()
            tf = str(item.get("to_face") or "").strip().lower()
            sel = str(item.get("select") or "nearest").strip().lower()
            if ax not in VALID_SIGNED_AXES or tf not in VALID_FACES or ax[-1] == tf[1]:
                found.append(f"{label}：axis/to_face 无效或法向平行")
            if sel not in VALID_HOLE_TO_FACE_SELECTS:
                found.append(f"{label}：select 无效")
        if item["kind"] == "solid_span":
            dr = str(item.get("direction") or "").strip().lower()
            if dr not in VALID_SIGNED_AXES:
                found.append(f"{label}：direction 无效")
        for pid_field in ("part_ids", "to_part_ids"):
            pid_val = item.get(pid_field)
            if pid_val is not None:
                if not isinstance(pid_val, list) or not pid_val or not all(isinstance(p, str) and p.strip() for p in pid_val):
                    found.append(f"{label}：{pid_field} 无效")
        rev = item.get("review")
        if rev is not None:
            if not isinstance(rev, dict) or rev.get("status") not in REVIEW_STATUSES:
                found.append(f"{label}：review.status 无效")
            elif item["kind"] != "manual" and rev.get("status") == "manual_skip":
                found.append(f"{label}：非 manual 项不能使用 manual_skip")
    return found


def load_parts(step, labels):
    """Read a delivered STEP the way build_cad.py reads it back: {part name: (shape, display label)}."""
    try:
        parts = placed_parts(cq.Assembly.load(str(step)))
    except ValueError as exc:
        if len(labels) != 1 or "does not contain an assembly" not in str(exc).lower():
            raise
        parts = {next(iter(labels)): (cq.importers.importStep(str(step)).val(), None)}
    return {name: (shape, str(labels.get(name, name))) for name, (shape, _) in parts.items()}


def _norm_token(text: str) -> str:
    return str(text).lower().replace("_", "").replace("-", "").replace(" ", "")


ROLE_FALLBACK_PART_IDS = frozenset({"metal_shell"})


def matching_with_mode(
    parts,
    keywords,
    part_ids=None,
    *,
    strict_part_ids: bool = False,
    part_manifest: dict | None = None,
):
    """Return ``(matched_part_names, match_mode)`` where match_mode is part_id/keyword_fallback/wildcard."""
    keys = [str(key).lower() for key in (keywords or [])]
    if "*" in keys and not part_ids:
        return list(parts.keys()), "wildcard"

    if part_ids:
        wanted = set(part_ids)
        hits = [name for name in parts if name in wanted]
        if hits:
            return hits, "part_id"
        if strict_part_ids:
            return [], "part_id"

    if strict_part_ids and part_ids:
        return [], "part_id"

    norm_keys = [_norm_token(k) for k in keys if _norm_token(k)]
    hits = [
        name
        for name, (_, label) in parts.items()
        if any(
            key in f"{name} {label}".lower() or (nk and nk in _norm_token(f"{name} {label}"))
            for key, nk in zip(keys, norm_keys, strict=False)
        )
    ]
    if not hits and not strict_part_ids and part_ids and isinstance(part_manifest, dict):
        wanted_roles = set(part_ids) & ROLE_FALLBACK_PART_IDS
        if wanted_roles:
            hits = [
                name
                for name in parts
                if isinstance(part_manifest.get(name), dict)
                and str(part_manifest[name].get("role") or "").strip() in wanted_roles
            ]
    return hits, "keyword_fallback"


def matching(parts, keywords, part_ids=None):
    hits, _ = matching_with_mode(parts, keywords, part_ids=part_ids, strict_part_ids=False)
    return hits


def solids(parts, names):
    return [solid for name in names for solid in parts[name][0].Solids()]


def check(item, parts, *, strict_part_ids: bool = False, part_manifest: dict | None = None):
    """Return (status, measured, note, match_mode); status is pass, fail or unmatched."""
    names, match_mode = matching_with_mode(
        parts,
        item.get("parts", []),
        part_ids=item.get("part_ids"),
        strict_part_ids=strict_part_ids,
        part_manifest=part_manifest,
    )
    kind = item["kind"]
    if not names:
        miss_msg = (
            f"缺少标准部件 ID：{item['part_ids']}"
            if (strict_part_ids and item.get("part_ids"))
            else "没有零件命中 parts 关键词"
        )
        return ("fail" if kind == "exists" else "unmatched"), None, miss_msg, match_mode
    if kind == "exists":
        return "pass", len(names), "", match_mode
    if kind == "count":
        measured = len(solids(parts, names))
        return ("pass" if measured == item["value"] else "fail"), measured, "", match_mode
    if kind == "touch":
        to_raw, to_mode = matching_with_mode(
            parts,
            item.get("to", []),
            part_ids=item.get("to_part_ids"),
            strict_part_ids=strict_part_ids,
        )
        to_names = [n for n in to_raw if n not in names]
        if match_mode == "part_id" and to_mode == "part_id":
            comb_mode = "part_id"
        elif "keyword_fallback" in (match_mode, to_mode):
            comb_mode = "keyword_fallback"
        else:
            comb_mode = match_mode
        targets = [(solid, bounds(solid)) for solid in solids(parts, to_names)]
        if not targets:
            to_miss = (
                f"缺少目标标准部件 ID：{item['to_part_ids']}"
                if (strict_part_ids and item.get("to_part_ids"))
                else "没有零件命中 to 关键词"
            )
            return "fail", None, to_miss, comb_mode
        loose = [
            name
            for name in names
            if not any(
                _aabb_gap(bounds(solid), box) <= 1.0 and solid.distance(target) <= TOUCH_GAP_MM
                for solid in parts[name][0].Solids()
                for target, box in targets
            )
        ]
        return ("fail" if loose else "pass"), len(names) - len(loose), "未接触：" + "、".join(loose) if loose else "", comb_mode
    if kind in ("face_offset", "gap"):
        to_raw, to_mode = matching_with_mode(
            parts,
            item.get("to", []),
            part_ids=item.get("to_part_ids"),
            strict_part_ids=strict_part_ids,
        )
        if match_mode == "part_id" and to_mode == "part_id":
            comb_mode = "part_id"
        elif "keyword_fallback" in (match_mode, to_mode):
            comb_mode = "keyword_fallback"
        else:
            comb_mode = match_mode
        if not to_raw:
            to_miss = (
                f"缺少目标标准部件 ID：{item['to_part_ids']}"
                if (strict_part_ids and item.get("to_part_ids"))
                else "没有零件命中 to 关键词"
            )
            return "unmatched", None, to_miss, comb_mode
        of_shapes = [parts[n][0] for n in names]
        to_shapes = [parts[n][0] for n in to_raw]
        if kind == "face_offset":
            measured, detail = measure_face_offset(
                of_shapes, str(item.get("of_face") or ""), to_shapes, str(item.get("to_face") or "")
            )
        else:
            measured, detail = measure_brep_gap(of_shapes, to_shapes)
        if measured is None:
            return "fail", None, detail, comb_mode
        tol = _format_tol(item.get("tol"))
        exp_f = float(item["value"])
        ok = (exp_f + tol[0] - 1e-6) <= measured <= (exp_f + tol[1] + 1e-6)
        return ("pass" if ok else "fail"), measured, ("" if ok else detail), comb_mode
    if kind == "hole_diameter":
        of_shapes = [parts[n][0] for n in names]
        tol = _format_tol(item.get("tol"))
        st, measured, detail = measure_hole_diameter(
            of_shapes,
            str(item.get("axis") or ""),
            float(item["value"]),
            tol,
            count=int(item["count"]) if item.get("count") is not None else None,
        )
        return ("pass" if st == "verified_pass" else "fail"), measured, ("" if st == "verified_pass" else detail), match_mode
    if kind == "hole_pitch":
        of_shapes = [parts[n][0] for n in names]
        tol = _format_tol(item.get("tol"))
        st, measured, detail = measure_hole_pitch(
            of_shapes,
            str(item.get("axis") or ""),
            str(item.get("mode") or ""),
            float(item["value"]),
            tol,
            direction=str(item["direction"]) if item.get("direction") else None,
            count=int(item["count"]) if item.get("count") is not None else None,
        )
        return ("pass" if st == "verified_pass" else "fail"), measured, ("" if st == "verified_pass" else detail), match_mode
    if kind == "hole_to_face":
        to_raw, to_mode = matching_with_mode(
            parts,
            item.get("to", []),
            part_ids=item.get("to_part_ids"),
            strict_part_ids=strict_part_ids,
        )
        if match_mode == "part_id" and to_mode == "part_id":
            comb_mode = "part_id"
        elif "keyword_fallback" in (match_mode, to_mode):
            comb_mode = "keyword_fallback"
        else:
            comb_mode = match_mode
        if not to_raw:
            to_miss = (
                f"缺少目标标准部件 ID：{item['to_part_ids']}"
                if (strict_part_ids and item.get("to_part_ids"))
                else "没有零件命中 to 关键词"
            )
            return "unmatched", None, to_miss, comb_mode
        of_shapes = [parts[n][0] for n in names]
        to_shapes = [parts[n][0] for n in to_raw]
        tol = _format_tol(item.get("tol"))
        st, measured, detail = measure_hole_to_face(
            of_shapes,
            str(item.get("axis") or ""),
            to_shapes,
            str(item.get("to_face") or ""),
            float(item["value"]),
            tol,
            select=str(item.get("select") or "nearest"),
            count=int(item["count"]) if item.get("count") is not None else None,
        )
        if st == "unmatched":
            return "unmatched", measured, detail, comb_mode
        return ("pass" if st == "verified_pass" else "fail"), measured, ("" if st == "verified_pass" else detail), comb_mode
    if kind == "solid_span":
        of_shapes = [parts[n][0] for n in names]
        tol = _format_tol(item.get("tol"))
        st, measured, detail = measure_solid_span(
            of_shapes,
            str(item.get("direction") or ""),
            float(item["value"]),
            tol,
            count=int(item["count"]) if item.get("count") is not None else None,
        )
        return ("pass" if st == "verified_pass" else "fail"), measured, ("" if st == "verified_pass" else detail), match_mode
    if kind == "extent":
        box = cq.Compound.makeCompound([parts[name][0] for name in names]).BoundingBox()
        measured = sorted((box.xlen, box.ylen, box.zlen))[RANKS.index(item["rank"])]
    else:
        centers = [solid.Center() for solid in solids(parts, names)]
        if len(centers) < 2:
            return "fail", None, "只有 1 个实体，无法测间距", match_mode
        measured = min((a - b).Length for i, a in enumerate(centers) for b in centers[i + 1 :])
    measured = round(measured, 3)
    return ("pass" if abs(measured - item["value"]) <= item["tol"] else "fail"), measured, "", match_mode


def normalize(part_number):
    return "".join(str(part_number or "").split()).upper()


def score_case(case, folder, *, include_drafts=False, strict_part_ids: bool = False):
    """Score one case; disputed items are excluded from pass/fail denominators."""
    pn_review = case.get("part_number_review") or {}
    result = dict(
        case=case["id"],
        verified=bool(case.get("verified_by")),
        verified_by=case.get("verified_by"),
        part_number_review=pn_review or None,
        state="not_run",
        has_part_manifest=False,
        part_manifest_valid=False,
        items=[],
    )
    detail = {}
    if (folder / "detail.json").exists():
        detail = json.loads((folder / "detail.json").read_text(encoding="utf-8"))
        steps, usage = detail.get("steps") or [], detail.get("usage") or {}
        result.update(
            task_id=detail.get("task_id"),
            state=detail.get("state"),
            model=detail.get("model_name"),
            provider_type=detail.get("provider_type"),
            part_number=detail.get("part_number"),
            part_number_ok=normalize(detail.get("part_number")) in {normalize(p) for p in case["part_numbers"]},
            input_tokens=usage.get("input_tokens") or 0,
            output_tokens=usage.get("output_tokens") or 0,
            seconds=round((steps[-1].get("elapsed_ms") or 0) / 1000) if steps else 0,
            cad_failures=sum(step.get("kind") == "cad_failed" for step in steps),
        )
    parts, missing = None, f"任务状态 {result['state']}，没有可打分的模型"
    if result["state"] == "published" and (folder / "model.step").exists():
        try:
            parts = load_parts(folder / "model.step", (detail.get("validation") or {}).get("part_labels") or {})
        except Exception as exc:  # an unreadable STEP is reported on its items instead of stopping the run
            missing = f"STEP 读取失败：{exc}"

    pm = (detail.get("validation") or {}).get("part_manifest")
    if isinstance(pm, dict) and pm:
        actual_solids = (
            {pname: len(shape.Solids()) for pname, (shape, _) in parts.items()}
            if parts is not None
            else None
        )
        result["has_part_manifest"] = True
        result["part_manifest_valid"] = is_valid_part_manifest(pm, actual_part_solids=actual_solids)

    case_verified = bool(case.get("verified_by"))
    for item in case["items"]:
        rev = item.get("review") or {}
        rev_status = rev.get("status")
        match_mode = None
        if item["kind"] == "manual":
            status, measured, note = "manual", None, ""
        elif rev_status == "disputed":
            status, measured, note = "disputed", None, rev.get("note") or "双读不一致（存疑）"
        elif not include_drafts and not (rev_status == "consistent" or (not rev and case_verified)):
            status, measured, note = "disputed", None, "尚未完成交叉核对"
        elif result["state"] == "not_run":
            status, measured, note = "skipped", None, ""
        elif parts is None:
            status, measured, note = "no_model", None, missing
        else:
            status, measured, note, match_mode = check(
                item,
                parts,
                strict_part_ids=strict_part_ids,
                part_manifest=pm if isinstance(pm, dict) else None,
            )
        result["items"].append(
            dict(
                id=item["id"],
                desc=item.get("desc", ""),
                kind=item["kind"],
                source=item["source"],
                status=status,
                match_mode=match_mode,
                expected=item.get("value"),
                tol=item.get("tol"),
                measured=measured,
                note=note,
                review_status=rev_status,
                review_model=rev.get("model"),
                review_family=rev.get("model_family"),
                review_read_value=rev.get("read_value"),
                review_evidence_page=rev.get("evidence_page"),
                review_evidence_bbox=rev.get("evidence_bbox"),
                review_note=rev.get("note", ""),
            )
        )
    return result


def tally(items, source):
    scored = [item for item in items if item["source"] == source and item["status"] in ("pass", "fail", "no_model")]
    return [sum(item["status"] == "pass" for item in scored), len(scored)]


def summarize(results, *, strict_part_ids: bool = False):
    ran = [r for r in results if r["state"] != "not_run"]
    items = [item for r in results for item in r["items"]]

    pn_disputed = sum(
        1 for r in ran if (r.get("part_number_review") or {}).get("status") == "disputed"
    )
    pn_consistent_ran = [r for r in ran if (r.get("part_number_review") or {}).get("status") != "disputed"]
    pn_ok = sum(r["part_number_ok"] for r in pn_consistent_ran)

    disputed_cnt = sum(item["status"] == "disputed" for item in items)
    consistent_cnt = sum(
        1 for item in items if item["kind"] != "manual" and item["status"] != "disputed"
    )
    scored_cnt = sum(item["status"] in ("pass", "fail", "no_model") for item in items)
    total_items = len(items)

    part_manifest_present = sum(1 for r in ran if r.get("has_part_manifest"))
    part_manifest_valid = sum(1 for r in ran if r.get("part_manifest_valid"))
    part_id_hits = sum(
        1
        for item in items
        if item.get("match_mode") == "part_id"
        and item["status"] in ("pass", "fail")
        and item.get("measured") is not None
    )
    keyword_fallback_hits = sum(
        1
        for item in items
        if item.get("match_mode") == "keyword_fallback"
        and item["status"] in ("pass", "fail")
        and item.get("measured") is not None
    )

    modeling_counter = Counter(r.get("model") or "未知" for r in ran)
    reviewer_counter = Counter()
    cross_family_warnings: list[str] = []

    for r in results:
        rev_pairs: set[tuple[str, str | None]] = set()
        pn_rev = r.get("part_number_review") or {}
        if pn_rev.get("model"):
            rev_pairs.add((pn_rev["model"], pn_rev.get("model_family")))
            reviewer_counter[pn_rev["model"]] += 1
        case_rev_models = {
            (it["review_model"], it.get("review_family"))
            for it in r["items"]
            if it.get("review_model")
        }
        for rm, rf in case_rev_models:
            rev_pairs.add((rm, rf))
            if rm not in ({pn_rev.get("model")} if pn_rev.get("model") else set()):
                reviewer_counter[rm] += 1

        if r["state"] != "not_run" and rev_pairs and r.get("model"):
            for rm, rf in sorted(rev_pairs):
                ok, reason = check_cross_family(
                    r.get("model"),
                    rm,
                    modeling_provider=r.get("provider_type"),
                    reviewer_provider=rf,
                )
                if not ok:
                    cross_family_warnings.append(f"{r['case']}: {reason}")

    summary = dict(
        cases=len(results),
        verified=sum(r["verified"] for r in results),
        ran=len(ran),
        published=sum(r["state"] == "published" for r in ran),
        part_number_ok=pn_ok,
        part_number_scored=len(pn_consistent_ran),
        part_number_disputed=pn_disputed,
        waiting=sum(r["state"] == "needs_confirmation" for r in ran),
        unmatched=sum(item["status"] == "unmatched" for item in items),
        manual=sum(item["status"] == "manual" for item in items),
        disputed=disputed_cnt,
        consistent=consistent_cnt,
        scored=scored_cnt,
        total_items=total_items,
        effective_review_ratio=(
            round(consistent_cnt / (consistent_cnt + disputed_cnt), 4)
            if (consistent_cnt + disputed_cnt) > 0
            else None
        ),
        auto_measurable_ratio=round(scored_cnt / total_items, 4) if total_items > 0 else None,
        part_manifest_present=part_manifest_present,
        part_manifest_valid=part_manifest_valid,
        part_id_hits=part_id_hits,
        keyword_fallback_hits=keyword_fallback_hits,
        strict_part_ids=strict_part_ids,
        modeling_models=dict(modeling_counter),
        reviewer_models=dict(reviewer_counter),
        cross_family_ok=len(cross_family_warnings) == 0,
        cross_family_warnings=cross_family_warnings,
    )
    for key in ("input_tokens", "output_tokens", "seconds", "cad_failures"):
        summary[key] = round(sum(r[key] for r in ran) / len(ran), 1) if ran else 0
    for source in SOURCES:
        summary[source] = tally(items, source)
    return summary


STATUS = {
    "pass": "通过",
    "fail": "未通过",
    "unmatched": "未匹配",
    "manual": "人工核对",
    "disputed": "存疑",
    "no_model": "无模型",
    "skipped": "未运行",
}


def ratio(pair):
    passed, total = pair
    return f"{passed}/{total}（{passed / total:.0%}）" if total else "–"


def pct(num, den):
    return f"{num}/{den}（{num / den:.1%}）" if den else "–"


def render(run_dir, results, summary, drafts, previous):
    s = summary
    modeling_str = "，".join(f"{model} ×{count}" for model, count in s["modeling_models"].items()) or "无"
    reviewer_str = "，".join(f"{model} ×{count}" for model, count in s["reviewer_models"].items()) or "无"
    pn_line = f"{s['part_number_ok']}/{s['part_number_scored']}"
    if s["part_number_disputed"]:
        pn_line += f"（存疑 {s['part_number_disputed']}）"

    lines = ["# 准确率测试报告", ""]
    if not s["cross_family_ok"]:
        lines += [
            "> **⚠️ 警告（同源或未知模型家族风险）**：检测到部分用例的建模模型与答案评审模型同源或无法确认家族，评测结果可能存在系统性偏差：",
            *[f"> - {w}" for w in s["cross_family_warnings"]],
            "",
        ]

    lines += [
        f"- 运行目录：`{run_dir}`",
        f"- 用例：{s['cases']} 个，已核对 {s['verified']} 个" + ("；含未核对草稿，指标仅供参考" if drafts else ""),
        f"- 建模模型：{modeling_str}",
        f"- 答案评审模型：{reviewer_str}",
        f"- 不同源校验：{'通过' if s['cross_family_ok'] else '告警（存在同源或未知家族）'}",
        f"- 零件 ID 匹配模式：{'严格 ID 模式（禁用关键词回退）' if s.get('strict_part_ids') else '标准模式（ID 优先 + 兼容关键词回退）'}",
        "",
        "## 指标",
        "",
        "| 指标 | 结果 |",
        "|---|---|",
        f"| 转换成功 | {s['published']}/{s['ran']} |",
        f"| 停在待人工确认 | {s['waiting']} |",
        f"| 料号正确 | {pn_line} |",
        f"| part_manifest 合规 | {pct(s.get('part_manifest_valid', 0), s['published'])} |",
        f"| 零件 ID 精确命中 / 关键词回退 | {s.get('part_id_hits', 0)} / {s.get('keyword_fallback_hits', 0)} |",
        *(f"| {label}项通过 | {ratio(s[key])} |" for key, label in SOURCES.items()),
        f"| 存疑项（不计入通过率） | {s['disputed']} |",
        f"| 未匹配项（不计入通过率） | {s['unmatched']} |",
        f"| 人工核对项 | {s['manual']} |",
        f"| 有效核对占比 | {pct(s['consistent'], s['consistent'] + s['disputed'])} |",
        f"| 自动可测占比 | {pct(s['scored'], s['total_items'])} |",
        f"| 平均输入 / 输出 token | {s['input_tokens']:,.0f} / {s['output_tokens']:,.0f} |",
        f"| 平均耗时 | {s['seconds']:.0f} 秒 |",
        f"| 平均建模失败次数 | {s['cad_failures']} |",
        "",
        "## 逐张结果",
        "",
        "| 用例 | 任务 | 状态 | 料号 | " + " | ".join(SOURCES.values()) + " | 存疑 | 未匹配 |",
        "|---|---|---|---|" + "---|" * len(SOURCES) + "---|---|",
    ]
    for r in results:
        if r["state"] == "not_run":
            part = "–"
        elif (r.get("part_number_review") or {}).get("status") == "disputed":
            part = f"? {r['part_number']}（存疑）"
        else:
            part = f"{'✓' if r['part_number_ok'] else '✗'} {r['part_number']}"
        cells = " | ".join("{}/{}".format(*tally(r["items"], key)) for key in SOURCES)
        disputed = sum(item["status"] == "disputed" for item in r["items"])
        unmatched = sum(item["status"] == "unmatched" for item in r["items"])
        lines.append(
            f"| {r['case']}{'' if r['verified'] else '（草稿）'} | {r.get('task_id') or '–'} | {r['state']} "
            f"| {part} | {cells} | {disputed} | {unmatched} |"
        )

    disputed_items = [(r["case"], item) for r in results for item in r["items"] if item["status"] == "disputed"]
    disputed_pns = [r for r in results if (r.get("part_number_review") or {}).get("status") == "disputed"]
    if disputed_items or disputed_pns:
        lines += [
            "",
            "## 存疑项明细（不计入通过率，待人工确认或复核）",
            "",
            "| 用例 | 检查项 | 说明 | 出处 | 草稿值 | 评审读数 | 评审模型 | 依据区域 | 备注 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for r in disputed_pns:
            pn_rev = r["part_number_review"]
            lines.append(
                f"| {r['case']} | part_numbers | 成品料号核对 | 图纸标注 | – "
                f"| {pn_rev.get('read_value')} | {pn_rev.get('model') or '–'} | – | {pn_rev.get('note', '')} |"
            )
        for case_id, item in disputed_items:
            expected = (
                ""
                if item["expected"] is None
                else f"{item['expected']}" + (f" ±{item['tol']}" if item["tol"] is not None else "")
            )
            ev = (
                f"p{item['review_evidence_page']} {item['review_evidence_bbox']}"
                if item.get("review_evidence_page") or item.get("review_evidence_bbox")
                else "–"
            )
            lines.append(
                f"| {case_id} | {item['id']} | {item['desc']} | {SOURCES[item['source']]} "
                f"| {expected} | {item.get('review_read_value')} | {item.get('review_model') or '–'} "
                f"| {ev} | {item.get('review_note') or item['note']} |"
            )

    failed = [
        (r["case"], item)
        for r in results
        for item in r["items"]
        if item["status"] in ("fail", "unmatched", "no_model")
    ]
    if failed:
        lines += [
            "",
            "## 未通过和未匹配的检查项",
            "",
            "| 用例 | 检查项 | 说明 | 出处 | 结果 | 期望 | 实测 | 备注 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for case_id, item in failed:
            expected = (
                ""
                if item["expected"] is None
                else f"{item['expected']}" + (f" ±{item['tol']}" if item["tol"] is not None else "")
            )
            measured = "" if item["measured"] is None else item["measured"]
            lines.append(
                f"| {case_id} | {item['id']} | {item['desc']} | {SOURCES[item['source']]} | {STATUS[item['status']]} "
                f"| {expected} | {measured} | {item['note']} |"
            )
    if previous:
        p = previous["summary"]
        old = {(r["case"], item["id"]): item["status"] for r in previous["cases"] for item in r["items"]}
        changed = [
            (r["case"], item["id"], old[(r["case"], item["id"])], item["status"])
            for r in results
            for item in r["items"]
            if old.get((r["case"], item["id"]), item["status"]) != item["status"]
        ]
        lines += [
            "",
            "## 与上次对比",
            "",
            f"- 上次：转换成功 {p['published']}/{p['ran']}，料号正确 {p['part_number_ok']}/{p.get('part_number_scored', p['ran'])}，"
            + "，".join(f"{label}项 {ratio(p[key])}" for key, label in SOURCES.items()),
            f"- 状态有变化的检查项：{len(changed)} 项",
        ]
        if changed:
            lines += [
                "",
                "| 用例 | 检查项 | 上次 | 本次 |",
                "|---|---|---|---|",
                *(
                    f"| {case_id} | {item_id} | {STATUS.get(a, a)} | {STATUS.get(b, b)} |"
                    for case_id, item_id, a, b in changed
                ),
            ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="按标准答案给转换结果打分")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--cases", type=Path, default=Path(__file__).resolve().parent / "cases")
    parser.add_argument("--include-drafts", action="store_true", help="未核对的草稿也计入指标")
    parser.add_argument("--strict-cross-family", action="store_true", help="检测到建模与评审模型同源或未知家族时返回非零退出码")
    parser.add_argument("--strict-part-ids", action="store_true", help="严格零件 ID 模式（有 part_ids/to_part_ids 时禁用关键词回退）")
    parser.add_argument("--compare", type=Path, help="上一次运行的 results.json")
    args = parser.parse_args()
    cases = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.cases.glob("*.json"))]
    invalid = {case.get("id", "?"): found for case in cases if (found := problems(case))}
    if invalid:
        sys.exit("标准答案格式有误：\n" + "\n".join(f"{case}: {'；'.join(found)}" for case, found in invalid.items()))

    def has_verified_items(case):
        if case.get("verified_by"):
            return True
        return any((it.get("review") or {}).get("status") == "consistent" for it in case.get("items", []))

    selected = [case for case in cases if args.include_drafts or has_verified_items(case)]
    if not selected:
        sys.exit("没有已核对的标准答案；要给草稿打分请加 --include-drafts")
    results = [
        score_case(
            case,
            args.run_dir / case["id"],
            include_drafts=args.include_drafts,
            strict_part_ids=args.strict_part_ids,
        )
        for case in selected
    ]
    summary = summarize(results, strict_part_ids=args.strict_part_ids)
    previous = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
    (args.run_dir / "results.json").write_text(
        json.dumps(dict(summary=summary, cases=results), ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    drafts = summary["verified"] < summary["cases"]
    (args.run_dir / "report.md").write_text(render(args.run_dir, results, summary, drafts, previous), encoding="utf-8")
    print(args.run_dir / "report.md")
    if args.strict_cross_family and not summary["cross_family_ok"]:
        sys.exit("严格不同源检查失败：\n" + "\n".join(summary["cross_family_warnings"]))


if __name__ == "__main__":
    main()
