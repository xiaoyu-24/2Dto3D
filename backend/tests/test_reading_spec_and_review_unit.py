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
        {"id": "D7", "desc": "未知零件", "value": 10.0, "tol": 0.2, "measure": "extent", "rank": "max", "of": "ghost_part", "source": "drawing", "page": 1}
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


def test_3c_v2_reading_spec_normalization_calibration_and_confirmation():
    from app.drawing_input import PreparedDrawing
    from app.reading_spec import (
        apply_user_confirmation_to_reading_spec,
        normalize_and_validate_reading_spec,
        parse_confirmation_updates,
    )

    drawing = _make_drawing(with_vector_boxes=True)
    # Add vector boxes for numeric count (4) and numeric manual (2.5)
    drawing.pages[0]["text_boxes"].extend(
        [
            {"t": "4", "b": [0.21, 0.21, 0.24, 0.24]},
            {"t": "2.5", "b": [0.61, 0.30, 0.65, 0.33]},
        ]
    )

    # 1. Alias normalization ("assembly", "all") -> "*" + critical default True; numeric count/manual calibrated
    raw_alias = _valid_raw_spec()
    raw_alias["dimensions"][0]["of"] = "assembly"
    raw_alias["dimensions"][0].pop("critical", None)
    raw_alias["dimensions"].append(
        {
            "id": "D_HOLE",
            "desc": "安装孔径 Ø2.5mm",
            "value": 2.5,
            "tol": 0.1,
            "measure": "manual",
            "of": "all",
            "source": "drawing",
            "page": 1,
            "bbox": [0.60, 0.29, 0.66, 0.34],
        }
    )
    spec_alias = normalize_and_validate_reading_spec(raw_alias, drawing)
    dims_map = {d["id"]: d for d in spec_alias["dimensions"]}
    assert dims_map["D1"]["of"] == "*"
    assert dims_map["D1"]["critical"] is True
    assert dims_map["D_HOLE"]["of"] == "*"
    assert dims_map["D4"]["bbox_confidence"] == "vector_calibrated"
    assert dims_map["D_HOLE"]["bbox_confidence"] == "vector_calibrated"
    assert all(c["status"] == "pass" for c in spec_alias["consistency_checks"])

    # 2. Dict `of` must be rejected with clear ValueError mentioning manual/part_id
    bad_dict_of = _valid_raw_spec()
    bad_dict_of["dimensions"][1]["of"] = {"base": "plug_body", "feature": "slot"}
    with pytest.raises(ValueError, match="manual"):
        normalize_and_validate_reading_spec(bad_dict_of, drawing)

    # 3. Missing `rank` on `extent` and `single_solid_extent` must be rejected
    for m in ("extent", "single_solid_extent"):
        bad_rank = _valid_raw_spec()
        bad_rank["dimensions"][1]["measure"] = m
        bad_rank["dimensions"][1]["rank"] = None
        with pytest.raises(ValueError, match="rank"):
            normalize_and_validate_reading_spec(bad_rank, drawing)

    # 4. `pitch` on single-solid part (`plug_body`, expected_solids=1) must be rejected
    bad_pitch = _valid_raw_spec()
    bad_pitch["dimensions"][4]["of"] = "plug_body"
    with pytest.raises(ValueError, match="pitch"):
        normalize_and_validate_reading_spec(bad_pitch, drawing)

    # 5. Confirmation shortcut semantics: adopt reviewer vs confirm modeling vs explicit override precedence
    rev_diff = {
        "schema": "review-diff-v1",
        "status": "disputed",
        "part_number_diff": {"modeling_value": "WL-B21-672", "reviewer_value": "WL-B21-673", "status": "disputed"},
        "item_diffs": [
            {"id": "D1", "status": "disputed", "modeling_value": 848.0, "reviewer_value": 850.0},
            {"id": "D4", "status": "disputed", "modeling_value": 4, "reviewer_value": 6},
        ],
    }
    upd_rev = parse_confirmation_updates("按评审读数修正", spec_alias, review_diff=rev_diff)
    assert upd_rev["part_number"] == "WL-B21-673"
    assert upd_rev["dimensions"]["D1"]["value"] == 850.0
    assert upd_rev["dimensions"]["D4"]["value"] == 6
    assert upd_rev["parts"]["pins"]["expected_solids"] == 6

    v2_rev = apply_user_confirmation_to_reading_spec(spec_alias, "按评审读数修正", upd_rev, drawing=drawing)
    assert v2_rev["part_number"]["value"] == "WL-B21-673"
    assert v2_rev["part_number"]["source"] == "user_confirmed"
    v2_dims = {d["id"]: d for d in v2_rev["dimensions"]}
    v2_parts = {p["part_id"]: p for p in v2_rev["parts"]}
    assert v2_dims["D4"]["value"] == 6.0
    assert v2_parts["pins"]["expected_solids"] == 6
    assert next(c["status"] for c in v2_rev["consistency_checks"] if c["rule"] == "count_matches_part_solids") == "pass"

    upd_mod = parse_confirmation_updates("确认按建模读数执行", spec_alias, review_diff=rev_diff)
    assert upd_mod["part_number"] == {"source": "user_confirmed"}
    assert upd_mod["dimensions"]["D1"] == {}
    assert upd_mod["dimensions"]["D4"] == {}
    v2_mod = apply_user_confirmation_to_reading_spec(spec_alias, "确认按建模读数执行", upd_mod, drawing=drawing)
    assert v2_mod["part_number"]["value"] == "WL-B21-672"
    assert v2_mod["part_number"]["source"] == "user_confirmed"

    upd_mix = parse_confirmation_updates("按评审读数修正 D1=849.5", spec_alias, review_diff=rev_diff)
    assert upd_mix["dimensions"]["D1"]["value"] == 849.5
    assert upd_mix["dimensions"]["D4"]["value"] == 6


