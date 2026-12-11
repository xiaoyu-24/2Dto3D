import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CAD_PYTHON = Path(r"D:\projects\3D\.venv-cad\Scripts\python.exe")
SCORE = ROOT / "eval" / "score.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BUILD_STEP = """
import sys
import cadquery as cq

pin = lambda x: cq.Solid.makeBox(1, 1, 8, cq.Vector(x - 0.5, -0.5, 3))
assembly = cq.Assembly(name="Demo")
assembly.add(cq.Workplane("XY").box(20, 10, 6), name="Housing", color=cq.Color(0.1, 0.1, 0.1))
assembly.add(cq.Compound.makeCompound([pin(-2.5), pin(0)]), name="Pins", color=cq.Color(0.8, 0.7, 0.3))
assembly.add(pin(2.5), name="GroundPin", color=cq.Color(0.8, 0.7, 0.3))
wires = [cq.Solid.makeCylinder(0.4, 10, cq.Vector(x, 0, 11), cq.Vector(0, 0, 1)) for x in (-2.5, 0)]
assembly.add(cq.Compound.makeCompound(wires), name="Conductors", color=cq.Color(0.8, 0.4, 0.2))
assembly.export(sys.argv[1])
"""


def item(item_id, kind, source="drawing", **fields):
    return {"id": item_id, "desc": item_id, "kind": kind, "source": source, "where": "测试", **fields}


def case(case_id, items, **extra):
    base = {
        "id": case_id,
        "drawing_sha256": "0" * 64,
        "filename": f"{case_id}.pdf",
        "hint": None,
        "part_numbers": ["DEMO-01"],
        "verified_by": None,
        "notes": [],
        "items": items,
    }
    base.update(extra)
    return base


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def score(run, cases, *extra):
    return subprocess.run(
        [str(CAD_PYTHON), str(SCORE), str(run), "--cases", str(cases), *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def demo_step_file(tmp_path_factory):
    if not CAD_PYTHON.is_file():
        pytest.skip("Local CadQuery venv not present")
    step_dir = tmp_path_factory.mktemp("demo-step")
    builder = step_dir / "build_step.py"
    step_path = step_dir / "model.step"
    builder.write_text(BUILD_STEP, encoding="utf-8")
    subprocess.run([str(CAD_PYTHON), str(builder), str(step_path)], check=True)
    return step_path


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_judges_each_check_kind_from_the_delivered_step(tmp_path, demo_step_file):
    run, cases = tmp_path / "run", tmp_path / "cases"
    (run / "demo").mkdir(parents=True)
    (run / "demo" / "model.step").write_bytes(demo_step_file.read_bytes())
    labels = {"Housing": "塑胶本体", "Pins": "信号针", "GroundPin": "接地针", "Conductors": "铜导体"}
    write_json(run / "demo" / "detail.json", {
        "task_id": 7, "state": "published", "part_number": "demo-01", "model_name": "test-model",
        "usage": {"input_tokens": 1000, "output_tokens": 100}, "validation": {"part_labels": labels},
        "steps": [{"kind": "cad_failed", "elapsed_ms": 1000}, {"kind": "cad_succeeded", "elapsed_ms": 5000}],
    })
    write_json(cases / "demo.json", case("demo", [
        item("body_length", "extent", rank="max", parts=["本体"], value=20, tol=0.2),
        item("body_height", "extent", rank="min", parts=["housing"], value=5, tol=0.1),
        item("pin_count", "count", parts=["pin"], value=3),
        item("pin_pitch", "pitch", parts=["pin"], value=2.5, tol=0.05),
        item("overall_length", "extent", rank="max", parts=["*"], value=24, tol=0.1),
        item("shield", "exists", parts=["shield", "屏蔽"]),
        item("latch_count", "count", parts=["latch"], value=1),
        item("chamfer", "manual"),
        item("signal_wired", "touch", "omitted", parts=["pins"], to=["导体"]),
        item("all_wired", "touch", "omitted", parts=["pin"], to=["导体"]),
        item("shield_bonded", "touch", "omitted", parts=["housing"], to=["shield"]),
    ]))
    write_json(run / "failed" / "detail.json", {"task_id": 8, "state": "failed", "part_number": None, "steps": []})
    write_json(cases / "failed.json", case("failed", [item("length", "extent", rank="max", parts=["*"], value=1, tol=1)]))
    write_json(cases / "never.json", case("never", [item("length", "extent", rank="max", parts=["*"], value=1, tol=1)]))

    refused = score(run, cases)
    assert refused.returncode != 0 and "--include-drafts" in refused.stderr

    done = score(run, cases, "--include-drafts")
    assert done.returncode == 0, done.stderr
    report = json.loads((run / "results.json").read_text(encoding="utf-8"))
    statuses = {r["case"]: {i["id"]: i["status"] for i in r["items"]} for r in report["cases"]}
    assert statuses["demo"] == {
        "body_length": "pass", "body_height": "fail", "pin_count": "pass", "pin_pitch": "pass",
        "overall_length": "pass", "shield": "fail", "latch_count": "unmatched", "chamfer": "manual",
        "signal_wired": "pass", "all_wired": "fail", "shield_bonded": "fail",
    }
    assert statuses["failed"] == {"length": "no_model"} and statuses["never"] == {"length": "skipped"}
    demo = next(r for r in report["cases"] if r["case"] == "demo")
    assert demo["part_number_ok"] and demo["cad_failures"] == 1 and demo["seconds"] == 5
    notes = {i["id"]: i["note"] for i in demo["items"]}
    assert notes["all_wired"] == "未接触：GroundPin" and notes["shield_bonded"] == "没有零件命中 to 关键词"
    summary = report["summary"]
    assert (summary["ran"], summary["published"], summary["part_number_ok"]) == (2, 1, 1)
    assert summary["drawing"] == [4, 7] and summary["omitted"] == [1, 3] and summary["drawing_error"] == [0, 0]
    assert (summary["unmatched"], summary["manual"]) == (1, 1)
    assert "未接触：GroundPin" in (run / "report.md").read_text(encoding="utf-8")


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_rejects_malformed_answer_files(tmp_path):
    cases = tmp_path / "cases"
    write_json(cases / "bad.json", case("bad", [item("a", "extent", parts=["*"], value=1, tol=1),
                                                item("a", "volume", source="guess")]))
    refused = score(tmp_path, cases, "--include-drafts")
    assert refused.returncode != 0
    for problem in ("a：缺少 rank", "a：id 重复", "a：source 无效", "a：kind 无效"):
        assert problem in refused.stderr


def test_model_family_detection_and_cross_family_policy():
    from eval.model_family import check_cross_family, detect_model_family, is_cross_family
    from backend.app.model_family import (
        assert_cross_family as app_assert_cross_family,
        check_cross_family as app_check_cross_family,
        detect_model_family as app_detect_model_family,
    )

    assert detect_model_family is app_detect_model_family
    assert check_cross_family is app_check_cross_family
    assert app_assert_cross_family("gpt-6.2-astra", "deepseek-flash") == ("openai", "deepseek")

    # OpenRouter / custom gateway model names resolve by model_name first
    assert detect_model_family("anthropic/claude-sonnet-4", "openrouter") == "anthropic"
    assert detect_model_family("deepseek/deepseek-chat", "openrouter") == "deepseek"
    assert detect_model_family("openai/gpt-4o", "openrouter") == "openai"
    assert detect_model_family("openai/o3-mini", "custom") == "openai"
    assert detect_model_family("google/gemini-2.5-pro", "openrouter") == "google"
    assert detect_model_family("qwen/qwen2.5-vl-72b", "openrouter") == "qwen"
    assert detect_model_family("z-ai/glm-4.5v", "custom") == "zhipu"
    assert detect_model_family("moonshotai/kimi-k2", "custom") == "moonshot"
    assert detect_model_family("gpt-6.2-astra", "openai") == "openai"
    assert detect_model_family("deepseek-flash", "deepseek") == "deepseek"

    # Fallback to single-vendor provider_type only when not openrouter/custom
    assert detect_model_family("internal-endpoint-v1", "deepseek") == "deepseek"
    assert detect_model_family("internal-endpoint-v1", "anthropic") == "anthropic"
    assert detect_model_family("internal-endpoint-v1", "openrouter") == "unknown"
    assert detect_model_family("my-custom-vision", "custom") == "unknown"
    assert detect_model_family("foo1-bar", "custom") == "unknown"

    # Same family different tiers MUST be rejected as NOT cross-family
    assert is_cross_family("deepseek-flash", "deepseek-reasoner") is False
    assert is_cross_family("anthropic/claude-3-5-haiku", "claude-opus-4", modeling_provider="openrouter", reviewer_provider="anthropic") is False
    assert is_cross_family("gpt-4o-mini", "gpt-6.2-astra") is False

    # Unknown family MUST be rejected
    assert is_cross_family("my-custom-model", "deepseek-flash", modeling_provider="custom", reviewer_provider="deepseek") is False
    assert is_cross_family("gpt-6.2-astra", "unknown-reviewer", modeling_provider="openai", reviewer_provider="custom") is False

    # Distinct known families MUST pass
    assert is_cross_family("gpt-6.2-astra", "deepseek-flash", modeling_provider="openai", reviewer_provider="deepseek") is True
    ok, reason = check_cross_family("deepseek-flash", "deepseek-reasoner")
    assert ok is False and "同源" in reason


def test_blind_prompt_sanitizer_blocks_answer_leaks():
    from eval.crosscheck import build_item_blind_prompt, build_part_number_blind_prompt, parse_where_regions

    tricky_case = case(
        "wl-b21-672",
        [
            {
                "id": "overall_length",
                "desc": "整体总长（插芯前端面到线尾端面，48 + 800）",
                "kind": "extent",
                "parts": ["*"],
                "rank": "max",
                "value": 848,
                "tol": 20,
                "source": "drawing",
                "where": "第1页 上方串联尺寸 48 [0.318,0.143,0.334,0.166] 和 1# 800±20 [0.624,0.143,0.693,0.166]",
            },
            {
                "id": "cable_od",
                "desc": "线缆外径 OD 4.5（未注公差按一位小数 ±0.35）",
                "kind": "extent",
                "parts": ["Cable", "外被"],
                "rank": "min",
                "value": 4.5,
                "tol": 0.35,
                "source": "drawing",
                "where": "第1页 BOM ① OD:4.5 PVC护套 [0.631,0.774,0.707,0.790]",
            },
            {
                "id": "pin_pitch",
                "desc": "针距 2.00（两排对齐，排距也是 2.00）。标题栏写 2.54MM，与图中针距矛盾，按 2.00 取值",
                "kind": "pitch",
                "parts": ["pin"],
                "value": 2.0,
                "tol": 0.1,
                "source": "drawing_error",
                "where": "第2页 主视图 [0.20,0.30,0.40,0.45]",
            },
        ],
        part_numbers=["WL-B21-672", "SECRET-PN-88"],
        hint="WL-B21-672",
    )

    for it in tricky_case["items"]:
        regions = parse_where_regions(it["where"])
        assert regions, f"expected regions for {it['id']}"
        prompt = build_item_blind_prompt(tricky_case, it, regions)
        val_str = str(it["value"])
        if len(val_str) >= 2 or "." in val_str:
            assert val_str not in prompt, f"leaked value {val_str} in prompt: {prompt}"
        for forbidden in ("WL-B21-672", "SECRET-PN-88", "drawing_error", "图纸有误", "800±20", "±0.35", "2.54"):
            assert forbidden not in prompt, f"leaked {forbidden} in prompt: {prompt}"

    pn_prompt = build_part_number_blind_prompt(tricky_case, pages=[1])
    assert "SECRET-PN-88" not in pn_prompt
    # Even when hint equals a single product part number, part_numbers list itself must never be passed blindly
    case_no_hint = dict(tricky_case, hint=None, part_numbers=["WL-B21-672", "SECRET-PN-88"])
    pn_prompt_no_hint = build_part_number_blind_prompt(case_no_hint, pages=[1])
    assert "WL-B21-672" not in pn_prompt_no_hint
    assert "SECRET-PN-88" not in pn_prompt_no_hint


def test_crosscheck_adjudication_no_voting():
    from eval.crosscheck import adjudicate_item, adjudicate_part_number

    extent_item = item("overall_length", "extent", rank="max", parts=["*"], value=100.0, tol=0.5)
    res_ok = adjudicate_item(
        extent_item,
        {"status": "ok", "value": 100.3, "unit": "mm", "evidence_page": 1, "evidence_bbox": [0.1, 0.2, 0.3, 0.4], "note": ""},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        reviewed_at="2026-12-02",
    )
    assert res_ok["status"] == "consistent" and res_ok["read_value"] == 100.3

    res_bad = adjudicate_item(
        extent_item,
        {"status": "ok", "value": 102.0, "unit": "mm", "evidence_page": 1, "evidence_bbox": [0.1, 0.2, 0.3, 0.4], "note": ""},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        reviewed_at="2026-12-02",
    )
    assert res_bad["status"] == "disputed"

    res_uncertain = adjudicate_item(
        extent_item,
        {"status": "uncertain", "value": None, "note": "blurred"},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        reviewed_at="2026-12-02",
    )
    assert res_uncertain["status"] == "disputed"

    count_item = item("pin_count", "count", parts=["pin"], value=4)
    assert adjudicate_item(count_item, {"status": "ok", "value": 4}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")["status"] == "consistent"
    assert adjudicate_item(count_item, {"status": "ok", "value": 5}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")["status"] == "disputed"

    exists_item = item("nut_exists", "exists", parts=["nut"])
    assert adjudicate_item(exists_item, {"status": "ok", "present": True}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")["status"] == "consistent"
    assert adjudicate_item(exists_item, {"status": "ok", "present": False}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")["status"] == "disputed"

    manual_item = item("chamfer", "manual")
    assert adjudicate_item(manual_item, {}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")["status"] == "manual_skip"

    c = case("demo", [], part_numbers=["WL-B21-672"])
    pn_ok = adjudicate_part_number(c, {"status": "ok", "part_number": " wl-b21-672 "}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")
    assert pn_ok["status"] == "consistent"
    pn_bad = adjudicate_part_number(c, {"status": "ok", "part_number": "WRONG-01"}, reviewer_model="deepseek-flash", reviewer_family="deepseek", reviewed_at="2026-12-02")
    assert pn_bad["status"] == "disputed"


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_per_item_consistent_and_disputed_and_denominator_metrics(tmp_path, demo_step_file):
    run, cases = tmp_path / "run", tmp_path / "cases"
    (run / "demo").mkdir(parents=True)
    (run / "demo" / "model.step").write_bytes(demo_step_file.read_bytes())
    labels = {"Housing": "塑胶本体", "Pins": "信号针", "GroundPin": "接地针", "Conductors": "铜导体"}
    write_json(run / "demo" / "detail.json", {
        "task_id": 7, "state": "published", "part_number": "demo-01", "model_name": "gpt-6.2-astra",
        "provider_type": "openai", "usage": {"input_tokens": 1000, "output_tokens": 100},
        "validation": {"part_labels": labels},
        "steps": [{"kind": "cad_succeeded", "elapsed_ms": 3000}],
    })
    rev_ok = {"status": "consistent", "model": "deepseek-flash", "model_family": "deepseek", "reviewed_at": "2026-12-02", "read_value": 20.0}
    rev_bad = {"status": "disputed", "model": "deepseek-flash", "model_family": "deepseek", "reviewed_at": "2026-12-02", "read_value": 18.0, "note": "读数不一致"}
    write_json(cases / "demo.json", case(
        "demo",
        [
            item("body_length", "extent", rank="max", parts=["本体"], part_ids=["Housing"], value=20, tol=0.2, review=rev_ok),
            item("disputed_height", "extent", rank="min", parts=["housing"], value=5, tol=0.1, review=rev_bad),
            item("pin_count", "count", parts=["pin"], part_ids=["Pins", "GroundPin"], value=3, review=rev_ok),
            item("latch_count", "count", parts=["latch"], value=1, review=rev_ok),
            item("chamfer", "manual", review={"status": "manual_skip", "model": "deepseek-flash", "model_family": "deepseek", "reviewed_at": "2026-12-02"}),
        ],
        verified_by="ai-crosscheck:deepseek-flash@2026-12-02",
        part_number_review={"status": "consistent", "model": "deepseek-flash", "model_family": "deepseek", "reviewed_at": "2026-12-02", "read_value": "DEMO-01"},
    ))

    done = score(run, cases, "--strict-cross-family")
    assert done.returncode == 0, done.stderr
    report = json.loads((run / "results.json").read_text(encoding="utf-8"))
    statuses = {i["id"]: i["status"] for i in report["cases"][0]["items"]}
    assert statuses == {
        "body_length": "pass",
        "disputed_height": "disputed",
        "pin_count": "pass",
        "latch_count": "unmatched",
        "chamfer": "manual",
    }
    summary = report["summary"]
    assert summary["drawing"] == [2, 2]
    assert summary["disputed"] == 1
    assert summary["consistent"] == 3
    assert summary["scored"] == 2
    assert summary["total_items"] == 5
    assert summary["effective_review_ratio"] == pytest.approx(3 / 4, abs=1e-4)
    assert summary["auto_measurable_ratio"] == pytest.approx(2 / 5, abs=1e-4)
    assert summary["cross_family_ok"] is True
    md = (run / "report.md").read_text(encoding="utf-8")
    assert "存疑项明细" in md and "disputed_height" in md
    assert "有效核对占比" in md and "自动可测占比" in md


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_warns_and_fails_strict_on_same_family_models(tmp_path, demo_step_file):
    run, cases = tmp_path / "run", tmp_path / "cases"
    (run / "demo").mkdir(parents=True)
    (run / "demo" / "model.step").write_bytes(demo_step_file.read_bytes())
    write_json(run / "demo" / "detail.json", {
        "task_id": 9, "state": "published", "part_number": "DEMO-01", "model_name": "deepseek-flash",
        "provider_type": "deepseek", "usage": {"input_tokens": 100, "output_tokens": 50},
        "validation": {"part_labels": {"Housing": "本体"}},
        "steps": [{"kind": "cad_succeeded", "elapsed_ms": 1000}],
    })
    write_json(cases / "demo.json", case(
        "demo",
        [item("body_length", "extent", rank="max", parts=["本体"], value=20, tol=0.2,
              review={"status": "consistent", "model": "deepseek-reasoner", "model_family": "deepseek", "reviewed_at": "2026-12-02"})],
        verified_by="ai-crosscheck:deepseek-reasoner@2026-12-02",
    ))
    warn_res = score(run, cases)
    assert warn_res.returncode == 0, warn_res.stderr
    report = json.loads((run / "results.json").read_text(encoding="utf-8"))
    assert report["summary"]["cross_family_ok"] is False
    assert "同源" in (run / "report.md").read_text(encoding="utf-8")

    strict_res = score(run, cases, "--strict-cross-family")
    assert strict_res.returncode != 0


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_make_negatives_all_five_faults_fail_score(tmp_path):
    neg_dir = tmp_path / "negatives"
    maker = ROOT / "eval" / "make_negatives.py"
    gen = subprocess.run(
        [str(CAD_PYTHON), str(maker), "--out", str(neg_dir), "--synthetic-only"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert gen.returncode == 0, gen.stderr

    scored = score(neg_dir, neg_dir / "cases")
    assert scored.returncode == 0, scored.stderr
    report = json.loads((neg_dir / "results.json").read_text(encoding="utf-8"))
    assert report["summary"]["cases"] >= 5
    assert report["summary"]["ran"] >= 5
    assert report["summary"]["unmatched"] == 0
    for c in report["cases"]:
        assert c["state"] == "published"
        assert c["items"], f"empty items in {c['case']}"
        for it in c["items"]:
            assert it["status"] == "fail", f"negative {c['case']}.{it['id']} got {it['status']} ({it['note']})"


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_rejects_invalid_review_and_part_ids_fields(tmp_path):
    cases = tmp_path / "cases"
    bad_case = case(
        "bad_rev",
        [
            item("x", "extent", parts=["*"], value=1, tol=1, part_ids=[], review={"status": "manual_skip"}),
            item("y", "count", parts=["p"], value=1, review={"status": "voted"}),
        ],
        part_number_review={"status": "unknown"},
    )
    write_json(cases / "bad_rev.json", bad_case)
    refused = score(tmp_path, cases, "--include-drafts")
    assert refused.returncode != 0
    for msg in ("part_number_review：格式或 status 无效", "x：part_ids 无效", "x：非 manual 项不能使用 manual_skip", "y：review.status 无效"):
        assert msg in refused.stderr


def test_crosscheck_case_end_to_end_single_pass_and_verified_by(tmp_path):
    from PIL import Image
    from app.deepseek_client import ModelTurn
    from eval.crosscheck import crosscheck_case

    png = tmp_path / "sample.png"
    Image.new("RGB", (400, 300), color=(250, 250, 250)).save(png)

    c = case(
        "demo",
        [
            item("overall_length", "extent", rank="max", parts=["*"], value=100, tol=1, where="第1页 [0.10,0.10,0.50,0.20]"),
            item("chamfer", "manual", where="第1页 [0.20,0.20,0.30,0.30]"),
        ],
        part_numbers=["DEMO-01"],
    )

    seen_prompts = []

    class FakeClient:
        class config:
            model_name = "claude-sonnet-4"

        def create_turn(self, *, system, messages, tools=None, max_tokens=1024):
            texts = [part["text"] for part in messages[0]["content"] if part.get("type") == "text"]
            seen_prompts.append("\n".join(texts))
            if len(seen_prompts) == 1:
                payload = '{"status":"ok","part_number":"DEMO-01","evidence_page":1,"note":"title"}'
            else:
                payload = '{"status":"ok","value":100.5,"unit":"mm","evidence_page":1,"evidence_bbox":[0.1,0.1,0.5,0.2],"note":""}'
            return ModelTurn(
                text=payload, thinking="", tool_calls=[], stop_reason="end_turn",
                actual_model="claude-sonnet-4", request_id="r1", response_id="id1",
                usage={"input_tokens": 200, "output_tokens": 30, "cache_read_input_tokens": 0}, elapsed_ms=120,
            )

    updated, stats = crosscheck_case(c, FakeClient(), png, reviewer_family="anthropic", reviewed_at="2026-12-02")
    assert len(seen_prompts) == 2  # 1 for part_numbers + 1 for overall_length (manual skipped, no voting)
    assert "DEMO-01" not in seen_prompts[0]
    assert "100" not in seen_prompts[1]
    assert updated["verified_by"] == "ai-crosscheck:claude-sonnet-4@2026-12-02"
    assert updated["part_number_review"]["status"] == "consistent"
    assert updated["items"][0]["review"]["status"] == "consistent"
    assert updated["items"][1]["review"]["status"] == "manual_skip"
    assert stats["calls"] == 2 and stats["usage"]["input_tokens"] == 400


def test_run_global_workspace_eval_batch_and_strict_cross_family(tmp_path):
    import httpx
    from eval.run import find_reviewer_models, pick_global_profile, resolve_global_profiles

    seen_batches = []
    profiles = [
        {"id": 3, "name": "DeepSeek OpenAI", "provider_type": "deepseek", "model_name": "deepseek-flash", "is_default": False, "enabled": True},
        {"id": 5, "name": "公司的GPT", "provider_type": "openai", "model_name": "gpt-6.2-astra", "is_default": True, "enabled": True},
        {"id": 7, "name": "已停用模型", "provider_type": "anthropic", "model_name": "claude-sonnet-4", "is_default": False, "enabled": False},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/model-profiles":
            return httpx.Response(200, json=profiles)
        if request.method == "POST" and request.url.path == "/api/batches":
            seen_batches.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"id": 99, "is_eval": True})
        if request.method == "GET" and request.url.path == "/api/batches":
            assert request.url.params.get("include_eval") == "false"
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    with httpx.Client(base_url="http://testserver", transport=httpx.MockTransport(handler)) as client:
        loaded = resolve_global_profiles(client)
        assert [p["id"] for p in loaded] == [3, 5, 7]
        picked_default = pick_global_profile(loaded)
        assert picked_default["id"] == 5
        picked_by_name = pick_global_profile(loaded, profile_name="公司的GPT")
        assert picked_by_name["id"] == 5
        with pytest.raises(ValueError):
            pick_global_profile(loaded, profile_id=7)  # disabled

        # Verify cases reviewer detection & cross-family preflight
        case_same = {
            "id": "c1",
            "verified_by": "ai-crosscheck:deepseek-flash@2026-12-02",
            "part_number_review": {"status": "consistent", "model": "deepseek-flash", "model_family": "deepseek"},
            "items": [],
        }
        reviewers = find_reviewer_models([case_same])
        assert ("deepseek-flash", "deepseek") in reviewers

        # Same-family should be blocked before uploading
        from eval.run import existing, validate_preflight_cross_family

        assert validate_preflight_cross_family(picked_by_name, [case_same], strict=True) is True
        assert validate_preflight_cross_family(profiles[0], [case_same], strict=False) is False
        with pytest.raises(SystemExit):
            validate_preflight_cross_family(profiles[0], [case_same], strict=True)

        # Verify global batch endpoint called with is_eval=True and existing queries include_eval=false
        resp = client.post("/api/batches", json={"request_key": "eval-test", "is_eval": True})
        assert resp.status_code == 200
        assert seen_batches == [{"request_key": "eval-test", "is_eval": True}]
        existing(client, [], tmp_path, {5: picked_by_name})


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_part_id_exact_match_fallback_and_strict_mode(tmp_path):
    run_dir, cases_dir = tmp_path / "run", tmp_path / "cases"
    build_script = tmp_path / "build_cases.py"
    build_script.write_text(
        r"""
