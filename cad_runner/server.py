import base64
import binascii
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import cadquery as cq

from sandbox import run_cad_job
from scripts.internal_audit import audit_step

MAX_AUDIT_BODY_BYTES = 64 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _respond(self, data: dict, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, max_bytes: int) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > max_bytes:
                self._respond({"ok": False, "error": "请求体大小无效"}, 400)
                return None
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._respond({"ok": False, "error": "请求体不是有效 JSON"}, 400)
            return None

    def do_GET(self):
        if self.path == "/health":
            self._respond({"ok": True, "cadquery": getattr(cq, "__version__", "unknown")})
        else:
            self._respond({"error": "not found"}, 404)

    def do_POST(self):
        if self.path == "/build":
            payload = self._read_json(2_000_000)
            if payload is None:
                return
            code = payload.get("code", "")
            timeout = int(payload.get("timeout_seconds") or 90)
            require_part_manifest = bool(payload.get("require_part_manifest", False))
            expected_part_manifest = payload.get("expected_part_manifest")
            if expected_part_manifest is not None and not isinstance(expected_part_manifest, dict):
                self._respond({"ok": False, "error": "expected_part_manifest 必须是字典"}, 400)
                return
            reading_spec = payload.get("reading_spec")
            if reading_spec is not None and not isinstance(reading_spec, dict):
                self._respond({"ok": False, "error": "reading_spec 必须是字典"}, 400)
                return
            verify_mode = str(payload.get("independent_verify_mode") or "shadow").strip()
            if verify_mode not in ("shadow", "gate"):
                self._respond({"ok": False, "error": "independent_verify_mode 仅支持 shadow 或 gate"}, 400)
                return
            result = run_cad_job(
                code,
                timeout_seconds=timeout,
                require_part_manifest=require_part_manifest,
                expected_part_manifest=expected_part_manifest,
                reading_spec=reading_spec,
                independent_verify_mode=verify_mode,
            )
            self._respond(result, 200)
            return

        if self.path == "/audit":
            payload = self._read_json(MAX_AUDIT_BODY_BYTES)
            if payload is None:
                return
            step_b64 = payload.get("step_b64")
            if not isinstance(step_b64, str) or not step_b64.strip():
                self._respond({"ok": False, "error": "缺少有效的 step_b64 字段"}, 400)
                return
            try:
                step_bytes = base64.b64decode(step_b64, validate=True)
            except (binascii.Error, ValueError):
                self._respond({"ok": False, "error": "step_b64 不是有效 Base64 数据"}, 400)
                return
            part_labels = payload.get("part_labels")
            part_manifest = payload.get("part_manifest")
            expected_solids = payload.get("expected_solids")
            with TemporaryDirectory(prefix=".audit-") as tmp:
                step_path = Path(tmp) / "model.step"
                step_path.write_bytes(step_bytes)
                result = audit_step(
                    step_path,
                    part_labels=part_labels if isinstance(part_labels, dict) else None,
                    expected_solids=int(expected_solids) if expected_solids is not None else None,
                    part_manifest=part_manifest if isinstance(part_manifest, dict) else None,
                    materials=payload.get("materials") if isinstance(payload.get("materials"), dict) else None,
                    harness=payload.get("harness") if isinstance(payload.get("harness"), dict) else None,
                    verify_labels=bool(part_labels and payload.get("verify_labels", True)),
                )
            self._respond(result, 200)
            return

        self._respond({"error": "not found"}, 404)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8020), Handler).serve_forever()
