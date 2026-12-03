import io
import json
from PIL import Image
import pytest


def _make_drawing(with_vector_boxes: bool = True):
    from app.drawing_input import PreparedDrawing

    img = Image.new("RGB", (1000, 600), color=(250, 250, 250))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw_png = buf.getvalue()
    text_boxes = (
        [
            {"t": "WL-B21-672", "b": [0.61, 0.85, 0.69, 0.875]},
            {"t": "848", "b": [0.62, 0.14, 0.655, 0.165]},
            {"t": "±20", "b": [0.658, 0.14, 0.69, 0.165]},
            {"t": "48.00", "b": [0.22, 0.12, 0.27, 0.145]},
            {"t": "800", "b": [0.48, 0.12, 0.52, 0.145]},
            {"t": "4.5", "b": [0.74, 0.30, 0.77, 0.325]},
        ]
        if with_vector_boxes
        else []
    )
    pages = [
        {
            "number": 1,
            "width": 1000,
            "height": 600,
            "rotation": 0,
            "text": "WL-B21-672 848 ±20 48.00 800",
            "image_key": "page-1",
            "text_kind": "vector" if with_vector_boxes else "raster_or_outlined",
            "word_count": len(text_boxes),
            "text_boxes": text_boxes,
        }
    ]
    return PreparedDrawing(
        filename="sample.pdf",
        source_kind="pdf" if with_vector_boxes else "image",
        source_sha256="a" * 64,
        source_bytes=b"",
        pages=pages,
        page_images={"page-1": raw_png},
        _hi_res_images={1: raw_png},
    )


def _valid_raw_spec():
    return {
        "part_number": {"value": "WL-B21-672", "source": "drawing", "page": 1, "bbox": [0.60, 0.84, 0.70, 0.88]},
        "title": "DP1310/P4 公头带0.3平方非屏蔽线-0.8M",
        "unit": "mm",
        "views": [{"id": "V1", "kind": "main", "broken": False, "page": 1, "bbox": [0.10, 0.10, 0.90, 0.45]}],
        "parts": [
            {
                "part_id": "plug_body",
                "label": "插头主体",
                "role": "outer_shell",
                "expected_solids": 1,
                "source": "drawing",
                "page": 1,
                "bbox": [0.20, 0.18, 0.42, 0.32],
            },
            {
                "part_id": "pins",
                "label": "插针组",
                "role": "pin",
                "expected_solids": 4,
                "source": "drawing",
                "page": 1,
                "bbox": [0.20, 0.20, 0.25, 0.28],
            },
            {
                "part_id": "conductors",
                "label": "铜芯导体",
                "role": "conductor",
                "expected_solids": 4,
                "source": "inferred",
                "page": 1,
                "bbox": None,
            },
        ],
        "dimensions": [
            {
                "id": "D1",
                "desc": "整体总长 848±20mm (48+800) WL-B21-672",
                "value": 848.0,
                "tol": 20.0,
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "*",
                "to": None,
                "source": "drawing",
                "page": 1,
                "bbox": [0.61, 0.13, 0.70, 0.17],
                "segment_ids": ["D2", "D3"],
                "critical": True,
            },
            {
                "id": "D2",
                "desc": "胶壳长度 (48.00mm)",
                "value": 48.0,
                "tol": [-0.5, 0.5],
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "plug_body",
                "source": "drawing",
                "page": 1,
                "bbox": [0.21, 0.11, 0.28, 0.15],
            },
            {
                "id": "D3",
                "desc": "出线长度 (800mm drawing)",
                "value": 800.0,
                "tol": 20.0,
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "conductors",
                "source": "drawing",
                "page": 1,
                "bbox": [0.47, 0.11, 0.53, 0.15],
            },
            {
                "id": "D4",
                "desc": "插针数量 4 PIN",
                "value": 4,
                "tol": 0,
                "measure": "count",
                "of": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.20, 0.20, 0.25, 0.28],
            },
            {
                "id": "D5",
                "desc": "插针中心距 4.5mm",
                "value": 4.5,
                "tol": 0.1,
                "measure": "pitch",
                "of": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.73, 0.29, 0.78, 0.33],
            },
            {
                "id": "D6",
                "desc": "铜芯与插针接触",
                "value": None,
                "tol": 0,
                "measure": "touch",
                "of": "conductors",
                "to": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.22, 0.22, 0.26, 0.26],
            },
        ],
        "technical_notes": [
            {
                "id": "N1",
                "text": "线尾平齐裁断，不带端子",
                "page": 1,
                "bbox": [0.55, 0.45, 0.75, 0.50],
                "status_hint": "manual_required",
                "reason": "工艺要求需目视确认",
            }
        ],
    }


