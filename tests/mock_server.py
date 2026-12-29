"""Local HTTP fixtures for tests and browser smoke checks."""
import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


DOCKER_CONTAINERS = [
    {"Id": "a" * 64, "Names": ["/running-example"], "Image": "example/service:latest",
     "State": "running", "Status": "Up 3 hours", "Env": ["sensitive-env"], "Labels": {"secret": "value"},
     "Mounts": [{"Source": "sensitive-mount"}], "Command": "sensitive-command",
     "Ports": [{"PublicPort": 8080}], "NetworkSettings": {"Networks": {}}},
    {"Id": "b" * 64, "Names": ["/stopped-example"], "Image": "example/service:stable",
     "State": "exited", "Status": "Exited (0)"},
    None,
    {"Id": "not/an/id", "Names": ["/wrong-id"]},
    {"Id": "c" * 64, "Names": ["/bad/name"]},
    {"Id": "d" * 64, "Names": ["/bad-image"], "Image": {"unexpected": True},
     "State": "running", "Status": "Up"},
]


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
            "/containers/json?all=1": (200, DOCKER_CONTAINERS),
            "/empty/containers/json?all=1": (200, []),
            "/unexpected/containers/json?all=1": (201, []),
            "/error/containers/json?all=1": (500, {"message": "sensitive-error"}),
            "/redirect/containers/json?all=1": (302, {}),
            "/malformed/containers/json?all=1": (200, b"not-json"),
            "/containers/example/json": (200, {"State": {"Status": "running"}}),
            "/ok": (204, b""),
        }.get(self.path, (404, {}))
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/containers/json?all=1")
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
