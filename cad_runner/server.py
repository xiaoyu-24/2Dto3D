import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cadquery as cq

from sandbox import run_cad_job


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

    def do_GET(self):
        if self.path == "/health":
            self._respond({"ok": True, "cadquery": getattr(cq, "__version__", "unknown")})
        else:
            self._respond({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/build":
            self._respond({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 500_000:
                self._respond({"ok": False, "error": "请求体大小无效"}, 400)
                return
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._respond({"ok": False, "error": "请求体不是有效 JSON"}, 400)
            return
        code = payload.get("code", "")
        timeout = int(payload.get("timeout_seconds") or 90)
        result = run_cad_job(code, timeout_seconds=timeout)
        self._respond(result, 200)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8020), Handler).serve_forever()
