import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def test_build_drawing_items_from_dynamic_manifest():
    from app.m2_versions import _drawing_items_from_dynamic

    manifest = {
        "pages": [
            {"number": 1, "image_key": "page-1"},
            {"number": 2, "image_key": "page-2"},
        ],
        "images": {
            "page-1": "aa" * 32,
            "page-2": "bb" * 32,
            "zoom-1": "cc" * 32,
            "confirm-1": "dd" * 32,
            "att-1-p1": "ee" * 32,
        },
    }
    items = _drawing_items_from_dynamic(42, manifest)
    assert [i["key"] for i in items] == ["page-1", "page-2", "zoom-1", "confirm-1", "att-1-p1"]
    assert items[0] == {
        "key": "page-1",
        "label": "原图第 1 页",
        "short_label": "P1",
        "kind": "page",
        "url": "/api/tasks/42/dynamic/images/page-1",
    }
    assert items[2]["kind"] == "zoom"
    assert items[2]["short_label"] == "Z1"
    assert items[2]["url"] == "/api/tasks/42/dynamic/images/zoom-1"
    assert items[3]["kind"] == "zoom"
    assert items[4] == {
        "key": "att-1-p1",
        "label": "附件 1 第 1 页",
        "short_label": "附1-P1",
        "kind": "attachment",
        "url": "/api/tasks/42/dynamic/images/att-1-p1",
    }


def test_build_drawing_items_from_legacy_evidence():
    from app.m2_versions import _drawing_items_from_evidence

    evidence = {
        "pages": [{"number": 1, "image_key": "page-1"}],
        "regions": {"title": {"title": "标题栏"}, "section": {"title": "剖面图"}},
        "images": {
            "page-1": "11" * 32,
            "title": "22" * 32,
            "section": "33" * 32,
        },
    }
    items = _drawing_items_from_evidence(9, evidence, "m2")
    assert [i["key"] for i in items] == ["page-1", "title", "section"]
    assert items[0]["kind"] == "page"
    assert items[0]["url"] == "/api/tasks/9/m2/images/page-1"
    assert items[1]["label"] == "标题栏"
    assert items[1]["kind"] == "zoom"
    assert items[2]["url"] == "/api/tasks/9/m2/images/section"


def test_extract_review_summary_and_like_pattern():
    from app.m2_versions import _escape_like_pattern, _extract_review_summary

    assert _extract_review_summary(None, None) is None
    assert _extract_review_summary({"checks": []}, None) is None

    summary = _extract_review_summary(
        {
            "independent_verification": {
                "counts": {
                    "total": 18,
                    "verified_pass": 10,
                    "verified_fail": 1,
                    "manual_required": 5,
                    "unmatched": 1,
                    "not_applicable": 1,
                },
                "auto_pass_rate": 0.9091,
            }
        },
        {
            "status": "disputed",
            "conflicts": [{"id": "d1"}, {"id": "d2"}],
        },
    )
    assert summary == {
        "total": 18,
        "verified_pass": 10,
        "verified_fail": 1,
        "manual_required": 5,
        "unmatched": 1,
        "not_applicable": 1,
        "auto_pass_rate": 0.9091,
        "review_status": "disputed",
        "conflict_count": 2,
    }

    assert _escape_like_pattern("GX-25_4%") == r"%gx-25\_4\%%"
    assert _escape_like_pattern("  M08\\A04  ") == r"%m08\\a04%"
    assert _escape_like_pattern("   ") is None


def test_human_review_summary_keeps_original_counts_and_observations():
    from copy import deepcopy
    from app.item_reviews import review_summary

    iv = {
        "counts": {"total": 6, "manual_required": 2, "unmatched": 1, "verified_fail": 1,
                   "verified_pass": 1, "not_applicable": 1},
        "items": [
            {"id": "a", "status": "manual_required", "manual_category": "pcb_reference"},
            {"id": "b", "status": "manual_required"},
            {"id": "c", "status": "unmatched"},
            {"id": "d", "status": "verified_fail", "shadow": True},
            {"id": "e", "status": "verified_pass", "shadow": True},
            {"id": "f", "status": "not_applicable"},
        ],
        "auto_pass_rate": 0.5, "auto_checked_rate": 0.3333,
    }
    original = deepcopy(iv)
    reviews = {"a": {"decision": "confirmed"}, "b": {"decision": "flagged"},
               "d": {"decision": "confirmed"}, "e": {"decision": "flagged"}}
    assert review_summary(iv, reviews) == {
        "pending": 1, "confirmed": 2, "flagged": 2,
        "manual_pending": 0, "manual_confirmed": 1, "manual_flagged": 1,
    }
    assert iv == original
    assert review_summary({"counts": iv["counts"]}, {})["manual_pending"] == 2