def test_3c_v2_wildcard_part_number_templates_and_single_solid_extent_review():
    from app.reading_review import compare_reading_and_review, select_key_review_items
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"].append(
        {
            "id": "D_SSE",
            "desc": "单根插针长 14.0mm",
            "value": 14.0,
            "tol": 0.2,
            "measure": "single_solid_extent",
            "rank": "max",
            "of": "pins",
            "source": "drawing",
            "page": 1,
            "bbox": [0.22, 0.22, 0.28, 0.28],
        }
    )
    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = select_key_review_items(spec, max_items=10)
    assert any(it["id"] == "D_SSE" for it in key_items["items"])

    sse_item = next(it for it in key_items["items"] if it["id"] == "D_SSE")
    diff_sse_ok = compare_reading_and_review(
        spec,
        {"include_part_number": False, "items": [sse_item]},
        {"items": [{"id": "D_SSE", "status": "ok", "value": 14.1, "page": 1}]},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_sse_ok["status"] == "consistent"
    diff_sse_bad = compare_reading_and_review(
        spec,
        {"include_part_number": False, "items": [sse_item]},
        {"items": [{"id": "D_SSE", "status": "ok", "value": 15.0, "page": 1}]},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_sse_bad["status"] == "disputed"

    positive_pairs = [
        ("014-1210-301", "014-XXXX-XXX"),
        ("243-128-02010", "243-XXX-02010"),
        ("DF04-1208-001", "DF04-XXXX-XXX"),
        ("B1-1234-01", "B1-XXXX-01"),
        ("12-08-34", "12-XX-34"),
        ("PN-A-01", "PN-X-01"),
        ("142-32-01", "142-3X-01"),
        ("WL-B1-02", "WL-**-02"),
        ("014-XXXX-XXX", "014-1210-301"),
    ]
    for mod_pn, rev_pn in positive_pairs:
        s = dict(spec)
        s["part_number"] = {"value": mod_pn, "source": "drawing", "page": 1}
        d = compare_reading_and_review(
            s,
            {"include_part_number": True, "part_number": s["part_number"], "items": []},
            {"part_number": {"status": "ok", "value": rev_pn, "page": 1, "note": "系列图"}, "items": []},
            reviewer_model="deepseek-flash",
            reviewer_family="deepseek",
        )
        assert d["part_number_diff"]["status"] == "consistent", (mod_pn, rev_pn, d)
        assert "通配模板" in d["part_number_diff"]["note"]

    negative_pairs = [
        ("0119", "D119"),
        ("MAX232", "MA1232"),
        ("XXXXXXXX", "12345678"),
        ("014-1234567-301", "014-XXXX-XXX"),
        ("014-XXXX-XXX", "014-****-***"),
        ("AB-12", "AB-XX"),
    ]
    for mod_pn, rev_pn in negative_pairs:
        s = dict(spec)
        s["part_number"] = {"value": mod_pn, "source": "drawing", "page": 1}
        d = compare_reading_and_review(
            s,
            {"include_part_number": True, "part_number": s["part_number"], "items": []},
            {"part_number": {"status": "ok", "value": rev_pn, "page": 1, "note": "不一致"}, "items": []},
            reviewer_model="deepseek-flash",
            reviewer_family="deepseek",
        )
        assert d["part_number_diff"]["status"] == "disputed", (mod_pn, rev_pn, d)


def test_review_case_insensitive_id_and_dict_items_matching():
    from app.reading_review import _extract_review_items_map, compare_reading_and_review
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    # Lowercase IDs in spec (like wl-b21-672 using d2/d4)
    raw["dimensions"][1]["id"] = "d2"
    raw["dimensions"][3]["id"] = "d4"
    raw["dimensions"][0]["segment_ids"] = ["d2", "D3"]
    spec = normalize_and_validate_reading_spec(raw, drawing)
    d2_item = next(d for d in spec["dimensions"] if d["id"] == "d2")
    d4_item = next(d for d in spec["dimensions"] if d["id"] == "d4")
    key_items = {"include_part_number": False, "items": [d2_item, d4_item]}

    # 1. List items with uppercase / backtick-wrapped IDs match lowercase spec IDs
    list_review = {
        "items": [
            {"id": "`D2`", "status": "ok", "value": 48.0, "present": None, "page": 1, "note": "48"},
            {"id": " D4 ", "status": "ok", "value": 4, "present": None, "page": 1, "note": "4 pin"},
        ]
    }
    assert set(_extract_review_items_map(list_review).keys()) == {"d2", "d4"}
    diff_list = compare_reading_and_review(
        spec, key_items, list_review, reviewer_model="deepseek-flash", reviewer_family="deepseek"
    )
    assert diff_list["status"] == "consistent", diff_list
    assert diff_list["conflicts"] == []

    # 2. Dict-shaped `items` also matches case-insensitively
    dict_review = {
        "items": {
            "D2": {"status": "ok", "value": 48.1, "present": None, "page": 1, "note": "dict d2"},
            "d4": {"status": "ok", "value": 4, "present": None, "page": 1, "note": "dict d4"},
        }
    }
    assert set(_extract_review_items_map(dict_review).keys()) == {"d2", "d4"}
    diff_dict = compare_reading_and_review(
        spec, key_items, dict_review, reviewer_model="deepseek-flash", reviewer_family="deepseek"
    )
    assert diff_dict["status"] == "consistent", diff_dict
    assert diff_dict["conflicts"] == []


def test_review_missing_items_triggers_one_completion_retry_and_merges():
    from app.deepseek_client import ModelTurn, RuntimeModelConfig
    from app.reading_review import run_reviewer_crosscheck
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    # Keep 3 simple dimensions so first turn returns only part_number + D1, omitting D4 & D6
    raw["dimensions"] = [raw["dimensions"][0], raw["dimensions"][3], raw["dimensions"][5]]
    raw["dimensions"][0].pop("segment_ids", None)
    spec = normalize_and_validate_reading_spec(raw, drawing)

    turns_text = [
        json.dumps(
            {
                "part_number": {"status": "ok", "value": "WL-B21-672", "page": 1, "note": "first pn"},
                "items": [
                    {"id": "D1", "status": "ok", "value": 848.0, "present": None, "page": 1, "note": "first d1"},
                ],
            }
        ),
        json.dumps(
            {
                # Attempt to overwrite D1 with wrong value must be ignored; only missing D4/D6 are merged
                "items": [
                    {"id": "D1", "status": "ok", "value": 999.0, "present": None, "page": 1, "note": "should not overwrite"},
                    {"id": "d4", "status": "ok", "value": 4, "present": None, "page": 1, "note": "filled d4"},
                    {"id": "D6", "status": "ok", "value": None, "present": True, "page": 1, "note": "filled d6"},
                ]
            }
        ),
    ]
    recorded_calls = []

    class _PartialThenCompleteReviewer:
        def create_turn(self, **kwargs):
            idx = len(recorded_calls)
            recorded_calls.append(kwargs)
            return ModelTurn(
                text=turns_text[idx],
                thinking="",
                tool_calls=[],
                stop_reason="end_turn",
                actual_model="deepseek-flash",
                request_id=f"fill-{idx}",
                response_id=f"fill-{idx}",
                usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                elapsed_ms=15,
                raw_assistant={"role": "assistant", "content": turns_text[idx]},
            )

    rev_cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-flash",
        api_key="sk-test",
        provider_type="deepseek",
        provider_name="DS",
    )
    out = run_reviewer_crosscheck(rev_cfg, drawing, spec, client_factory=lambda c: _PartialThenCompleteReviewer())
    assert len(recorded_calls) == 2
    assert out["review_diff"]["status"] == "consistent", out["review_diff"]
    assert out["review_diff"]["conflicts"] == []
    assert out["usage"]["input_tokens"] == 40
    # First-round D1 value preserved (848.0, not overwritten by 999.0)
    d1_row = next(r for r in out["review_diff"]["item_diffs"] if r["id"] == "D1")
    assert d1_row["reviewer_value"] == 848.0


def test_review_completion_retry_prompt_enforces_zero_leak():
    from app.deepseek_client import ModelTurn, RuntimeModelConfig
    from app.reading_review import collect_forbidden_tokens, find_leaked_tokens, run_reviewer_crosscheck, select_key_review_items
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"] = [raw["dimensions"][0], raw["dimensions"][1], raw["dimensions"][3]]
    raw["dimensions"][0].pop("segment_ids", None)
    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = select_key_review_items(spec, max_items=8)
    forbidden = collect_forbidden_tokens(spec, key_items)

    captured_messages = []

    class _MissingPnAndItemsReviewer:
        def create_turn(self, **kwargs):
            captured_messages.append(kwargs["messages"])
            idx = len(captured_messages) - 1
            if idx == 0:
                # Omit part_number and D2/D4
                txt = json.dumps({"items": [{"id": "D1", "status": "ok", "value": 848.0, "present": None, "page": 1}]})
            else:
                txt = json.dumps(
                    {
                        "part_number": {"status": "ok", "value": "WL-B21-672", "page": 1},
                        "items": [
                            {"id": "D2", "status": "ok", "value": 48.0, "present": None, "page": 1},
                            {"id": "D4", "status": "ok", "value": 4, "present": None, "page": 1},
                        ],
                    }
                )
            return ModelTurn(
                text=txt,
                thinking="",
                tool_calls=[],
                stop_reason="end_turn",
                actual_model="deepseek-flash",
                request_id=f"zl-{idx}",
                response_id=f"zl-{idx}",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": txt},
            )

    rev_cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-flash",
        api_key="sk-test",
        provider_type="deepseek",
        provider_name="DS",
    )
    out = run_reviewer_crosscheck(rev_cfg, drawing, spec, client_factory=lambda c: _MissingPnAndItemsReviewer())
    assert len(captured_messages) == 2
    assert out["review_diff"]["status"] == "consistent"
    followup_msg = captured_messages[1][-1]["content"]
    assert isinstance(followup_msg, str)
    assert "D2" in followup_msg and "D4" in followup_msg and "part_number" in followup_msg
    assert find_leaked_tokens(followup_msg, forbidden) == []
    assert "WL-B21-672" not in followup_msg
    assert "848" not in followup_msg
    assert "48" not in followup_msg


