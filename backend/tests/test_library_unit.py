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


def test_l3_extracts_extra_parts_from_part_manifest_and_sanitized_notes_without_dimensions():
    from app.library import HOLDOUT_DRAWING_SHAS, extract_l3_inferred_reference, format_l3_context

    # Real-shape fixture modeled after #16 M08A03-02-010:
    # reading_spec.parts are ALL source="drawing"; PART_MANIFEST has 4 extra internal parts.
    entry_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="M08A03-02-010",
            parts=[
                {"part_id": "metal_shell", "label": "金属外壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "sockets", "label": "插孔端子", "role": "pin", "expected_solids": 3, "source": "drawing", "page": 1},
                {"part_id": "insulator", "label": "绝缘体", "role": "insulator", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "o_ring", "label": "密封圈", "role": "seal", "expected_solids": 1, "source": "drawing", "page": 1},
            ],
            dimensions=[
                {"id": "total_len", "desc": "总长 42.0", "value": 42.0, "tol": 0.5, "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1},
                {"id": "shell_od", "desc": "外径 12.5", "value": 12.5, "tol": 0.2, "measure": "extent", "rank": "min", "of": "metal_shell", "source": "drawing", "page": 1},
            ],
        ),
        None,
    )
    entry_validation = {
        "part_manifest": {
            "metal_shell": {"label": "金属外壳", "role": "metal_shell", "expected_solids": 1},
            "sockets": {"label": "插孔端子", "role": "pin", "expected_solids": 3},
            "insulator": {"label": "绝缘体", "role": "insulator", "expected_solids": 1},
            "o_ring": {"label": "密封圈", "role": "seal", "expected_solids": 1},
            "cable_jacket": {"label": "电缆护套样段 Ø5.6", "role": "cable_jacket", "expected_solids": 1},
            "conductors": {"label": "内部铜线样段", "role": "conductor", "expected_solids": 3},
            "core_sleeves": {"label": "芯线绝缘层", "role": "cable_core", "expected_solids": 3},
            "screws": {"label": "压线螺钉", "role": "fastener", "expected_solids": 3},
        },
        "notes": [
            "图纸未示，按常识补全：插孔深度、端子位置、压线螺钉、密封槽、内部0.20 mm²铜芯及Ø5.6电缆样段为装配示意。",
            "一般线性公差 42.0 ±0.35 mm，非内部件说明。",
        ],
    }

    current_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="M08A03-01-010",
            parts=[
                {"part_id": "metal_shell", "label": "金属外壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "pins", "label": "公针", "role": "pin", "expected_solids": 3, "source": "drawing", "page": 1},
                {"part_id": "insulator", "label": "绝缘座", "role": "insulator", "expected_solids": 1, "source": "drawing", "page": 1},
            ],
            dimensions=[],
        ),
        None,
    )

    l3 = extract_l3_inferred_reference(
        [
            {
                "id": 16,
                "part_number": "M08A03-02-010",
                "status": "active",
                "drawing_sha256": "1" * 64,
                "reading_spec": entry_spec,
                "validation": entry_validation,
                "job_code": "import cadquery as cq\ndef build():\n    return cq.Workplane('XY').box(42.0, 12.5, 12.5)\n",
            }
        ],
        current_spec=current_spec,
    )

    injected_by_id = {p["part_id"]: p for p in l3["injected_parts"]}
    assert set(injected_by_id.keys()) == {"cable_jacket", "conductors", "core_sleeves", "screws"}
    for pid, p in injected_by_id.items():
        assert p["source"] == "inferred"
        assert p["basis"] == "library:16"
        assert p["entry_id"] == 16
        assert p["role"] in ("cable_jacket", "conductor", "cable_core", "fastener")
        assert p["expected_solids"] >= 1

    # Sanitized structural note extracted; non-inferred note excluded
    assert l3.get("inferred_notes")
    note_text = l3["inferred_notes"][0]["text"]
    assert "图纸未示，按常识补全" in note_text
    assert "压线螺钉" in note_text

    ctx = format_l3_context(l3, phase="modeling")
    assert "conductors" in ctx and "cable_jacket" in ctx and "core_sleeves" in ctx and "screws" in ctx
    assert "library:16" in ctx
    assert "图纸未示，按常识补全" in ctx
    # Must NEVER contain drawing parts, drawing dimension values, note dimension values, or code snippets
    for forbidden in ("metal_shell", "sockets", "o_ring", "42.0", "12.5", "0.20", "5.6", "def build", "Workplane"):
        assert forbidden not in ctx, f"leaked {forbidden!r} into L3 context:\n{ctx}"