import sys
from pathlib import Path
import cadquery as cq

out = Path(sys.argv[1])
# 1. Canonical snake_case assembly (housing, coupling_nut, pins, conductors)
a1 = cq.Assembly(name="new_case")
a1.add(cq.Workplane("XY").box(20, 10, 6), name="housing")
a1.add(cq.Workplane("XY", origin=(12, 0, 0)).cylinder(4, 6), name="coupling_nut")
pin = lambda x: cq.Solid.makeBox(1, 1, 8, cq.Vector(x - 0.5, -0.5, 3))
a1.add(cq.Compound.makeCompound([pin(-2.5), pin(2.5)]), name="pins")
wires = [cq.Solid.makeCylinder(0.4, 8, cq.Vector(x, 0, 11), cq.Vector(0, 0, 1)) for x in (-2.5, 2.5)]
a1.add(cq.Compound.makeCompound(wires), name="conductors")
a1.export(str(out / "new_case" / "model.step"))

# 2. Legacy PascalCase assembly (Housing, FrontNut, Pins, Copper)
a2 = cq.Assembly(name="old_case")
a2.add(cq.Workplane("XY").box(20, 10, 6), name="Housing")
a2.add(cq.Workplane("XY", origin=(12, 0, 0)).cylinder(4, 6), name="FrontNut")
a2.add(cq.Compound.makeCompound([pin(-2.5), pin(2.5)]), name="Pins")
a2.add(cq.Compound.makeCompound(wires), name="Copper")
a2.export(str(out / "old_case" / "model.step"))
""",
        encoding="utf-8",
    )
    (run_dir / "new_case").mkdir(parents=True)
    (run_dir / "old_case").mkdir(parents=True)
    subprocess.run([str(CAD_PYTHON), str(build_script), str(run_dir)], check=True)

    write_json(
        run_dir / "new_case" / "detail.json",
        {
            "task_id": 1,
            "state": "published",
            "part_number": "DEMO-01",
            "model_name": "m1",
            "usage": {"input_tokens": 100, "output_tokens": 20},
            "steps": [{"kind": "cad_succeeded", "elapsed_ms": 1000}],
            "validation": {
                "part_labels": {"housing": "胶壳", "coupling_nut": "锁紧螺母", "pins": "插针组", "conductors": "铜导体"},
                "part_manifest": {
                    "housing": {"label": "胶壳", "role": "outer_shell", "expected_solids": 1},
                    "coupling_nut": {"label": "锁紧螺母", "role": "metal_shell", "expected_solids": 1},
                    "pins": {"label": "插针组", "role": "pin", "expected_solids": 2},
                    "conductors": {"label": "铜导体", "role": "conductor", "expected_solids": 2},
                },
            },
        },
    )
    write_json(
        run_dir / "old_case" / "detail.json",
        {
            "task_id": 2,
            "state": "published",
            "part_number": "DEMO-01",
            "model_name": "m1",
            "usage": {"input_tokens": 100, "output_tokens": 20},
            "steps": [{"kind": "cad_succeeded", "elapsed_ms": 1000}],
            "validation": {
                "part_labels": {"Housing": "胶壳", "FrontNut": "前螺母", "Pins": "插针组", "Copper": "铜导体"},
            },
        },
    )

    items = [
        item("overall_len", "extent", rank="max", parts=["*"], value=27, tol=1.0),
        item("nut_exists", "exists", parts=["FrontNut", "螺母"], part_ids=["coupling_nut"]),
        item("pin_count", "count", parts=["pin"], part_ids=["pins"], value=2),
        item("pin_touch", "touch", "omitted", parts=["pin"], part_ids=["pins"], to=["conductor", "copper"], to_part_ids=["conductors"]),
    ]
    write_json(cases_dir / "new_case.json", case("new_case", items, verified_by="tester@2026-12-02"))
    write_json(cases_dir / "old_case.json", case("old_case", items, verified_by="tester@2026-12-02"))

    # Default mode: new_case uses part_id, old_case uses keyword_fallback
    res_def = score(run_dir, cases_dir)
    assert res_def.returncode == 0, res_def.stderr
    data_def = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    summary_def = data_def["summary"]
    assert summary_def["part_manifest_present"] == 1
    assert summary_def["part_manifest_valid"] == 1
    assert summary_def["part_id_hits"] == 3
    assert summary_def["keyword_fallback_hits"] == 3
    by_case_def = {c["case"]: c for c in data_def["cases"]}
    assert by_case_def["new_case"]["has_part_manifest"] is True
    assert by_case_def["new_case"]["part_manifest_valid"] is True
    assert by_case_def["old_case"]["has_part_manifest"] is False
    assert all(it["status"] == "pass" for c in data_def["cases"] for it in c["items"])
    assert [it["match_mode"] for it in by_case_def["new_case"]["items"] if it["id"] != "overall_len"] == [
        "part_id",
        "part_id",
        "part_id",
    ]
    assert [it["match_mode"] for it in by_case_def["old_case"]["items"] if it["id"] != "overall_len"] == [
        "keyword_fallback",
        "keyword_fallback",
        "keyword_fallback",
    ]
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "part_manifest 合规" in md and "ID 精确命中" in md

    # Strict mode: disables keyword fallback on old_case while new_case still passes cleanly
    res_strict = score(run_dir, cases_dir, "--strict-part-ids")
    assert res_strict.returncode == 0, res_strict.stderr
    data_strict = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    by_case_strict = {c["case"]: c for c in data_strict["cases"]}
    assert all(it["status"] == "pass" for it in by_case_strict["new_case"]["items"])
    old_statuses = {it["id"]: it["status"] for it in by_case_strict["old_case"]["items"]}
    assert old_statuses["overall_len"] == "pass"
    assert old_statuses["nut_exists"] == "fail"
    assert old_statuses["pin_count"] == "unmatched"
    assert old_statuses["pin_touch"] == "unmatched"


def test_eval_convert_submits_disable_reviewer_true(tmp_path):
    import argparse
    import hashlib
    import httpx
    from eval import run as eval_run

    case_dir = tmp_path / "drawings"
    case_dir.mkdir()
    img = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    sha = hashlib.sha256(img).hexdigest()
    (case_dir / f"{sha}.png").write_bytes(img)

    seen_forms = []

    class DummyResponse:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/batches":
            return httpx.Response(200, json={"id": 11, "is_eval": True})
        if request.method == "POST" and request.url.path == "/api/batches/11/files":
            seen_forms.append(request.content.decode("utf-8", errors="ignore"))
            return httpx.Response(202, json={"task_id": 22, "stage_id": 33})
        if request.method == "GET" and request.url.path == "/api/tasks/22/dynamic":
            return httpx.Response(200, json={"state": "published", "usage": {}})
        if request.method == "GET" and request.url.path == "/api/tasks/22/dynamic":
            return httpx.Response(200, json={"state": "published"})
        if request.method == "GET" and request.url.path == "/api/versions/0":
            return httpx.Response(404)
        return httpx.Response(200, json={})

    orig_eval = eval_run.EVAL
    orig_save = eval_run.save
    try:
        eval_run.EVAL = tmp_path
        eval_run.save = lambda client, tid, folder, provider_type=None: ("published", {"usage": {}})
        args = argparse.Namespace(timeout=1)
        with httpx.Client(base_url="http://testserver", transport=httpx.MockTransport(handler)) as client:
            eval_run.convert(
                client,
                [{"id": "case_x", "drawing_sha256": sha, "filename": "x.png"}],
                args,
                tmp_path / "out",
                {"id": 5, "provider_type": "openai"},
            )
    finally:
        eval_run.EVAL = orig_eval
        eval_run.save = orig_save

    assert len(seen_forms) == 1
    assert 'name="disable_reviewer"' in seen_forms[0]
    assert "true" in seen_forms[0]


def test_eval_convert_submits_reviewer_profile_when_given(tmp_path):
    import argparse
    import hashlib
    import httpx
    from eval import run as eval_run

    case_dir = tmp_path / "drawings"
    case_dir.mkdir()
    img = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    sha = hashlib.sha256(img).hexdigest()
    (case_dir / f"{sha}.png").write_bytes(img)
    seen_forms = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/batches":
            return httpx.Response(200, json={"id": 12, "is_eval": True})
        if request.method == "POST" and request.url.path == "/api/batches/12/files":
            seen_forms.append(request.content.decode("utf-8", errors="ignore"))
            return httpx.Response(202, json={"task_id": 23, "stage_id": 34})
        if request.method == "GET" and request.url.path == "/api/tasks/23/dynamic":
            return httpx.Response(200, json={"state": "published", "reading_version": 1, "usage": {}})
        return httpx.Response(200, json={})

    orig_eval = eval_run.EVAL
    orig_save = eval_run.save
    try:
        eval_run.EVAL = tmp_path
        eval_run.save = lambda client, tid, folder, provider_type=None: ("published", {"usage": {}, "reading_version": 1})
        args = argparse.Namespace(timeout=1, reviewer_profile=3)
        with httpx.Client(base_url="http://testserver", transport=httpx.MockTransport(handler)) as client:
            eval_run.convert(
                client,
                [{"id": "case_rev", "drawing_sha256": sha, "filename": "r.png"}],
                args,
                tmp_path / "out",
                {"id": 5, "provider_type": "openai"},
            )
    finally:
        eval_run.EVAL = orig_eval
        eval_run.save = orig_save

    assert len(seen_forms) == 1
    assert 'name="reviewer_profile_id"' in seen_forms[0]
    assert 'name="disable_reviewer"' not in seen_forms[0]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_make_negatives_includes_three_new_faults_and_score_supports_new_measures(tmp_path):
    neg_dir = tmp_path / "negatives_v2"
    maker = ROOT / "eval" / "make_negatives.py"
    gen = subprocess.run(
        [str(CAD_PYTHON), str(maker), "--out", str(neg_dir), "--synthetic-only"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert gen.returncode == 0, gen.stderr

    scored = score(neg_dir, neg_dir / "cases")
    assert scored.returncode == 0, scored.stderr
    report = json.loads((neg_dir / "results.json").read_text(encoding="utf-8"))
    case_ids = {c["case"] for c in report["cases"]}
    for required_new in ("neg_face_offset_shifted", "neg_hole_diameter_wrong", "neg_hole_pitch_wrong"):
        assert required_new in case_ids, f"missing {required_new} in {case_ids}"
    assert report["summary"]["cases"] >= 8
    assert report["summary"]["unmatched"] == 0
    for c in report["cases"]:
        assert c["state"] == "published"
        for it in c["items"]:
            assert it["status"] == "fail", f"negative {c['case']}.{it['id']} got {it['status']} ({it['note']})"

    # Positive + negative check for gap and face_offset in score.py
    run, cases = tmp_path / "run_gap", tmp_path / "cases_gap"
    (run / "gap_demo").mkdir(parents=True)
    build_gap_script = tmp_path / "build_gap.py"
    build_gap_script.write_text(
        """import sys, cadquery as cq