def test_review_still_missing_after_retry_marks_disputed_with_clear_note():
    from app.deepseek_client import ModelTurn, RuntimeModelConfig
    from app.reading_review import run_reviewer_crosscheck
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"] = [raw["dimensions"][0], raw["dimensions"][3]]
    raw["dimensions"][0].pop("segment_ids", None)
    spec = normalize_and_validate_reading_spec(raw, drawing)

    calls = []

    class _AlwaysOmitsD4Reviewer:
        def create_turn(self, **kwargs):
            calls.append(kwargs)
            txt = json.dumps(
                {
                    "part_number": {"status": "ok", "value": "WL-B21-672", "page": 1, "note": "ok"},
                    "items": [
                        {"id": "D1", "status": "ok", "value": 848.0, "present": None, "page": 1, "note": "ok"},
                    ],
                }
            )
            return ModelTurn(
                text=txt,
                thinking="",
                tool_calls=[],
                stop_reason="end_turn",
                actual_model="deepseek-flash",
                request_id=f"om-{len(calls)}",
                response_id=f"om-{len(calls)}",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": txt},
            )

    rev_cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-flash",
        api_key="sk-test",
        provider_type="deepseek",
        provider_name="DS",
    )
    out = run_reviewer_crosscheck(rev_cfg, drawing, spec, client_factory=lambda c: _AlwaysOmitsD4Reviewer())
    assert len(calls) == 2
    diff = out["review_diff"]
    assert diff["status"] == "disputed"
    d1_row = next(r for r in diff["item_diffs"] if r["id"] == "D1")
    d4_row = next(r for r in diff["item_diffs"] if r["id"] == "D4")
    assert d1_row["status"] == "consistent"
    assert d4_row["status"] == "disputed"
    assert d4_row["reviewer_value"] is None
    assert d4_row["note"] == "评审未返回该检查项"
    assert len(diff["conflicts"]) == 1
    assert diff["conflicts"][0]["id"] == "D4"
    assert diff["conflicts"][0]["note"] == "评审未返回该检查项"


def test_reading_pipeline_mode_defaults_to_gate_with_env_fallback(monkeypatch):
    from app.agent_runner import get_reading_pipeline_mode

    monkeypatch.delenv("READING_PIPELINE_MODE", raising=False)
    assert get_reading_pipeline_mode() == "gate"

    monkeypatch.setenv("READING_PIPELINE_MODE", "invalid_mode")
    assert get_reading_pipeline_mode() == "gate"

    for mode in ("shadow", "legacy", "gate"):
        monkeypatch.setenv("READING_PIPELINE_MODE", mode)
        assert get_reading_pipeline_mode() == mode


def test_pn_user_hint_marks_user_specified_not_conflict():
    from app.reading_review import compare_reading_and_review
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"]["value"] = "WLU3F0-1811G1190"
    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = {"include_part_number": True, "part_number": spec["part_number"], "items": []}

    # Reviewer reads template or completely different value, or even omits value -> user_specified, not conflict
    for rev_json, expected_rev in [
        ({"part_number": {"status": "ok", "value": "WLU3F0-181XX190", "page": 1}, "items": []}, "WLU3F0-181XX190"),
        ({"part_number": {"status": "ok", "value": "OTHER-PN-999", "page": 1}, "items": []}, "OTHER-PN-999"),
        ({"part_number": {"status": "uncertain", "value": None, "page": 1}, "items": []}, "无"),
    ]:
        diff = compare_reading_and_review(
            spec,
            key_items,
            rev_json,
            reviewer_model="deepseek-flash",
            reviewer_family="deepseek",
            user_hint=" wlu3f0-1811g1190 ",
        )
        assert diff["part_number_diff"]["status"] == "user_specified"
        assert "用户指定型号" in diff["part_number_diff"]["note"]
        assert expected_rev in diff["part_number_diff"]["note"]
        assert all(c["id"] != "part_number" for c in diff["conflicts"])
        assert diff["status"] == "consistent"


def test_pn_template_variable_length_match():
    from app.reading_review import compare_reading_and_review
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"]["value"] = "WLU3F0-1811G1190"
    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = {"include_part_number": True, "part_number": spec["part_number"], "items": []}

    for template_pn in ("WLU3F0-181XX190", "WLU3F0-181XXX190"):
        diff = compare_reading_and_review(
            spec,
            key_items,
            {"part_number": {"status": "ok", "value": template_pn, "page": 1}, "items": []},
            reviewer_model="deepseek-flash",
            reviewer_family="deepseek",
        )
        assert diff["part_number_diff"]["status"] == "consistent", (template_pn, diff)
        assert "通配模板" in diff["part_number_diff"]["note"]
        assert diff["status"] == "consistent"


def test_pn_real_mismatch_still_disputed():
    from app.reading_review import compare_reading_and_review
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"]["value"] = "WLU3F0-1811G1190"
    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = {"include_part_number": True, "part_number": spec["part_number"], "items": []}

    # No hint -> disputed
    diff_no_hint = compare_reading_and_review(
        spec,
        key_items,
        {"part_number": {"status": "ok", "value": "WLU3F0-2811G1190", "page": 1}, "items": []},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_no_hint["part_number_diff"]["status"] == "disputed"
    assert diff_no_hint["status"] == "disputed"
    assert any(c["id"] == "part_number" for c in diff_no_hint["conflicts"])

    # Hint different from modeling part_number -> original logic applies (still disputed)
    diff_other_hint = compare_reading_and_review(
        spec,
        key_items,
        {"part_number": {"status": "ok", "value": "WLU3F0-2811G1190", "page": 1}, "items": []},
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        user_hint="WLU3F0-999999999",
    )
    assert diff_other_hint["part_number_diff"]["status"] == "disputed"
    assert diff_other_hint["status"] == "disputed"


def test_pn_template_guards_kept():
    from app.reading_review import _matches_pn_template

    # Wildcard run exceeded n+2: XX (n=2) allows at most 4 chars, 5 chars must fail
    assert _matches_pn_template("WLU3F0-18112345190", "WLU3F0-181XX190") is None
    assert _matches_pn_template("014-1234567-301", "014-XXXX-XXX") is None
    # Too few literal chars (<4)
    assert _matches_pn_template("AB-123", "AB-XX") is None
    assert _matches_pn_template("12345678", "XXXXXXXX") is None
    # Concrete itself contains wildcard
    assert _matches_pn_template("014-XXXX-XXX", "014-****-***") is None
    assert _matches_pn_template("WLU3F0-181*190", "WLU3F0-181XX190") is None


def test_blind_payload_never_contains_user_hint():
    from app.deepseek_client import ModelTurn, RuntimeModelConfig
    from app.reading_review import run_reviewer_crosscheck
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"]["value"] = "WLU3F0-1811G1190"
    raw["dimensions"] = [raw["dimensions"][0]]
    raw["dimensions"][0].pop("segment_ids", None)
    spec = normalize_and_validate_reading_spec(raw, drawing)

    captured_payload_texts = []

    class _SpyReviewer:
        def create_turn(self, **kwargs):
            for m in kwargs.get("messages") or []:
                c = m.get("content")
                if isinstance(c, str):
                    captured_payload_texts.append(c)
                elif isinstance(c, list):
                    for blk in c:
                        if isinstance(blk, dict) and blk.get("type") == "text":
                            captured_payload_texts.append(str(blk.get("text") or ""))
            txt = json.dumps(
                {
                    "part_number": {"status": "ok", "value": "WLU3F0-181XX190", "page": 1},
                    "items": [{"id": "D1", "status": "ok", "value": 848.0, "present": None, "page": 1}],
                }
            )
            return ModelTurn(
                text=txt,
                thinking="",
                tool_calls=[],
                stop_reason="end_turn",
                actual_model="deepseek-flash",
                request_id="spy-1",
                response_id="spy-1",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": txt},
            )

    rev_cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-flash",
        api_key="sk-test",
        provider_type="deepseek",
        provider_name="DS",
    )
    hint = "WLU3F0-1811G1190"
    out = run_reviewer_crosscheck(
        rev_cfg,
        drawing,
        spec,
        client_factory=lambda c: _SpyReviewer(),
        user_hint=hint,
    )
    full_user_text = "\n".join(captured_payload_texts)
    assert hint not in full_user_text
    assert out["review_diff"]["part_number_diff"]["status"] == "user_specified"
    assert out["review_diff"]["status"] == "consistent"