def test_reading_spec_schema_calibration_and_consistency_rules():
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    spec = normalize_and_validate_reading_spec(_valid_raw_spec(), drawing)
    assert spec["schema"] == "reading-spec-v1"
    assert spec["version"] == 1
    assert spec["revision_reason"] == "initial_read"
    assert spec["part_number"]["bbox_confidence"] == "vector_calibrated"
    assert spec["dimensions"][0]["tol"] == [-20.0, 20.0]
    assert spec["dimensions"][0]["bbox_confidence"] == "vector_calibrated"
    assert spec["parts"][2]["bbox_confidence"] == "not_applicable"
    assert spec["calibration_summary"]["vector_calibrated"] >= 4
    assert spec["conflicts"] == []
    assert all(c["status"] == "pass" for c in spec["consistency_checks"])

    # Bad part_id / role / expected_solids / tol must raise clear ValueError
    bad_id = _valid_raw_spec()
    bad_id["parts"][0]["part_id"] = "PlugBody"
    with pytest.raises(ValueError, match="part_id"):
        normalize_and_validate_reading_spec(bad_id, drawing)

    bad_role = _valid_raw_spec()
    bad_role["parts"][0]["role"] = "wire_magic"
    with pytest.raises(ValueError, match="role"):
        normalize_and_validate_reading_spec(bad_role, drawing)

    bad_tol = _valid_raw_spec()
    bad_tol["dimensions"][0]["tol"] = [1.0, 2.0]
    with pytest.raises(ValueError, match="tol"):
        normalize_and_validate_reading_spec(bad_tol, drawing)

    # All 4 consistency checks produce structured conflicts when violated
    mismatch = _valid_raw_spec()
    mismatch["dimensions"][1]["value"] = 10.0  # 10 + 800 = 810 != 848±20 -> segment sum fail
    mismatch["dimensions"][3]["value"] = 6  # count 6 != pins expected_solids 4
    mismatch["dimensions"].append(
        {"id": "D7", "desc": "未知零件", "value": 10.0, "tol": 0.2, "measure": "extent", "of": "ghost_part", "source": "drawing", "page": 1}
    )
    mismatch["dimensions"].append(
        {"id": "D8", "desc": "矛盾胶壳长", "value": 55.0, "tol": 0.2, "measure": "extent", "rank": "max", "of": "plug_body", "source": "drawing", "page": 1}
    )
    bad_spec = normalize_and_validate_reading_spec(mismatch, drawing)
    rules = {c["rule"]: c["status"] for c in bad_spec["consistency_checks"]}
    assert rules["segment_sum_equals_overall"] == "fail"
    assert rules["count_matches_part_solids"] == "fail"
    assert rules["dimension_part_ref_valid"] == "fail"
    assert rules["conflicting_same_target_dimensions"] == "fail"
    assert len(bad_spec["conflicts"]) >= 4


def test_apply_user_confirmation_generates_immutable_v2():
    from app.reading_spec import apply_user_confirmation_to_reading_spec, normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"][1]["value"] = 10.0  # trigger segment mismatch
    v1 = normalize_and_validate_reading_spec(raw, drawing)
    assert v1["conflicts"]
    v1_snapshot = json.dumps(v1, sort_keys=True)

    v2 = apply_user_confirmation_to_reading_spec(
        v1,
        "人工复核图纸确认 D2=48.0mm",
        {"dimensions": {"D2": {"value": 48.0, "tol": [-0.5, 0.5]}}},
        drawing=drawing,
    )
    assert json.dumps(v1, sort_keys=True) == v1_snapshot  # v1 untouched
    assert v2["version"] == 2
    assert v2["revision_reason"] == "user_confirmed"
    assert v2["confirmation_answer"] == "人工复核图纸确认 D2=48.0mm"
    d2_v2 = next(d for d in v2["dimensions"] if d["id"] == "D2")
    assert d2_v2["value"] == 48.0
    assert d2_v2["source"] == "user_confirmed"
    assert v2["conflicts"] == []