assy = cq.Assembly(name="GapDemo")
p1 = cq.Solid.makeBox(10, 10, 8, cq.Vector(0, -5, 0))
p2 = cq.Solid.makeBox(10, 10, 8, cq.Vector(25, -5, 0))
plate = cq.Workplane("XY").box(50, 30, 6).faces(">Z").workplane().pushPoints([(-10, 0), (10, 0)]).hole(6.0).translate((0, 20, 0)).val()
assy.add(p1, name="p1_housing")
assy.add(p2, name="p2_housing")
assy.add(plate, name="flange_plate")
assy.export(sys.argv[1])
""",
        encoding="utf-8",
    )
    subprocess.run([str(CAD_PYTHON), str(build_gap_script), str(run / "gap_demo" / "model.step")], check=True)
    write_json(run / "gap_demo" / "detail.json", {
        "task_id": 99, "state": "published", "part_number": "DEMO-01", "model_name": "test-model",
        "usage": {"input_tokens": 100, "output_tokens": 50},
        "validation": {"part_labels": {"p1_housing": "P1", "p2_housing": "P2", "flange_plate": "法兰"}},
        "steps": [{"kind": "cad_succeeded", "elapsed_ms": 100}],
    })
    write_json(cases / "gap_demo.json", case("gap_demo", [
        item("fo_ok", "face_offset", parts=["p1_housing"], of_face="+x", to=["p2_housing"], to_face="-x", value=15.0, tol=0.2),
        item("gap_ok", "gap", parts=["p1_housing"], to=["p2_housing"], value=15.0, tol=0.2),
        item("gap_bad", "gap", parts=["p1_housing"], to=["p2_housing"], value=20.0, tol=0.2),
        item("hd_ok", "hole_diameter", parts=["flange_plate"], axis="z", count=2, value=6.0, tol=0.1),
        item("hp_ok", "hole_pitch", parts=["flange_plate"], axis="z", mode="span", value=20.0, tol=0.1),
    ]))
    res = score(run, cases, "--include-drafts")
    assert res.returncode == 0, res.stderr
    gap_rep = json.loads((run / "results.json").read_text(encoding="utf-8"))
    st_map = {it["id"]: it["status"] for it in gap_rep["cases"][0]["items"]}
    assert st_map == {"fo_ok": "pass", "gap_ok": "pass", "gap_bad": "fail", "hd_ok": "pass", "hp_ok": "pass"}


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_make_negatives_ten_faults_and_score_supports_hole_to_face_and_solid_span(tmp_path):
    neg_dir = tmp_path / "negatives_ten"
    maker = ROOT / "eval" / "make_negatives.py"
    gen = subprocess.run(
        [str(CAD_PYTHON), str(maker), "--out", str(neg_dir), "--synthetic-only"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert gen.returncode == 0, gen.stderr

    scored = score(neg_dir, neg_dir / "cases")
    assert scored.returncode == 0, scored.stderr
    report = json.loads((neg_dir / "results.json").read_text(encoding="utf-8"))
    case_ids = {c["case"] for c in report["cases"]}
    for req in ("neg_hole_to_face_shifted", "neg_solid_span_wrong"):
        assert req in case_ids, f"missing {req} in {case_ids}"
    assert report["summary"]["cases"] >= 10
    assert report["summary"]["unmatched"] == 0
    for c in report["cases"]:
        assert c["state"] == "published"
        for it in c["items"]:
            assert it["status"] == "fail", f"negative {c['case']}.{it['id']} got {it['status']} ({it['note']})"

    # Positive + negative check for hole_to_face and solid_span in score.py
    run, cases = tmp_path / "run_h2f", tmp_path / "cases_h2f"
    (run / "h2f_demo").mkdir(parents=True)
    build_script = tmp_path / "build_h2f.py"
    build_script.write_text(
        """import sys, cadquery as cq