def test_parse_confirmation_updates_ignores_user_specified_pn():
    from app.reading_spec import normalize_and_validate_reading_spec, parse_confirmation_updates

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"]["value"] = "WLU3F0-1811G1190"
    spec = normalize_and_validate_reading_spec(raw, drawing)
    rev_diff = {
        "schema": "review-diff-v1",
        "status": "disputed",
        "part_number_diff": {
            "modeling_value": "WLU3F0-1811G1190",
            "reviewer_value": "WLU3F0-181XX190",
            "status": "user_specified",
        },
        "item_diffs": [
            {"id": "D1", "status": "disputed", "modeling_value": 848.0, "reviewer_value": 850.0},
        ],
    }

    upd_rev = parse_confirmation_updates("按评审读数修正", spec, review_diff=rev_diff)
    assert "part_number" not in upd_rev
    assert upd_rev["dimensions"]["D1"]["value"] == 850.0

    upd_mod = parse_confirmation_updates("确认按建模读数执行", spec, review_diff=rev_diff)
    assert "part_number" not in upd_mod
    assert upd_mod["dimensions"]["D1"] == {}


def test_variant_selection_normalized_and_preserved():
    from app.reading_spec import apply_user_confirmation_to_reading_spec, normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)

    # 1. Valid variant_selection: keep only 4 keys, cap candidates at 20, preserve across v1 -> v2
    raw = _valid_raw_spec()
    raw["variant_selection"] = {
        "mode": "auto",
        "selected": "B200528F0-23211A101",
        "candidates": [f"CAND-{i:02d}" for i in range(25)] + ["  ", ""],
        "basis": "主视图绘制双排 32 针",
        "extra_junk": "should_be_dropped",
    }
    v1 = normalize_and_validate_reading_spec(raw, drawing)
    vs = v1.get("variant_selection")
    assert isinstance(vs, dict)
    assert set(vs.keys()) == {"mode", "selected", "candidates", "basis"}
    assert vs["mode"] == "auto"
    assert vs["selected"] == "B200528F0-23211A101"
    assert len(vs["candidates"]) == 20
    assert vs["candidates"][0] == "CAND-00" and vs["candidates"][-1] == "CAND-19"
    assert vs["basis"] == "主视图绘制双排 32 针"

    v2 = apply_user_confirmation_to_reading_spec(v1, "确认按建模读数执行", {}, drawing=drawing)
    assert v2.get("variant_selection") == vs

    # 2. Invalid mode -> drop entire variant_selection
    raw_bad = _valid_raw_spec()
    raw_bad["variant_selection"] = {
        "mode": "random_guess",
        "selected": "X",
        "candidates": ["X"],
        "basis": "bad",
    }
    v_bad = normalize_and_validate_reading_spec(raw_bad, drawing)
    assert "variant_selection" not in v_bad


def test_confirmation_history_appended_on_v2():
    from app.reading_spec import (
        apply_user_confirmation_to_reading_spec,
        format_reading_spec_for_modeling,
        normalize_and_validate_reading_spec,
    )

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    v1 = normalize_and_validate_reading_spec(
        raw,
        drawing,
        confirmation_history=[{"round": 1, "question": "缺总高尺寸，请确认？", "answer": "总高 18.6mm"}],
    )
    assert v1["confirmation_history"] == [
        {"round": 1, "question": "缺总高尺寸，请确认？", "answer": "总高 18.6mm"}
    ]

    v2 = apply_user_confirmation_to_reading_spec(
        v1,
        "D2=48.0",
        {"dimensions": {"D2": {"value": 48.0}}},
        drawing=drawing,
        question="D2 存在分歧，请确认？",
    )
    assert v2["confirmation_history"] == [
        {"round": 1, "question": "缺总高尺寸，请确认？", "answer": "总高 18.6mm"},
        {"round": 2, "question": "D2 存在分歧，请确认？", "answer": "D2=48.0"},
    ]

    formatted = format_reading_spec_for_modeling(v2)
    assert "- 人工确认 #1：问 缺总高尺寸，请确认？ / 答 总高 18.6mm" in formatted
    assert "- 人工确认 #2：问 D2 存在分歧，请确认？ / 答 D2=48.0" in formatted
    assert "人工确认裁决" not in formatted

    # Backward compatibility: legacy spec with only confirmation_answer still formats cleanly
    legacy_spec = normalize_and_validate_reading_spec(_valid_raw_spec(), drawing, confirmation_answer="旧格式答复")
    assert "confirmation_history" not in legacy_spec
    assert "旧格式答复" in format_reading_spec_for_modeling(legacy_spec)


def test_user_supplied_source_valid_with_ref_and_no_vector_calibration():
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"] = {
        "value": "WL-B21-672",
        "source": "user_supplied",
        "ref": "attachment:1",
        "page": 1,
        "bbox": [0.60, 0.84, 0.70, 0.88],
    }
    raw["parts"][0]["source"] = "user_supplied"
    raw["parts"][0]["ref"] = "attachment:2"
    raw["dimensions"][0]["source"] = "user_supplied"
    raw["dimensions"][0]["ref"] = "notes"
    raw["dimensions"][1]["source"] = "user_supplied"
    raw["dimensions"][1]["ref"] = "attachment:1"

    spec = normalize_and_validate_reading_spec(raw, drawing)
    assert spec["part_number"]["source"] == "user_supplied"
    assert spec["part_number"]["ref"] == "attachment:1"
    assert spec["part_number"]["bbox"] is None
    assert spec["part_number"]["bbox_confidence"] == "not_applicable"
    assert spec["part_number"]["matched_text"] is None

    assert spec["parts"][0]["source"] == "user_supplied"
    assert spec["parts"][0]["ref"] == "attachment:2"
    assert spec["parts"][0]["bbox"] is None
    assert spec["parts"][0]["bbox_confidence"] == "not_applicable"

    d1 = next(d for d in spec["dimensions"] if d["id"] == "D1")
    d2 = next(d for d in spec["dimensions"] if d["id"] == "D2")
    assert d1["source"] == "user_supplied"
    assert d1["ref"] == "notes"
    assert d1["bbox"] is None
    assert d1["bbox_confidence"] == "not_applicable"
    assert d1["matched_text"] is None
    assert d2["source"] == "user_supplied"
    assert d2["ref"] == "attachment:1"
    assert d2["bbox"] is None
    assert d2["bbox_confidence"] == "not_applicable"