def test_l3_fallback_ast_extraction_from_job_code_and_excludes_revoked_and_holdout():
    from app.library import HOLDOUT_DRAWING_SHAS, extract_l3_inferred_reference, format_l3_context

    entry_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="E200916077B",
            parts=[
                {"part_id": "housing", "label": "胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            ],
            dimensions=[],
        ),
        None,
    )
    job_code = (
        "import cadquery as cq\n"
        "PART_MANIFEST = {\n"
        "    'housing': {'label': '胶壳', 'role': 'outer_shell', 'expected_solids': 1},\n"
        "    'conductors': {'label': '内部铜芯', 'role': 'conductor', 'expected_solids': 3},\n"
        "}\n"
        "NOTES = [\n"
        "    '图纸未示，按常识补全：铜芯直径0.255 mm与压接结构为示意。',\n"
        "    '其他备注 999 mm',\n"
        "]\n"
        "def build():\n"
        "    return None\n"
    )

    holdout_sha = next(iter(HOLDOUT_DRAWING_SHAS))
    l3 = extract_l3_inferred_reference(
        [
            # Revoked entry MUST be ignored
            {
                "id": 91,
                "part_number": "E200916077A",
                "status": "revoked",
                "drawing_sha256": "2" * 64,
                "reading_spec": entry_spec,
                "job_code": job_code,
            },
            # Holdout entry MUST be ignored
            {
                "id": 92,
                "part_number": "E200916071B",
                "status": "active",
                "drawing_sha256": holdout_sha,
                "reading_spec": entry_spec,
                "job_code": job_code,
            },
            # Valid active entry without validation blob falls back to AST parsing of job_code
            {
                "id": 15,
                "part_number": "E200916077B",
                "status": "active",
                "drawing_sha256": "3" * 64,
                "reading_spec": entry_spec,
                "job_code": job_code,
            },
        ],
        current_spec=None,
    )
    assert [e["id"] for e in l3["entries"]] == [15]
    assert [p["part_id"] for p in l3["injected_parts"]] == ["conductors"]
    assert l3["injected_parts"][0]["basis"] == "library:15"
    ctx = format_l3_context(l3, phase="modeling")
    assert "conductors" in ctx
    assert "0.255" not in ctx
    assert "999" not in ctx
    assert "def build" not in ctx