assy = cq.Assembly(name="H2FDemo")
housing = cq.Solid.makeBox(20, 12, 10, cq.Vector(0, 0, 0))
hole = cq.Solid.makeCylinder(2.1, 22, cq.Vector(-1, 6, 4.8), cq.Vector(1, 0, 0))
housing = cq.Workplane(obj=housing).cut(cq.Workplane(obj=hole)).val()
pins = cq.Compound.makeCompound([cq.Solid.makeCylinder(0.5, 6, cq.Vector(2 + i * 3.96, 6, 10), cq.Vector(0, 0, 1)) for i in range(5)])
assy.add(housing, name="housing")
assy.add(pins, name="pins")
assy.export(sys.argv[1])
""",
        encoding="utf-8",
    )
    subprocess.run([str(CAD_PYTHON), str(build_script), str(run / "h2f_demo" / "model.step")], check=True)
    write_json(run / "h2f_demo" / "detail.json", {
        "task_id": 100, "state": "published", "part_number": "DEMO-01", "model_name": "test-model",
        "usage": {"input_tokens": 100, "output_tokens": 50},
        "validation": {"part_labels": {"housing": "壳体", "pins": "插针"}},
        "steps": [{"kind": "cad_succeeded", "elapsed_ms": 100}],
    })
    write_json(cases / "h2f_demo.json", case("h2f_demo", [
        item("h2f_ok", "hole_to_face", parts=["housing"], axis="+x", to=["housing"], to_face="-z", select="nearest", value=4.8, tol=0.2),
        item("h2f_bad", "hole_to_face", parts=["housing"], axis="+x", to=["housing"], to_face="-z", select="nearest", value=6.0, tol=0.2),
        item("span_ok", "solid_span", parts=["pins"], direction="+x", count=5, value=15.84, tol=0.2),
        item("span_bad", "solid_span", parts=["pins"], direction="+x", count=5, value=12.0, tol=0.2),
    ]))
    res = score(run, cases, "--include-drafts")
    assert res.returncode == 0, res.stderr
    h2f_rep = json.loads((run / "results.json").read_text(encoding="utf-8"))
    st_map = {it["id"]: it["status"] for it in h2f_rep["cases"][0]["items"]}
    assert st_map == {"h2f_ok": "pass", "h2f_bad": "fail", "span_ok": "pass", "span_bad": "fail"}


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_score_matches_wl_b21_coupling_ring_via_metal_shell_role_without_false_positives(tmp_path, demo_step_file):
    run, cases = tmp_path / "run_cr", tmp_path / "cases_cr"
    (run / "wl_demo").mkdir(parents=True)
    # Build a small STEP with plug_body (role=metal_shell) and o_ring (role=seal)
    build_script = tmp_path / "build_cr.py"
    build_script.write_text(
        """import sys, cadquery as cq