def test_invalid_ref_dropped_and_ref_ignored_for_non_user_supplied():
    from app.reading_spec import apply_user_confirmation_to_reading_spec, normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    # Invalid ref values on user_supplied must be dropped
    raw["part_number"]["source"] = "user_supplied"
    raw["part_number"]["ref"] = "attachment:0"
    raw["parts"][0]["source"] = "user_supplied"
    raw["parts"][0]["ref"] = "invalid_ref"
    raw["dimensions"][0]["source"] = "user_supplied"
    raw["dimensions"][0]["ref"] = "attachment:-1"
    # Valid ref syntax on non-user_supplied must be ignored/dropped
    raw["dimensions"][1]["source"] = "drawing"
    raw["dimensions"][1]["ref"] = "notes"
    raw["parts"][2]["source"] = "inferred"
    raw["parts"][2]["ref"] = "attachment:1"
    # Valid user_supplied item to verify confirmation drops ref when promoted to user_confirmed
    raw["dimensions"][2]["source"] = "user_supplied"
    raw["dimensions"][2]["ref"] = "notes"

    spec = normalize_and_validate_reading_spec(raw, drawing)
    assert "ref" not in spec["part_number"]
    assert "ref" not in spec["parts"][0]
    assert "ref" not in spec["parts"][2]
    d1 = next(d for d in spec["dimensions"] if d["id"] == "D1")
    d2 = next(d for d in spec["dimensions"] if d["id"] == "D2")
    d3 = next(d for d in spec["dimensions"] if d["id"] == "D3")
    assert "ref" not in d1
    assert "ref" not in d2
    assert d3["ref"] == "notes"

    v2 = apply_user_confirmation_to_reading_spec(
        spec,
        "确认 D3=805",
        {"dimensions": {"D3": {"value": 805.0}}},
        drawing=drawing,
    )
    d3_v2 = next(d for d in v2["dimensions"] if d["id"] == "D3")
    assert d3_v2["source"] == "user_confirmed"
    assert "ref" not in d3_v2


def test_blind_review_excludes_user_supplied_items():
    from app.reading_review import select_key_review_items
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["part_number"]["source"] = "user_supplied"
    raw["part_number"]["ref"] = "notes"
    raw["dimensions"][0]["source"] = "user_supplied"
    raw["dimensions"][0]["ref"] = "notes"
    raw["dimensions"][3]["source"] = "user_supplied"
    raw["dimensions"][3]["ref"] = "attachment:1"

    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = select_key_review_items(spec, max_items=8)
    assert key_items["include_part_number"] is False
    assert key_items["part_number"] is None
    selected_ids = [it["id"] for it in key_items["items"]]
    assert "D1" not in selected_ids
    assert "D4" not in selected_ids
    assert "D2" in selected_ids
    assert "D6" in selected_ids


def test_blind_payload_contains_no_notes_or_attachment_keys():
    from app.reading_review import build_blind_review_payload, sanitize_review_desc, select_key_review_items
    from app.reading_spec import normalize_and_validate_reading_spec

    drawing = _make_drawing(with_vector_boxes=True)
    # Simulate an attachment image accidentally present in drawing.page_images
    drawing.page_images["att-1-p1"] = drawing.page_images["page-1"]
    raw = _valid_raw_spec()
    raw["dimensions"][1]["desc"] = "胶壳长度 user_supplied 48.00mm"
    raw["dimensions"][0]["source"] = "user_supplied"
    raw["dimensions"][0]["ref"] = "notes"
    raw["dimensions"][0]["desc"] = "来自用户描述的法兰总宽 12.5mm SECRET_USER_NOTE"

    spec = normalize_and_validate_reading_spec(raw, drawing)
    key_items = select_key_review_items(spec, max_items=8)
    payload = build_blind_review_payload(drawing, spec, key_items)

    assert "user_supplied" not in sanitize_review_desc("长度 user_supplied 标注")
    assert "SECRET_USER_NOTE" not in payload["user_text"]
    assert "user_supplied" not in payload["user_text"].lower()
    assert all(not k.startswith("att-") for k in payload["page_keys"])
    assert all(not k.startswith("att-") for k in payload["crop_images"])


def test_new_measures_validation_and_missing_part_or_param_errors():
    from app.reading_spec import (
        VALID_MEASURES,
        format_reading_spec_for_modeling,
        normalize_and_validate_reading_spec,
    )

    for m in ("face_offset", "gap", "hole_diameter", "hole_pitch"):
        assert m in VALID_MEASURES

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["parts"].append(
        {
            "part_id": "flange_plate",
            "label": "安装法兰板",
            "role": "plate",
            "expected_solids": 1,
            "source": "drawing",
            "page": 1,
        }
    )
    raw["dimensions"].extend(
        [
            {
                "id": "D_FO",
                "desc": "胶壳与法兰端面距",
                "value": 48.0,
                "tol": 0.5,
                "measure": "face_offset",
                "of": "plug_body",
                "of_face": "+X",
                "to": "flange_plate",
                "to_face": "-x",
                "source": "drawing",
                "page": 1,
                "bbox": [0.21, 0.11, 0.28, 0.15],
            },
            {
                "id": "D_GAP",
                "desc": "胶壳与法兰净间隙",
                "value": 4.5,
                "tol": 0.1,
                "measure": "gap",
                "of": "plug_body",
                "to": "flange_plate",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_HDIA",
                "desc": "安装孔直径",
                "value": 6.0,
                "tol": 0.1,
                "measure": "hole_diameter",
                "of": "flange_plate",
                "axis": "Z",
                "count": 4,
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_HPITCH",
                "desc": "相邻安装孔距",
                "value": 34.0,
                "tol": 0.2,
                "measure": "hole_pitch",
                "of": "flange_plate",
                "axis": "z",
                "mode": "adjacent",
                "direction": "y",
                "source": "drawing",
                "page": 1,
            },
        ]
    )

    spec = normalize_and_validate_reading_spec(raw, drawing)
    by_id = {d["id"]: d for d in spec["dimensions"]}
    assert by_id["D_FO"]["of_face"] == "+x"
    assert by_id["D_FO"]["to_face"] == "-x"
    assert by_id["D_FO"]["bbox_confidence"] == "vector_calibrated"
    assert by_id["D_HDIA"]["axis"] == "z"
    assert by_id["D_HDIA"]["count"] == 4
    assert by_id["D_HPITCH"]["mode"] == "adjacent"
    assert by_id["D_HPITCH"]["direction"] == "y"

    prompt_txt = format_reading_spec_for_modeling(spec)
    assert "of_face=+x" in prompt_txt and "to_face=-x" in prompt_txt
    assert "axis=z" in prompt_txt and "mode=adjacent" in prompt_txt

    def _expect_err(dim_override: dict, match: str):
        bad = _valid_raw_spec()
        bad["dimensions"].append(dim_override)
        with pytest.raises(ValueError, match=match):
            normalize_and_validate_reading_spec(bad, drawing)

    # face_offset error cases
    _expect_err({"id": "E1", "desc": "缺面", "value": 10, "measure": "face_offset", "of": "plug_body", "to": "pins"}, "of_face")
    _expect_err({"id": "E2", "desc": "异轴", "value": 10, "measure": "face_offset", "of": "plug_body", "of_face": "+x", "to": "pins", "to_face": "-y"}, "同一坐标轴")
    _expect_err({"id": "E3", "desc": "缺to", "value": 10, "measure": "face_offset", "of": "plug_body", "of_face": "+x", "to_face": "-x"}, "to")
    _expect_err({"id": "E4", "desc": "未知of", "value": 10, "measure": "face_offset", "of": "ghost_a", "of_face": "+x", "to": "pins", "to_face": "-x"}, "ghost_a")
    _expect_err({"id": "E5", "desc": "未知to", "value": 10, "measure": "face_offset", "of": "plug_body", "of_face": "+x", "to": "ghost_b", "to_face": "-x"}, "ghost_b")
    _expect_err({"id": "E6", "desc": "缺值", "measure": "face_offset", "of": "plug_body", "of_face": "+x", "to": "pins", "to_face": "-x"}, "value")

    # gap error cases
    _expect_err({"id": "G1", "desc": "缺to", "value": 2.0, "measure": "gap", "of": "plug_body"}, "to")
    _expect_err({"id": "G2", "desc": "未知零件", "value": 2.0, "measure": "gap", "of": "plug_body", "to": "ghost_c"}, "ghost_c")
    _expect_err({"id": "G3", "desc": "负间隙", "value": -1.0, "measure": "gap", "of": "plug_body", "to": "pins"}, "value")

    # hole_diameter error cases
    _expect_err({"id": "H1", "desc": "缺axis", "value": 6.0, "measure": "hole_diameter", "of": "plug_body"}, "axis")
    _expect_err({"id": "H2", "desc": "非法count", "value": 6.0, "measure": "hole_diameter", "of": "plug_body", "axis": "z", "count": 0}, "count")
    _expect_err({"id": "H3", "desc": "未知of", "value": 6.0, "measure": "hole_diameter", "of": "ghost_plate", "axis": "z"}, "ghost_plate")

    # hole_pitch error cases
    _expect_err({"id": "P1", "desc": "缺mode", "value": 3.96, "measure": "hole_pitch", "of": "plug_body", "axis": "z"}, "mode")
    _expect_err({"id": "P2", "desc": "非法mode", "value": 3.96, "measure": "hole_pitch", "of": "plug_body", "axis": "z", "mode": "diag"}, "mode")
    _expect_err({"id": "P3", "desc": "同轴dir", "value": 3.96, "measure": "hole_pitch", "of": "plug_body", "axis": "z", "mode": "span", "direction": "z"}, "direction")
    _expect_err({"id": "P4", "desc": "未知of", "value": 3.96, "measure": "hole_pitch", "of": "ghost_plate", "axis": "z", "mode": "adjacent"}, "ghost_plate")


