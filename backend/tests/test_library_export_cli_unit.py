import importlib.util
import json
from pathlib import Path

from app.library import HOLDOUT_DRAWING_SHAS


def _load_eval_run():
    run_py = Path(__file__).resolve().parents[2] / "eval" / "run.py"
    spec = importlib.util.spec_from_file_location("eval_run_mod", run_py)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return self

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload):
        self._payload = payload

    def get(self, url, **kwargs):
        assert url == "/api/library/export"
        return _FakeResp(self._payload)


def test_eval_run_library_export_excludes_holdout_and_supports_cases_dir(tmp_path):
    mod = _load_eval_run()

    # Parser accepts library-export + --out and convert + --cases-dir
    parser = mod.build_parser()
    a1 = parser.parse_args(["library-export", "--out", str(tmp_path / "out-cases")])
    assert a1.mode == "library-export"
    assert a1.out == tmp_path / "out-cases"

    a2 = parser.parse_args(["convert", "--cases-dir", str(tmp_path / "out-cases")])
    assert a2.mode == "convert"
    assert a2.cases == tmp_path / "out-cases"

    holdout_sha = next(iter(HOLDOUT_DRAWING_SHAS))
    fake_client = _FakeClient(
        {
            "cases": [
                {
                    "id": "lib-1-holdout",
                    "drawing_sha256": holdout_sha,
                    "filename": "holdout.pdf",
                    "part_numbers": ["0119-0570-001"],
                    "verified_by": "library-approval:admin@2026-12-08",
                    "items": [],
                },
                {
                    "id": "lib-2-0119-0595-001",
                    "drawing_sha256": "b" * 64,
                    "filename": "ok.pdf",
                    "part_numbers": ["0119-0595-001"],
                    "verified_by": "library-approval:alice@2026-12-08",
                    "items": [
                        {"id": "D1", "desc": "总长", "kind": "extent", "parts": ["*"], "rank": "max", "value": 450, "tol": 5, "source": "drawing"}
                    ],
                },
            ]
        }
    )
    out_dir = tmp_path / "exported"
    exported = mod.library_export(fake_client, out_dir)
    assert exported == 1
    files = list(out_dir.glob("*.json"))
    assert [f.name for f in files] == ["lib-2-0119-0595-001.json"]
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["verified_by"] == "library-approval:alice@2026-12-08"
