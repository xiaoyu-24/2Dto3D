import pytest

from app.reading_spec import normalize_and_validate_reading_spec


def _base_spec(*, part_number="0119-0595-001", parts=None, dimensions=None, variant_selection=None):
    return {
        "part_number": {"value": part_number, "source": "drawing", "page": 1, "bbox": [0.7, 0.8, 0.9, 0.88]},
        "title": "DC 电源控制线",
        "unit": "mm",
        "views": [{"id": "V1", "kind": "main", "broken": False, "page": 1, "bbox": [0.1, 0.1, 0.8, 0.7]}],
        "parts": parts
        or [
            {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "conductors", "label": "内部铜芯", "role": "conductor", "expected_solids": 4, "source": "inferred", "page": 1},
        ],
        "dimensions": dimensions
        or [
            {
                "id": "D1",
                "desc": "总长 450",
                "value": 450.0,
                "tol": 5.0,
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "*",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D2",
                "desc": "胶壳数量",
                "value": 1,
                "tol": 0,
                "unit": "pcs",
                "measure": "count",
                "of": "p1_housing",
                "source": "drawing",
                "page": 1,
            },
        ],
        "technical_notes": [{"id": "N1", "text": "修订版次 V1.2", "page": 1, "status_hint": "manual_required"}],
        **({"variant_selection": variant_selection} if variant_selection else {}),
    }