def test_manual_category_normalization_and_keyword_fallback():
    from app.reading_spec import VALID_MANUAL_CATEGORIES, normalize_and_validate_reading_spec

    assert VALID_MANUAL_CATEGORIES == frozenset({"geometry", "wiring", "pcb_reference", "test", "compliance", "revision", "other"})
    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"].extend(
        [
            {"id": "DM_MODEL", "desc": "特殊工艺项", "measure": "manual", "manual_category": "wiring", "page": 1},
            {"id": "DM_GEO", "desc": "PCB侧针尖至安装基面", "value": 3.5, "measure": "manual", "page": 1},
            {"id": "DM_BAD_CAT", "desc": "建议PCB孔径", "value": 1.65, "measure": "manual", "manual_category": "unknown_xyz", "page": 1},
        ]
    )
    raw["technical_notes"] = [
        {"id": "N_REV", "text": "V1.1 日期2025-12-18，核对受控发行版次", "page": 1, "status_hint": "manual_required"},
        {"id": "N_WIR", "text": "P1至P2为1→1、2→2，红黑蓝绿线序", "page": 1, "status_hint": "manual_required"},
        {"id": "N_COM", "text": "成品符合RoHS2.0环保标准，纸箱包装", "page": 1, "status_hint": "manual_required"},
        {"id": "N_TST", "text": "拉力要求1.5KG，中性盐雾12H，耐压1500V", "page": 1, "status_hint": "manual_required"},
        {"id": "N_GEO", "text": "未注尺寸公差按图中IT11表执行", "page": 1, "status_hint": "manual_required"},
        {"id": "N_OTH", "text": "投产前确认客户特殊备注", "page": 1, "status_hint": "manual_required"},
        {"id": "N_MODEL", "text": "模型显式指定合规类", "page": 1, "status_hint": "manual_required", "manual_category": "compliance"},
        {"id": "N_NA", "text": "不适用条目", "page": 1, "status_hint": "not_applicable"},
    ]

    spec = normalize_and_validate_reading_spec(raw, drawing)
    dims = {d["id"]: d for d in spec["dimensions"]}
    assert dims["DM_MODEL"]["manual_category"] == "wiring"
    assert dims["DM_GEO"]["manual_category"] == "geometry"
    assert dims["DM_BAD_CAT"]["manual_category"] == "pcb_reference"

    notes = {n["id"]: n for n in spec["technical_notes"]}
    assert notes["N_REV"]["manual_category"] == "revision"
    assert notes["N_WIR"]["manual_category"] == "wiring"
    assert notes["N_COM"]["manual_category"] == "compliance"
    assert notes["N_TST"]["manual_category"] == "test"
    assert notes["N_GEO"]["manual_category"] == "geometry"
    assert notes["N_OTH"]["manual_category"] == "other"
    assert notes["N_MODEL"]["manual_category"] == "compliance"
    # Status hints must NEVER be mutated to not_applicable for manual items
    assert all(notes[k]["status_hint"] == "manual_required" for k in ("N_REV", "N_WIR", "N_COM", "N_TST", "N_GEO", "N_OTH", "N_MODEL"))
    assert notes["N_NA"]["status_hint"] == "not_applicable"


def test_pcb_reference_classification_positive_and_negative_guards():
    from app.reading_spec import classify_manual_category, normalize_and_validate_reading_spec

    # Positive fallback cases (pure non-entity PCB layout / pad references)
    assert classify_manual_category(None, "推荐PCB孔径，单排5孔", is_dimension=True, value=1.65) == "pcb_reference"
    assert classify_manual_category(None, "信号焊盘宽", is_dimension=True, value=0.23) == "pcb_reference"
    assert classify_manual_category(None, "Recommended layout land pattern pitch", is_dimension=True, value=0.5) == "pcb_reference"
    assert classify_manual_category(None, "印制板布局推荐开孔尺寸", is_dimension=True, value=1.2) == "pcb_reference"
    assert classify_manual_category(None, "固定槽孔宽", is_dimension=True, value=0.5, item_id="pcb_slot_w", of="*") == "pcb_reference"
    assert classify_manual_category(None, "推荐 PCB 布局：孔径 / 节距 / 焊盘宽见图", is_dimension=False) == "pcb_reference"

    # Negative guards: items involving concrete model entity parts MUST NOT be classified as pcb_reference
    assert classify_manual_category(None, "推荐PCB焊盘适配焊脚宽", is_dimension=True, value=0.3, of="pins") == "geometry"
    assert classify_manual_category("pcb_reference", "引脚焊尾插入PCB长度", is_dimension=True, value=2.5, of="pins") == "geometry"
    assert (
        classify_manual_category(
            None,
            "PCB 推荐布局为元件侧俯视，公差 ±0.03 mm。固定焊片按每端一件登记，同端两个焊脚的内部连体情况需核对。",
            "图中提供外视及焊盘布局，端部金属件内部形状需实物核对。",
            is_dimension=False,
            item_id="pcb",
        )
        == "geometry"
    )
    assert (
        classify_manual_category(
            None,
            "线性通差0.0 ±0.35，0.00 ±0.25，0.000 ±0.10 mm。推荐PCB布局未注公差±0.05 mm。",
            is_dimension=False,
            item_id="tol",
        )
        == "geometry"
    )
    assert (
        classify_manual_category(
            None,
            "推荐PCB布局未注公差±0.05 mm。标题栏一般线性公差按一、二、三位小数分别为±0.35、±0.25、±0.10 mm。",
            is_dimension=False,
            item_id="tolerances",
        )
        != "pcb_reference"
    )
    assert (
        classify_manual_category(
            None,
            "Circuit 1 引线指向主视图最右针。PCB 布局从元件侧观察。",
            "检查针序与视向。",
            is_dimension=False,
            item_id="N3",
        )
        == "wiring"
    )
    assert classify_manual_category(None, "壳体定位柱外径与PCB定位孔配合", is_dimension=True, value=0.75) == "geometry"

    # End-to-end normalization preserves explicit pcb_reference and keeps measure='manual'
    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"].extend(
        [
            {"id": "pcb_layout", "desc": "推荐 PCB 布局：孔径 / 节距 / 焊盘宽见图", "measure": "manual", "manual_category": "pcb_reference", "page": 1},
            {"id": "pin_pcb_tail", "desc": "引脚焊尾长（适配PCB）", "value": 2.0, "measure": "manual", "of": "pins", "manual_category": "pcb_reference", "page": 1},
        ]
    )
    spec = normalize_and_validate_reading_spec(raw, drawing)
    dims = {d["id"]: d for d in spec["dimensions"]}
    assert dims["pcb_layout"]["measure"] == "manual"
    assert dims["pcb_layout"]["manual_category"] == "pcb_reference"
    assert dims["pin_pcb_tail"]["measure"] == "manual"
    assert dims["pin_pcb_tail"]["manual_category"] == "geometry"