def test_l3_manifest_extra_part_conflict_with_current_drawing_wins():
    from app.library import extract_l3_inferred_reference

    entry_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="M08A03-02-010",
            parts=[{"part_id": "metal_shell", "label": "金属外壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1}],
            dimensions=[],
        ),
        None,
    )
    entry_val = {
        "part_manifest": {
            "metal_shell": {"label": "金属外壳", "role": "metal_shell", "expected_solids": 1},
            "conductors": {"label": "内部铜芯", "role": "conductor", "expected_solids": 3},
            "screws": {"label": "压线螺钉", "role": "fastener", "expected_solids": 3},
        }
    }
    current_spec = normalize_and_validate_reading_spec(
        _base_spec(
            part_number="M08A04-01-010",
            parts=[
                {"part_id": "metal_shell", "label": "金属外壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "conductors", "label": "图纸明示4芯铜导体", "role": "conductor", "expected_solids": 4, "source": "drawing", "page": 1},
            ],
            dimensions=[],
        ),
        None,
    )
    l3 = extract_l3_inferred_reference(
        [{"id": 16, "part_number": "M08A03-02-010", "status": "active", "reading_spec": entry_spec, "validation": entry_val}],
        current_spec=current_spec,
    )
    assert [p["part_id"] for p in l3["injected_parts"]] == ["screws"]
    assert len(l3["conflicts"]) == 1
    assert l3["conflicts"][0]["part_id"] == "conductors"
    assert l3["conflicts"][0]["resolution"] == "drawing_wins"


def test_inferred_internal_parts_excluded_from_blind_review():
    from app.agent_runner import READING_SYSTEM_PROMPT, SUBMIT_READING_SPEC_TOOL
    from app.reading_review import select_key_review_items

    # 1. Reading prompt & tool schema support inferred internal parts + basis
    assert "source=\"inferred\"" in READING_SYSTEM_PROMPT or "source='inferred'" in READING_SYSTEM_PROMPT
    assert "建模必需" in READING_SYSTEM_PROMPT
    part_props = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]["parts"]["items"]["properties"]
    assert "basis" in part_props

    # 2. Inferred parts and inferred dimensions NEVER enter blind review
    spec = normalize_and_validate_reading_spec(
        _base_spec(
            parts=[
                {"part_id": "metal_shell", "label": "金属外壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
                {"part_id": "conductors", "label": "内部铜芯", "role": "conductor", "expected_solids": 3, "source": "inferred", "basis": "library:16", "page": 1},
                {"part_id": "cable_seal", "label": "线缆密封塞", "role": "seal", "expected_solids": 1, "source": "inferred", "page": 1},
            ],
            dimensions=[
                {"id": "D_DRAW", "desc": "外壳长度", "value": 40.0, "tol": 0.5, "measure": "extent", "rank": "max", "of": "metal_shell", "source": "drawing", "page": 1},
                {"id": "D_INF", "desc": "推断导体数", "value": 3, "tol": 0, "measure": "count", "of": "conductors", "source": "inferred", "page": 1},
            ],
        ),
        None,
    )
    selected = select_key_review_items(spec)
    sel_ids = [it["id"] for it in selected["items"]]
    assert "D_DRAW" in sel_ids
    assert "D_INF" not in sel_ids


def test_l2_diff_detects_rename_on_flg8050_fixture_and_preserves_real_changes():
    from app.library import compute_reading_spec_diff, format_l2_reading_naming_hint

    # Real FLG-8050 old (#233) vs new (#258) specs
    old_spec = normalize_and_validate_reading_spec(
        {
            "part_number": {"value": "FLG-8050", "source": "drawing", "page": 1},
            "title": "法兰安装板",
            "unit": "mm",
            "parts": [{"part_id": "flange_plate", "label": "法兰安装板", "role": "plate", "expected_solids": 1, "source": "drawing", "page": 1}],
            "dimensions": [
                {"id": "length_x", "desc": "板外形 X 向总长", "value": 80.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1, "bbox": [0.115, 0.112, 0.52, 0.157]},
                {"id": "width_y", "desc": "板外形 Y 向总宽", "value": 50.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "mid", "of": "*", "source": "drawing", "page": 1, "bbox": [0.024, 0.206, 0.075, 0.577]},
                {"id": "thickness_z", "desc": "板厚 T", "value": 10.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "min", "of": "*", "source": "drawing", "page": 1, "bbox": [0.922, 0.351, 1.0, 0.43]},
                {"id": "center_bore", "desc": "板几何中心的通孔，沿 Z 贯穿板厚", "value": 24.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 1, "source": "drawing", "page": 1, "bbox": [0.38, 0.28, 0.618, 0.309]},
                {"id": "mount_bores", "desc": "四个安装通孔，沿 Z 贯穿板厚", "value": 6.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 4, "source": "drawing", "page": 1, "bbox": [0.122, 0.676, 0.701, 0.711]},
                {"id": "mount_pitch_x", "desc": "同一行两安装孔中心的 X 向跨距", "value": 64.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "x", "source": "drawing", "page": 1, "bbox": [0.154, 0.612, 0.48, 0.659]},
                {"id": "mount_pitch_y", "desc": "同一列两安装孔中心的 Y 向跨距", "value": 34.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "y", "source": "drawing", "page": 1, "bbox": [0.545, 0.263, 0.67, 0.519]},
                {"id": "solid_qty", "desc": "单一零件，一个实体", "value": 1, "tol": [0.0, 0.0], "measure": "count", "of": "flange_plate", "source": "drawing", "page": 1, "bbox": [0.615, 0.906, 0.832, 0.942]},
            ],
            "technical_notes": [],
        },
        None,
    )
    new_spec = normalize_and_validate_reading_spec(
        {
            "part_number": {"value": "FLG-8050", "source": "drawing", "page": 1},
            "title": "法兰安装板",
            "unit": "mm",
            "parts": [{"part_id": "flange_plate", "label": "法兰安装板", "role": "plate", "expected_solids": 1, "source": "drawing", "page": 1}],
            "dimensions": [
                {"id": "length_x", "desc": "板长 X", "value": 90.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1, "bbox": [0.116, 0.113, 0.519, 0.156]},
                {"id": "width_y", "desc": "板宽 Y", "value": 50.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "mid", "of": "*", "source": "drawing", "page": 1, "bbox": [0.024, 0.206, 0.074, 0.576]},
                {"id": "thickness_z", "desc": "板厚 Z", "value": 10.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "min", "of": "*", "source": "drawing", "page": 1, "bbox": [0.923, 0.351, 1.0, 0.429]},
                {"id": "center_bore", "desc": "板中心沿 Z 贯穿的圆孔", "value": 24.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 1, "source": "drawing", "page": 1, "bbox": [0.38, 0.284, 0.616, 0.31]},
                {"id": "mounting_bores", "desc": "四个对称布置的安装通孔，沿 Z 贯穿", "value": 6.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 4, "source": "drawing", "page": 1, "bbox": [0.123, 0.676, 0.699, 0.709]},
                {"id": "mount_pitch_x", "desc": "安装孔阵列的左右列中心距", "value": 64.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "x", "source": "drawing", "page": 1, "bbox": [0.155, 0.613, 0.479, 0.658]},
                {"id": "mount_pitch_y", "desc": "安装孔阵列的上下行中心距", "value": 34.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "y", "source": "drawing", "page": 1, "bbox": [0.544, 0.264, 0.671, 0.519]},
            ],
            "technical_notes": [],
        },
        None,
    )

    diff = compute_reading_spec_diff(old_spec, new_spec)
    # Only length_x (changed) and solid_qty (removed) remain as real diff items!
    assert {(it["item_id"], it["kind"]) for it in diff["items"]} == {("length_x", "changed"), ("solid_qty", "removed")}
    assert "length_x" in diff["changed_item_ids"]
    assert "mount_bores" not in diff["changed_item_ids"]
    assert "mounting_bores" not in diff["changed_item_ids"]
    # Rename captured cleanly
    assert len(diff["renamed"]) == 1
    assert diff["renamed"][0]["old_id"] == "mount_bores"
    assert diff["renamed"][0]["new_id"] == "mounting_bores"
    assert diff["renamed"][0]["label"] == "改名：mount_bores → mounting_bores"
    assert "改名：mount_bores → mounting_bores" in diff["summary_lines"]

    # Negative: if value differs (6.0 vs 6.5), MUST NOT be treated as a rename
    new_diff_val = normalize_and_validate_reading_spec(
        {
            **new_spec,
            "dimensions": [
                {**d, "value": 6.5} if d["id"] == "mounting_bores" else d
                for d in new_spec["dimensions"]
            ],
        },
        None,
    )
    diff_neg = compute_reading_spec_diff(old_spec, new_diff_val)
    assert diff_neg["renamed"] == []
    assert ("mount_bores", "removed") in {(it["item_id"], it["kind"]) for it in diff_neg["items"]}
    assert ("mounting_bores", "added") in {(it["item_id"], it["kind"]) for it in diff_neg["items"]}

    # L2 reading naming hint includes old dimension IDs ONLY (no old numeric values!)
    hint_txt = format_l2_reading_naming_hint({"id": 5, "part_number": "FLG-8050", "reading_spec": old_spec})
    assert "mount_bores" in hint_txt and "length_x" in hint_txt and "solid_qty" in hint_txt
    for num in ("80.0", "64.0", "34.0", "24.0"):
        assert num not in hint_txt


def test_compute_reading_spec_diff_single_solid_of_equivalence_and_multi_part_negative():
    from app.library import compute_reading_spec_diff
    from app.reading_spec import normalize_and_validate_reading_spec

    # Fixture mirroring Round 2 task #284 (FLG-8050) old vs new specs:
    # single-solid part `flange_plate`; width_y/thickness_z swap '*' <-> 'flange_plate',
    # solid_qty swaps 'flange_plate' <-> '*'; only length_x actually changes (80 -> 90).
    old_spec = normalize_and_validate_reading_spec(
        {
            "part_number": {"value": "FLG-8050", "source": "drawing", "page": 1},
            "title": "法兰安装板",
            "unit": "mm",
            "parts": [{"part_id": "flange_plate", "label": "法兰安装板", "role": "plate", "expected_solids": 1, "source": "drawing", "page": 1}],
            "dimensions": [
                {"id": "length_x", "desc": "板体 X 向总长", "value": 80.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1},
                {"id": "width_y", "desc": "板体 Y 向总宽", "value": 50.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "mid", "of": "*", "source": "drawing", "page": 1},
                {"id": "thickness_z", "desc": "板体 Z 向厚度 T", "value": 10.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "min", "of": "*", "source": "drawing", "page": 1},
                {"id": "center_bore", "desc": "中心通孔", "value": 24.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 1, "source": "drawing", "page": 1},
                {"id": "mount_bores", "desc": "安装孔", "value": 6.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 4, "source": "drawing", "page": 1},
                {"id": "mount_pitch_x", "desc": "安装孔X距", "value": 64.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "x", "source": "drawing", "page": 1},
                {"id": "mount_pitch_y", "desc": "安装孔Y距", "value": 34.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "y", "source": "drawing", "page": 1},
                {"id": "solid_qty", "desc": "整件实体数量", "value": 1.0, "tol": [0.0, 0.0], "measure": "count", "of": "flange_plate", "source": "drawing", "page": 1},
            ],
            "technical_notes": [],
        },
        None,
    )
    new_spec = normalize_and_validate_reading_spec(
        {
            "part_number": {"value": "FLG-8050", "source": "drawing", "page": 1},
            "title": "法兰安装板",
            "unit": "mm",
            "parts": [{"part_id": "flange_plate", "label": "法兰安装板", "role": "plate", "expected_solids": 1, "source": "drawing", "page": 1}],
            "dimensions": [
                {"id": "length_x", "desc": "板体 X 向总长", "value": 90.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "flange_plate", "source": "drawing", "page": 1},
                {"id": "width_y", "desc": "板体 Y 向总宽", "value": 50.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "mid", "of": "flange_plate", "source": "drawing", "page": 1},
                {"id": "thickness_z", "desc": "板体 Z 向厚度 T", "value": 10.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "min", "of": "flange_plate", "source": "drawing", "page": 1},
                {"id": "center_bore", "desc": "中心通孔", "value": 24.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 1, "source": "drawing", "page": 1},
                {"id": "mount_bores", "desc": "安装孔", "value": 6.0, "tol": [0.0, 0.0], "measure": "hole_diameter", "of": "flange_plate", "axis": "z", "count": 4, "source": "drawing", "page": 1},
                {"id": "mount_pitch_x", "desc": "安装孔X距", "value": 64.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "x", "source": "drawing", "page": 1},
                {"id": "mount_pitch_y", "desc": "安装孔Y距", "value": 34.0, "tol": [0.0, 0.0], "measure": "hole_pitch", "of": "flange_plate", "axis": "z", "mode": "span", "direction": "y", "source": "drawing", "page": 1},
                {"id": "solid_qty", "desc": "整件实体数量", "value": 1.0, "tol": [0.0, 0.0], "measure": "count", "of": "*", "source": "drawing", "page": 1},
            ],
            "technical_notes": [],
        },
        None,
    )

    diff = compute_reading_spec_diff(old_spec, new_spec)
    assert [(it["item_id"], it["kind"]) for it in diff["items"]] == [("length_x", "changed")]
    assert diff["changed_item_ids"] == ["length_x"]

    # Raw un-normalized whole alias ('assembly') is also equivalent to '*' and sole part_id
    raw_alias_new = {
        **new_spec,
        "dimensions": [
            {**d, "of": "assembly"} if d["id"] == "width_y" else d
            for d in new_spec["dimensions"]
        ],
    }
    diff_alias = compute_reading_spec_diff(old_spec, raw_alias_new)
    assert [(it["item_id"], it["kind"]) for it in diff_alias["items"]] == [("length_x", "changed")]

    # Negative 1: Multi-part assembly MUST NOT normalize '*' <-> part_id
    multi_old = {
        "part_number": {"value": "CON-2P", "source": "drawing", "page": 1},
        "parts": [
            {"part_id": "housing", "label": "外壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing"},
            {"part_id": "pins", "label": "引脚", "role": "pin", "expected_solids": 4, "source": "drawing"},
        ],
        "dimensions": [
            {"id": "overall_len", "desc": "总长", "value": 20.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1},
        ],
    }
    multi_new = {
        **multi_old,
        "dimensions": [
            {"id": "overall_len", "desc": "总长", "value": 20.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "housing", "source": "drawing", "page": 1},
        ],
    }
    diff_multi = compute_reading_spec_diff(multi_old, multi_new)
    assert [(it["item_id"], it["kind"]) for it in diff_multi["items"]] == [("overall_len", "changed")]

    # Negative 2: Single part with expected_solids > 1 (multi-solid array) MUST NOT normalize '*' <-> part_id
    arr_old = {
        "part_number": {"value": "PIN-ARRAY", "source": "drawing", "page": 1},
        "parts": [
            {"part_id": "pins", "label": "引脚阵列", "role": "pin", "expected_solids": 4, "source": "drawing"},
        ],
        "dimensions": [
            {"id": "span_x", "desc": "总宽", "value": 10.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1},
        ],
    }
    arr_new = {
        **arr_old,
        "dimensions": [
            {"id": "span_x", "desc": "总宽", "value": 10.0, "tol": [0.0, 0.0], "measure": "extent", "rank": "max", "of": "pins", "source": "drawing", "page": 1},
        ],
    }
    diff_arr = compute_reading_spec_diff(arr_old, arr_new)
    assert [(it["item_id"], it["kind"]) for it in diff_arr["items"]] == [("span_x", "changed")]