def test_reading_spec_part_basis_validation_and_passthrough():
    raw = _base_spec(
        parts=[
            {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {
                "part_id": "conductors",
                "label": "内部铜芯",
                "role": "conductor",
                "expected_solids": 4,
                "source": "inferred",
                "basis": "library:42",
                "page": 1,
            },
        ]
    )
    spec = normalize_and_validate_reading_spec(raw, None)
    cond = next(p for p in spec["parts"] if p["part_id"] == "conductors")
    assert cond["source"] == "inferred"
    assert cond.get("basis") == "library:42"

    # Drawing part with basis ignored or rejected? Non-inferred basis should not leak invalid format
    bad_raw = _base_spec(
        parts=[
            {
                "part_id": "conductors",
                "label": "内部铜芯",
                "role": "conductor",
                "expected_solids": 4,
                "source": "inferred",
                "basis": "invalid-basis-format",
                "page": 1,
            },
        ],
        dimensions=[],
    )
    with pytest.raises(ValueError, match="basis"):
        normalize_and_validate_reading_spec(bad_raw, None)


def test_library_part_number_wildcard_and_holdout_validation():
    from app.library import (
        HOLDOUT_DRAWING_SHAS,
        has_wildcard_part_number,
        is_holdout_drawing_sha,
        validate_concrete_part_number,
    )

    assert len(HOLDOUT_DRAWING_SHAS) == 5
    # All 5 holdout SHAs are blocked
    for sha in HOLDOUT_DRAWING_SHAS:
        assert is_holdout_drawing_sha(sha) is True
        assert is_holdout_drawing_sha(bytes.fromhex(sha)) is True
    assert is_holdout_drawing_sha("0" * 64) is False

    # Wildcard templates are rejected
    for wildcard in ("WLU3F0-181XXX190", "M08AXX-01-010", "WLDCF9-03X110059", "ABC-*", "M08-X-01", ""):
        assert has_wildcard_part_number(wildcard) is True or not wildcard
        with pytest.raises(ValueError):
            validate_concrete_part_number(wildcard)

    # Real concrete part numbers are accepted (including those containing normal letters)
    for concrete in ("0119-0595-001", "WLDCF9-031110059", "M08A03-02-010", "B200528F0-23211A101", "MAX-100"):
        assert has_wildcard_part_number(concrete) is False
        assert validate_concrete_part_number(concrete) == concrete


def test_pipeline_signature_compatibility():
    from app.library import DEFAULT_PIPELINE_SIGNATURE, is_pipeline_signature_compatible

    assert is_pipeline_signature_compatible(DEFAULT_PIPELINE_SIGNATURE, DEFAULT_PIPELINE_SIGNATURE) is True
    assert is_pipeline_signature_compatible("d2d-v1.0", "d2d-v1.2") is True
    assert is_pipeline_signature_compatible("d2d-v1.0", "d2d-v2.0") is False
    assert is_pipeline_signature_compatible("legacy-v0", "d2d-v1.0") is False
    assert is_pipeline_signature_compatible("", "d2d-v1.0") is False
    assert is_pipeline_signature_compatible(None, "d2d-v1.0") is False


def test_series_key_derivation_priority():
    from app.library import derive_series_key

    rules = [
        {"id": 1, "pattern": r"^WLDCF9-03\d+", "series_key": "WLDCF9-03-RULE"},
        {"id": 2, "pattern": r"^M08A\d+", "series_key": "M08A-RULE"},
    ]

    # 1. Series template on drawing takes precedence over admin regex rules
    spec_with_template = _base_spec(part_number="WLDCF9-031110059")
    spec_with_template["part_number"]["matched_text"] = "WLDCF9-03X110059"
    assert derive_series_key("WLDCF9-031110059", reading_spec=spec_with_template, rules=rules) == "WLDCF9-03X110059"

    # Also detects template from review_diff reviewer_value
    spec_plain = _base_spec(part_number="WLU3F0-1811G1190")
    rdiff = {"part_number_diff": {"modeling_value": "WLU3F0-1811G1190", "reviewer_value": "wlu3f0-181xxx190"}}
    assert derive_series_key("WLU3F0-1811G1190", reading_spec=spec_plain, review_diff=rdiff, rules=rules) == "WLU3F0-181XXX190"

    # 2. Falls back to admin regex rules when no series template
    assert derive_series_key("WLDCF9-031110059", reading_spec=_base_spec(part_number="WLDCF9-031110059"), rules=rules) == "WLDCF9-03-RULE"
    assert derive_series_key("M08A03-02-010", rules=rules) == "M08A-RULE"

    # 3. Returns None when neither matches
    assert derive_series_key("0119-0595-001", rules=rules) is None


def test_compute_reading_spec_diff_for_l2_and_corrections():
    from app.library import compute_reading_spec_diff

    old_spec = normalize_and_validate_reading_spec(_base_spec(), None)
    new_raw = _base_spec(
        dimensions=[
            {
                "id": "D1",
                "desc": "总长 480",
                "value": 480.0,
                "tol": 5.0,
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "*",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D2",
                "desc": "胶壳数量",
                "value": 1,
                "tol": 0,
                "unit": "pcs",
                "measure": "count",
                "of": "p1_housing",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D3",
                "desc": "新增外径",
                "value": 6.5,
                "tol": 0.2,
                "unit": "mm",
                "measure": "extent",
                "rank": "min",
                "of": "p1_housing",
                "source": "drawing",
                "page": 1,
            },
        ]
    )
    new_spec = normalize_and_validate_reading_spec(new_raw, None)
    diff = compute_reading_spec_diff(old_spec, new_spec)

    assert "D1" in diff["changed_item_ids"]
    assert "D3" in diff["changed_item_ids"]
    assert "D2" not in diff["changed_item_ids"]
    d1_entry = next(it for it in diff["items"] if it["item_id"] == "D1")
    assert d1_entry["kind"] == "changed"
    assert d1_entry["before"]["value"] == 450.0
    assert d1_entry["after"]["value"] == 480.0
    assert any("450" in line and "480" in line for line in diff["summary_lines"])


def test_l3_reference_only_injects_inferred_parts_and_resolves_conflicts():
    from app.library import extract_l3_inferred_reference, format_l3_context

    entry_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="WLDCF9-031110059",
            parts=[
                {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "conductors", "label": "内部铜芯", "role": "conductor", "expected_solids": 4, "source": "inferred", "page": 1},
                {"part_id": "inner_insulator", "label": "内部绝缘芯", "role": "insulator", "expected_solids": 1, "source": "inferred", "page": 1},
            ],
            dimensions=[
                {
                    "id": "D1",
                    "desc": "旧型号总长 999",
                    "value": 999.0,
                    "tol": 5.0,
                    "unit": "mm",
                    "measure": "extent",
                    "rank": "max",
                    "of": "*",
                    "source": "drawing",
                    "page": 1,
                }
            ],
        ),
        None,
    )
    # Current drawing explicitly states conductors = 6 (drawing fact!) -> conflicts with library's 4!
    current_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="WLDCF9-031110060",
            parts=[
                {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "conductors", "label": "图纸明示 6 根铜芯", "role": "conductor", "expected_solids": 6, "source": "drawing", "page": 1},
            ],
            dimensions=[],
        ),
        None,
    )

    l3 = extract_l3_inferred_reference(
        [{"id": 15, "part_number": "WLDCF9-031110059", "reading_spec": entry_spec}],
        current_spec=current_spec,
    )
    # Drawing-annotated part p1_housing and dimension value 999 must NEVER be injected
    injected_ids = [p["part_id"] for p in l3["injected_parts"]]
    assert injected_ids == ["inner_insulator"]
    assert l3["injected_parts"][0]["source"] == "inferred"
    assert l3["injected_parts"][0]["basis"] == "library:15"

    # Conflict on conductors must be recorded and drawing wins
    assert len(l3["conflicts"]) == 1
    assert l3["conflicts"][0]["part_id"] == "conductors"
    assert l3["conflicts"][0]["entry_id"] == 15

    ctx = format_l3_context(l3)
    assert "inner_insulator" in ctx
    assert "library:15" in ctx
    assert "999" not in ctx
    assert "p1_housing" not in ctx