def test_hole_to_face_and_solid_span_spec_validation():
    from app.reading_spec import (
        VALID_MEASURES,
        format_reading_spec_for_modeling,
        normalize_and_validate_reading_spec,
    )

    assert "hole_to_face" in VALID_MEASURES
    assert "solid_span" in VALID_MEASURES

    drawing = _make_drawing(with_vector_boxes=True)
    raw = _valid_raw_spec()
    raw["dimensions"].extend(
        [
            {
                "id": "D_H2F",
                "desc": "插口孔心到底面高度",
                "value": 4.5,
                "tol": 0.15,
                "measure": "hole_to_face",
                "of": "plug_body",
                "axis": "+X",
                "to": "plug_body",
                "to_face": "-Z",
                "count": 1,
                "source": "drawing",
                "page": 1,
                "bbox": [0.73, 0.29, 0.78, 0.33],
            },
            {
                "id": "D_SPAN",
                "desc": "首末插针中心跨距",
                "value": 13.5,
                "tol": 0.2,
                "measure": "solid_span",
                "of": "pins",
                "direction": "+Y",
                "count": 4,
                "source": "drawing",
                "page": 1,
            },
        ]
    )

    spec = normalize_and_validate_reading_spec(raw, drawing)
    by_id = {d["id"]: d for d in spec["dimensions"]}
    assert by_id["D_H2F"]["axis"] == "+x"
    assert by_id["D_H2F"]["to_face"] == "-z"
    assert by_id["D_H2F"]["select"] == "nearest"
    assert by_id["D_H2F"]["count"] == 1
    assert by_id["D_H2F"]["bbox_confidence"] == "vector_calibrated"
    assert by_id["D_SPAN"]["direction"] == "+y"
    assert by_id["D_SPAN"]["count"] == 4

    prompt_txt = format_reading_spec_for_modeling(spec)
    assert "measure=hole_to_face" in prompt_txt and "to_face=-z" in prompt_txt and "select=nearest" in prompt_txt
    assert "measure=solid_span" in prompt_txt and "direction=+y" in prompt_txt

    def _expect_err(dim_override: dict, match: str):
        bad = _valid_raw_spec()
        bad["dimensions"].append(dim_override)
        with pytest.raises(ValueError, match=match):
            normalize_and_validate_reading_spec(bad, drawing)

    # hole_to_face errors
    _expect_err({"id": "HF1", "desc": "缺axis", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "to": "plug_body", "to_face": "-z"}, "axis")
    _expect_err({"id": "HF2", "desc": "缺to", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "axis": "x", "to_face": "-z"}, "to")
    _expect_err({"id": "HF3", "desc": "缺to_face", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "axis": "x", "to": "plug_body"}, "to_face")
    _expect_err({"id": "HF4", "desc": "平行", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "axis": "+x", "to": "plug_body", "to_face": "-x"}, "平行")
    _expect_err({"id": "HF5", "desc": "非法select", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "axis": "x", "to": "plug_body", "to_face": "-z", "select": "middle"}, "select")
    _expect_err({"id": "HF6", "desc": "非法count", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "axis": "x", "to": "plug_body", "to_face": "-z", "count": 0}, "count")
    _expect_err({"id": "HF7", "desc": "未知of", "value": 4.0, "measure": "hole_to_face", "of": "ghost_a", "axis": "x", "to": "plug_body", "to_face": "-z"}, "ghost_a")
    _expect_err({"id": "HF8", "desc": "未知to", "value": 4.0, "measure": "hole_to_face", "of": "plug_body", "axis": "x", "to": "ghost_b", "to_face": "-z"}, "ghost_b")
    _expect_err({"id": "HF9", "desc": "负值", "value": -1.0, "measure": "hole_to_face", "of": "plug_body", "axis": "x", "to": "plug_body", "to_face": "-z"}, "value")

    # solid_span errors
    _expect_err({"id": "SS1", "desc": "缺dir", "value": 10.0, "measure": "solid_span", "of": "pins"}, "direction")
    _expect_err({"id": "SS2", "desc": "非法dir", "value": 10.0, "measure": "solid_span", "of": "pins", "direction": "xy"}, "direction")
    _expect_err({"id": "SS3", "desc": "非法count", "value": 10.0, "measure": "solid_span", "of": "pins", "direction": "+x", "count": 1}, "count")
    _expect_err({"id": "SS4", "desc": "未知of", "value": 10.0, "measure": "solid_span", "of": "ghost_pins", "direction": "+x"}, "ghost_pins")
    _expect_err({"id": "SS5", "desc": "非正值", "value": 0.0, "measure": "solid_span", "of": "pins", "direction": "+x"}, "value")


def test_part_number_prefix_normalization_positive_and_negative_cases():
    from app.agent_runner import render_acceptance_report
    from app.reading_review import compare_reading_and_review, select_key_review_items
    from app.reading_spec import normalize_and_validate_reading_spec

    def _run_pn_compare(mod_pn: str, rev_pn: str, *, user_hint: str | None = None):
        raw = _valid_raw_spec()
        raw["part_number"] = {"value": mod_pn, "source": "drawing", "page": 1, "bbox": [0.87, 0.87, 0.98, 0.91]}
        raw["dimensions"] = []
        spec = normalize_and_validate_reading_spec(raw, None)
        key_items = select_key_review_items(spec)
        return compare_reading_and_review(
            spec,
            key_items,
            {"part_number": {"status": "ok", "value": rev_pn, "page": 1, "note": "标题栏读数"}, "items": []},
            reviewer_model="deepseek-flash",
            reviewer_family="deepseek",
            user_hint=user_hint,
        )

    # 1. Real case: gb-power-cord (PSB-10/QT3 vs 国标线PSB-10/QT3) -> consistent_normalized, NO conflict!
    res_gb = _run_pn_compare("PSB-10/QT3", "国标线PSB-10/QT3")
    assert res_gb["status"] == "consistent"
    assert res_gb["conflicts"] == []
    assert res_gb["part_number_diff"]["status"] == "consistent_normalized"
    assert "已归一：去除前缀『国标线』" in res_gb["part_number_diff"]["note"]
    assert res_gb["part_number_diff"]["normalization"]["removed_prefix"] == "国标线"

    # Fullwidth / punctuation / spaces around CJK prefix also normalized
    res_fw = _run_pn_compare("PSB-10/QT3", "国标线：ＰＳＢ－１０／ＱＴ３")
    assert res_fw["part_number_diff"]["status"] == "consistent_normalized"
    assert res_fw["conflicts"] == []

    # CJK suffix with parentheses
    res_suf = _run_pn_compare("PSB-10/QT3", "PSB-10/QT3（国标线）")
    assert res_suf["part_number_diff"]["status"] == "consistent_normalized"
    assert res_suf["conflicts"] == []

    # Report explicitly writes out normalization note
    rep = render_acceptance_report(
        part_number="PSB-10/QT3",
        title="国标电源线",
        filename="gb.pdf",
        source_sha256="a" * 64,
        model_name="gpt-6.2-astra",
        validation={"solids": 1, "checks": []},
        step_sha256="b" * 64,
        html_sha256="c" * 64,
        job_sha256="d" * 64,
        usage={"input_tokens": 10, "output_tokens": 5},
        review_diff=res_gb,
        reviewer_model_name="deepseek-flash",
    ).decode("utf-8")
    assert "consistent_normalized" in rep
    assert "已归一：去除前缀『国标线』" in rep

    # 2. Required negative cases: ANY alphanumeric/separator mismatch MUST remain disputed!
    for rev_bad in (
        "PSB-10/QT2",            # digit diff
        "国标线PSB-10/QT",        # missing trailing digit
        "PSB10/QT3",             # missing hyphen
        "A国标线PSB-10/QT3",      # extra ASCII letter in prefix
        "2号国标线PSB-10/QT3",    # extra digit in prefix
        "国标线PSB-10/QT3-A",    # extra suffix code
    ):
        res_bad = _run_pn_compare("PSB-10/QT3", rev_bad)
        assert res_bad["part_number_diff"]["status"] == "disputed", f"Expected disputed for {rev_bad!r}"
        assert res_bad["status"] == "disputed"
        assert len(res_bad["conflicts"]) == 1

    # 3. Existing wildcard template matching and user_specified remain unchanged
    res_tpl = _run_pn_compare("M08A03-01-010", "M08AXX-01-010")
    assert res_tpl["part_number_diff"]["status"] == "consistent"
    assert res_tpl["conflicts"] == []

    res_hint = _run_pn_compare("B200528F0-23211A101", "B200528F0-2XX1XXX01", user_hint="B200528F0-23211A101")
    assert res_hint["part_number_diff"]["status"] == "user_specified"
    assert res_hint["conflicts"] == []


