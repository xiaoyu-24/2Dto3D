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