assy = cq.Assembly(name="CRDemo")
assy.add(cq.Workplane("XY").box(10, 10, 10), name="plug_body")
assy.add(cq.Workplane("XY").box(2, 2, 2).translate((0, 0, 10)), name="o_ring")
assy.export(sys.argv[1])
""",
        encoding="utf-8",
    )
    subprocess.run([str(CAD_PYTHON), str(build_script), str(run / "wl_demo" / "model.step")], check=True)
    write_json(run / "wl_demo" / "detail.json", {
        "task_id": 239,
        "state": "published",
        "part_number": "WL-B21-417-12100",
        "model_name": "gpt-6.2-astra",
        "usage": {"input_tokens": 100, "output_tokens": 50},
        "validation": {
            "part_labels": {
                "plug_body": "② M12X08-01-026 屏蔽公头主体",
                "o_ring": "O型密封圈",
            },
            "part_manifest": {
                "plug_body": {"label": "② M12X08-01-026 屏蔽公头主体", "role": "metal_shell", "expected_solids": 1},
                "o_ring": {"label": "O型密封圈", "role": "seal", "expected_solids": 1},
            },
        },
        "steps": [{"kind": "cad_succeeded", "elapsed_ms": 100}],
    })
    write_json(cases / "wl_demo.json", case("wl_demo", [
        # Exact structure of wl-b21-417-12100.coupling_ring_exists:
        item(
            "coupling_ring_exists",
            "exists",
            parts=["Nut", "螺母", "Knurl", "滚花", "Coupling", "锁紧", "螺套"],
            part_ids=["coupling_nut", "metal_shell"],
        ),
        # Negative 1: coupling_nut_exists does NOT include metal_shell -> must stay fail!
        item(
            "coupling_nut_exists",
            "exists",
            parts=["Coupling", "锁紧", "滚花"],
            part_ids=["coupling_nut"],
        ),
        # Negative 2: cable_seal_exists must NOT falsely match o_ring just because both have role=seal!
        item(
            "cable_seal_exists",
            "exists",
            parts=["线缆密封", "防水塞", "cable_seal"],
            part_ids=["cable_seal", "seal"],
        ),
    ], part_numbers=["WL-B21-417-12100"]))

    res = score(run, cases, "--include-drafts")
    assert res.returncode == 0, res.stderr
    rep = json.loads((run / "results.json").read_text(encoding="utf-8"))
    st_map = {it["id"]: it["status"] for it in rep["cases"][0]["items"]}
    assert st_map == {
        "coupling_ring_exists": "pass",
        "coupling_nut_exists": "fail",
        "cable_seal_exists": "fail",
    }

    # Strict part_ids mode MUST NOT fall back to role
    res_strict = score(run, cases, "--include-drafts", "--strict-part-ids")
    assert res_strict.returncode == 0, res_strict.stderr
    rep_strict = json.loads((run / "results.json").read_text(encoding="utf-8"))
    st_strict = {it["id"]: it["status"] for it in rep_strict["cases"][0]["items"]}
    assert st_strict["coupling_ring_exists"] == "fail"