def test_derived_from_not_reviewable_conditions_and_real_b200528f0_fixture():
    from app.agent_runner import render_acceptance_report
    from app.reading_review import (
        build_blind_review_payload,
        compare_reading_and_review,
        select_key_review_items,
    )
    from app.reading_spec import normalize_and_validate_reading_spec

    # Real case fixture: b200528f0 where body_length = 2.00 * N (N=16)
    raw = {
        "part_number": {"value": "B200528F0-23211A101", "source": "user_supplied", "ref": "notes", "page": 1},
        "title": "2.00MM FEMALE HEADER DUAL ROW DIP",
        "unit": "mm",
        "variant_selection": {
            "mode": "auto",
            "selected": "B200528F0-23211A101",
            "candidates": ["B200528F0-23211A101", "B200528F0-22011A101"],
            "basis": "主视图绘双排16位共32针",
        },
        "parts": [
            {"part_id": "housing", "label": "黑色PPS绝缘座", "role": "insulator", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "pins", "label": "车制黄铜外套", "role": "pin", "expected_solids": 32, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {
                "id": "body_length",
                "desc": "壳长＝2.00×每排位数16",
                "value": 32.0,
                "tol": [-0.5, 0.5],
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "housing",
                "source": "drawing",
                "page": 1,
                "bbox": [0.077, 0.152, 0.491, 0.18],
                "derived_from": {"formula": "2.00×N", "inputs": {"N": 16}},
            },
            {
                "id": "body_width",
                "desc": "绝缘座宽度",
                "value": 4.2,
                "tol": [-0.25, 0.25],
                "unit": "mm",
                "measure": "extent",
                "rank": "mid",
                "of": "housing",
                "source": "drawing",
                "page": 1,
                "bbox": [0.525, 0.226, 0.549, 0.307],
            },
        ],
        "technical_notes": [],
    }
    spec = normalize_and_validate_reading_spec(raw, None)
    body_len_dim = next(d for d in spec["dimensions"] if d["id"] == "body_length")
    assert body_len_dim["derived_from"] == {"formula": "2.00×N", "inputs": {"N": 16}}

    # Zero-leak blind payload still runs and does not leak 32.0 or 16
    drawing = _make_drawing(with_vector_boxes=False)
    key_items = select_key_review_items(spec)
    payload = build_blind_review_payload(drawing, spec, key_items)
    assert "32" not in payload["user_text"]

    # Case A (all 3 conditions met): derived_from present + reviewer null + no different concrete value -> not_reviewable, NO conflict!
    review_b200 = {
        "items": [
            {"id": "body_length", "status": "uncertain", "value": None, "present": None, "page": 1, "note": "红框标注为 2.00×No. of Positions±0.50，未给定每排位数"},
            {"id": "body_width", "status": "ok", "value": 4.2, "present": None, "page": 1, "note": "4.20"},
        ]
    }
    diff_nr = compare_reading_and_review(
        spec,
        key_items,
        review_b200,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_nr["status"] == "consistent"
    assert diff_nr["conflicts"] == []
    bl_row = next(r for r in diff_nr["item_diffs"] if r["id"] == "body_length")
    assert bl_row["status"] == "not_reviewable"
    assert bl_row["status"] != "consistent"
    assert "未经二次盲读（公式推算值：2.00×N，N=16）" in bl_row["note"]
    assert "自动选型" in bl_row["note"]
    assert "B200528F0-23211A101" in bl_row["note"]
    # Honest summary count: not_reviewable MUST NOT be counted as consistent
    assert diff_nr["summary"]["consistent"] == 1
    assert diff_nr["summary"]["not_reviewable"] == 1
    assert diff_nr["summary"]["disputed"] == 0

    # Report renders not_reviewable clearly and includes auto variant info
    rep = render_acceptance_report(
        part_number="B200528F0-23211A101",
        title="FEMALE HEADER",
        filename="b200.pdf",
        source_sha256="a" * 64,
        model_name="gpt-6.2-astra",
        validation={"solids": 33, "checks": []},
        step_sha256="b" * 64,
        html_sha256="c" * 64,
        job_sha256="d" * 64,
        usage={"input_tokens": 10, "output_tokens": 5},
        reading_spec=spec,
        review_diff=diff_nr,
        reviewer_model_name="deepseek-flash",
    ).decode("utf-8")
    assert "not_reviewable" in rep
    assert "未经二次盲读（公式推算值：2.00×N，N=16）" in rep
    assert "自动选型" in rep

    # Case B (negative): derived_from present, but reviewer gives a DIFFERENT concrete value -> MUST be disputed!
    review_diff_val = {
        "items": [
            {"id": "body_length", "status": "ok", "value": 28.0, "present": None, "page": 1, "note": "读为 28.0"},
            {"id": "body_width", "status": "ok", "value": 4.2, "present": None, "page": 1, "note": "4.20"},
        ]
    }
    diff_real_conflict = compare_reading_and_review(
        spec,
        key_items,
        review_diff_val,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_real_conflict["status"] == "disputed"
    assert len(diff_real_conflict["conflicts"]) == 1
    assert diff_real_conflict["conflicts"][0]["id"] == "body_length"
    assert next(r for r in diff_real_conflict["item_diffs"] if r["id"] == "body_length")["status"] == "disputed"

    # Case C (negative): derived_from present, reviewer status=uncertain BUT still gave a differing number -> MUST be disputed!
    review_uncertain_val = {
        "items": [
            {"id": "body_length", "status": "uncertain", "value": 24.0, "present": None, "page": 1, "note": "疑似 24"},
            {"id": "body_width", "status": "ok", "value": 4.2, "present": None, "page": 1, "note": "4.20"},
        ]
    }
    diff_uv = compare_reading_and_review(
        spec,
        key_items,
        review_uncertain_val,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_uv["status"] == "disputed"
    assert next(r for r in diff_uv["item_diffs"] if r["id"] == "body_length")["status"] == "disputed"

    # Case D (negative): NO derived_from + reviewer null -> MUST be disputed (real hanging confirmation)!
    review_width_null = {
        "items": [
            {"id": "body_length", "status": "uncertain", "value": None, "present": None, "page": 1, "note": "公式"},
            {"id": "body_width", "status": "uncertain", "value": None, "present": None, "page": 1, "note": "模糊"},
        ]
    }
    diff_wn = compare_reading_and_review(
        spec,
        key_items,
        review_width_null,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
    )
    assert diff_wn["status"] == "disputed"
    assert [c["id"] for c in diff_wn["conflicts"]] == ["body_width"]

    # Case E (negative): reviewer_error -> MUST remain reviewer_error + disputed even with derived_from
    diff_err = compare_reading_and_review(
        spec,
        key_items,
        None,
        reviewer_model="deepseek-flash",
        reviewer_family="deepseek",
        reviewer_error="评审响应解析失败",
    )
    assert diff_err["status"] == "reviewer_error"
    assert all(r["status"] == "disputed" for r in diff_err["item_diffs"])

    # Case F (validation): malformed derived_from raises ValueError
    bad_derived = _valid_raw_spec()
    bad_derived["dimensions"][0]["derived_from"] = {"formula": "", "inputs": {}}
    with pytest.raises(ValueError, match="derived_from"):
        normalize_and_validate_reading_spec(bad_derived, None)