def test_blind_review_zero_leak_selection_retry_and_comparison():
    from app.deepseek_client import ModelTurn
    from app.reading_review import (
        build_blind_review_payload,
        compare_reading_and_review,
        run_reviewer_crosscheck,
        select_key_review_items,
    )
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    # Add extra dimensions beyond max_items=8 to verify selection cap & priority
    for i in range(7, 15):
        raw["dimensions"].append(
            {
                "id": f"D{i}",
                "desc": f"普通段尺寸{i} 为 {10 + i}.5mm",
                "value": 10.5 + i,
                "tol": 0.2,
                "measure": "extent",
                "rank": "min",
                "of": "plug_body",
                "source": "drawing",
                "page": 1,
                "bbox": [0.30, 0.30, 0.35, 0.34],
            }
        )
    spec = normalize_and_validate_reading_spec(raw, drawing)

    key_items = select_key_review_items(spec, max_items=8)
    assert key_items["include_part_number"] is True
    assert len(key_items["items"]) == 8
    selected_ids = [it["id"] for it in key_items["items"]]
    assert selected_ids[:3] == ["D1", "D4", "D6"]  # overall/critical, count, touch prioritized

    payload = build_blind_review_payload(drawing, spec, key_items)
    prompt_blob = json.dumps({"sys": payload["system_prompt"], "usr": payload["user_text"]}, ensure_ascii=False)
    # Zero-leak assertion: part_number and all key item numbers MUST NOT appear in prompt text
    assert "WL-B21-672" not in prompt_blob
    assert "848" not in prompt_blob
    assert "48.00" not in prompt_blob and "48" not in prompt_blob
    assert "800" not in prompt_blob
    assert "4.5" not in prompt_blob
    assert payload["crop_images"]  # includes annotated crops

    # Comparison boundaries (consistent vs disputed)
    good_review = {
        "part_number": {"status": "ok", "value": "wl-b21-672", "page": 1, "note": "清晰"},
        "items": [
            {"id": "D1", "status": "ok", "value": 852.0, "present": None, "page": 1, "note": "848±20"},
            {"id": "D4", "status": "ok", "value": 4, "present": None, "page": 1, "note": "4pin"},
            {"id": "D6", "status": "ok", "value": None, "present": True, "page": 1, "note": "接触"},
        ],
    }
    diff_ok = compare_reading_and_review(
        spec,
        {"include_part_number": True, "part_number": spec["part_number"], "items": [spec["dimensions"][0], spec["dimensions"][3], spec["dimensions"][5]]},
        good_review,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        crop_keys=payload["crop_keys"],
    )
    assert diff_ok["schema"] == "review-diff-v1"
    assert diff_ok["status"] == "consistent"
    assert diff_ok["conflicts"] == []

    bad_review = {
        "part_number": {"status": "ok", "value": "WL-B99-000", "page": 1, "note": "diff"},
        "items": [
            {"id": "D1", "status": "ok", "value": 900.0, "present": None, "page": 1, "note": "out of tol"},
            {"id": "D4", "status": "ok", "value": 6, "present": None, "page": 1, "note": "wrong pins"},
            {"id": "D6", "status": "uncertain", "value": None, "present": False, "page": 1, "note": "blurry"},
        ],
    }
    diff_bad = compare_reading_and_review(
        spec,
        {"include_part_number": True, "part_number": spec["part_number"], "items": [spec["dimensions"][0], spec["dimensions"][3], spec["dimensions"][5]]},
        bad_review,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        crop_keys=payload["crop_keys"],
    )
    assert diff_bad["status"] == "disputed"
    assert diff_bad["part_number_diff"]["status"] == "disputed"
    assert all(it["status"] == "disputed" for it in diff_bad["item_diffs"])
    assert len(diff_bad["conflicts"]) == 4

    # Bad JSON retry -> second bad JSON marks reviewer_error + all disputed (never silent pass)
    calls = []

    class _BadJsonReviewer:
        def create_turn(self, **kwargs):
            calls.append(kwargs)
            return ModelTurn(
                text="not-json {{{",
                thinking="",
                tool_calls=[],
                stop_reason="end_turn",
                actual_model="deepseek-flash",
                request_id=f"r-{len(calls)}",
                response_id=f"r-{len(calls)}",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": "not-json"},
            )

    from app.deepseek_client import RuntimeModelConfig

    rev_cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-flash",
        api_key="sk-test",
        provider_type="deepseek",
        provider_name="DS",
    )
    out = run_reviewer_crosscheck(rev_cfg, drawing, spec, client_factory=lambda c: _BadJsonReviewer())
    assert len(calls) == 2
    assert out["review_diff"]["status"] == "reviewer_error"
    assert all(it["status"] == "disputed" for it in out["review_diff"]["item_diffs"])
    assert len(out["review_diff"]["conflicts"]) >= 1