def test_library_eval_export_filters_holdout_and_keeps_only_consistent_and_confirmed():
    from app.library import HOLDOUT_DRAWING_SHAS, build_library_eval_case

    spec = normalize_and_validate_reading_spec(
        _base_spec(
            dimensions=[
                {"id": "D1", "desc": "总长", "value": 450.0, "tol": 5.0, "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1},
                {"id": "D2", "desc": "分歧项", "value": 12.0, "tol": 0.5, "measure": "extent", "rank": "min", "of": "p1_housing", "source": "drawing", "page": 1},
                {"id": "D3", "desc": "人工确认项", "value": 24.0, "tol": 0.5, "measure": "extent", "rank": "mid", "of": "p1_housing", "source": "user_confirmed", "page": 1},
                {"id": "D4", "desc": "用户补充项", "value": 8.0, "tol": 0.2, "measure": "extent", "rank": "min", "of": "p1_housing", "source": "user_supplied", "ref": "notes", "page": 1},
                {"id": "D5", "desc": "模型推断项", "value": 3.0, "tol": 0.2, "measure": "extent", "rank": "min", "of": "conductors", "source": "inferred", "page": 1},
                {"id": "D6", "desc": "人工目视项", "value": None, "tol": 0, "measure": "manual", "of": None, "source": "drawing", "page": 1},
            ]
        ),
        None,
    )
    review_diff = {
        "status": "disputed",
        "item_diffs": [
            {"id": "D1", "status": "consistent", "modeling_value": 450.0, "reviewer_value": 450.0},
            {"id": "D2", "status": "disputed", "modeling_value": 12.0, "reviewer_value": 15.0},
        ],
    }

    # Holdout entry MUST be excluded (returns None)
    holdout_sha = next(iter(HOLDOUT_DRAWING_SHAS))
    assert (
        build_library_eval_case(
            {"id": 1, "part_number": "0119-0570-001", "drawing_sha256": holdout_sha, "status": "active", "approved_at": "2026-12-08T01:02:03Z"},
            spec,
            review_diff,
            filename="holdout.pdf",
            approver_login="alice",
        )
        is None
    )

    # Active non-holdout entry exports ONLY D1 (drawing + blind consistent) and D3 (user_confirmed)
    exported = build_library_eval_case(
        {"id": 2, "part_number": "0119-0595-001", "drawing_sha256": "a" * 64, "status": "active", "approved_at": "2026-12-08T01:02:03Z"},
        spec,
        review_diff,
        filename="dc-cable.pdf",
        approver_login="alice",
    )
    assert exported is not None
    assert exported["verified_by"] == "library-approval:alice@2026-12-08"
    assert [it["id"] for it in exported["items"]] == ["D1", "D3"]
    assert exported["items"][0]["source"] == "drawing"
    assert exported["items"][0]["origin_source"] == "drawing"
    assert exported["items"][1]["source"] == "drawing"
    assert exported["items"][1]["origin_source"] == "user_confirmed"
