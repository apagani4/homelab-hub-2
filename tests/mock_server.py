"""Local HTTP fixtures for tests and browser smoke checks."""
import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/slow/v1/models":
            time.sleep(0.35)
        code, result = {
            "/v1/models": (200, {"data": [{"id": "test-model", "context_length": 4096}, {"id": "without-context"}]}),
            "/empty/v1/models": (200, {"data": []}),
            "/auth/v1/models": (401, {}),
            "/error/v1/models": (500, {}),
            "/bad/v1/models": (200, b"broken json"),
            "/shape/v1/models": (200, {"data": {}}),
            "/echo/v1/models": (200, {"data": [{"id": self.headers.get("Authorization", "")}]}),
            "/containers/example/json": (200, {"State": {"Status": "running"}}),
            "/ok": (204, b""),
        }.get(self.path, (404, {}))
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            self.wfile.write(result if isinstance(result, bytes) else json.dumps(result).encode())
        except BrokenPipeError:
            pass

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.serve_forever()
