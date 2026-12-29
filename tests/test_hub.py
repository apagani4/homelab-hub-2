import asyncio
import json
import secrets
import socket
import sqlite3
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.probes import probe
from backend.store import Store, observation
from tests.mock_server import Handler

PASSWORD = "synthetic-password-for-testing"


@pytest.fixture
def endpoint():
    with ThreadingHTTPServer(("localhost", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://localhost:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def setup(client):
    response = client.post("/api/setup", json={"password": PASSWORD})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=lax" in response.headers["Set-Cookie"]
    return {"X-CSRF-Token": response.json()["csrf"]}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path, polling=False)) as client:
        yield client


@pytest.mark.parametrize(("path", "state", "reason"), [
    ("", "models_listed", None),
    ("/empty", "no_models", None),
    ("/auth", "auth_failed", "HTTP 401"),
    ("/error", "error", "HTTP 500"),
    ("/slow", "unreachable", "Connection or response timed out"),
    ("/bad", "error", "Invalid JSON"),
    ("/shape", "error", "Expected a model list in data"),
])
def test_connector(endpoint, path, state, reason):
    result, detail, reading = asyncio.run(probe("ai", {"target": endpoint + path + "/v1", "timeout": 0.15}))
    assert result == state
    assert detail.get("reason") == reason
    if state == "models_listed":
        assert reading == {"models": [{"id": "test-model", "context_length": 4096}, {"id": "without-context"}]}
    elif state == "no_models":
        assert reading == {"models": []}
    else:
        assert reading is None


def test_docker_read_only(endpoint):
    config = {"target": "example", "timeout": 1}
    assert asyncio.run(probe("docker", config))[0] == "not_reported"
    state, _, reading = asyncio.run(probe("docker", config, docker_url=endpoint))
    assert state == "ok"
    assert reading == {"container_state": "running"}


def test_observation_transitions(tmp_path):
    store = Store(tmp_path)
    with store.open() as db:
        node = db.execute("SELECT * FROM entries WHERE id='local'").fetchone()
        db.execute("INSERT INTO entries(id,kind,config,revision) VALUES('probe','http',?, 'test')",
                   (json.dumps({"priority": "essential", "name": "Probe"}),))
        service = db.execute("SELECT * FROM entries WHERE id='probe'").fetchone()

    def status(entry_id, now):
        with store.open() as db:
            return observation(db.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone(), now)

    assert status("local", 0)["state"] == "unknown"
    assert status("probe", 0)["state"] == "unknown"
    store.record(node, "ok", {}, {"scope": "container", "disk_used": 0}, now=100)
    assert status("local", 159)["state"] == "ok"
    stale = status("local", 162)
    assert stale["state"] == "stale"
    assert stale["since"] == "1970-01-01T00:02:40+00:00"
    assert stale["last_known_at"] == "1970-01-01T00:01:40+00:00"
    assert stale["age_seconds"] == 62
    assert stale["last_known"] == {"scope": "container", "disk_used": 0}
    assert stale["detail"]["reason"].startswith("No node report")
    store.record(node, "ok", {}, {"scope": "container"}, now=163)
    assert status("local", 163)["state"] == "ok"
    store.record(service, "ok", {}, {"http_status": 204}, now=100)
    store.record(service, "unreachable", {"reason": "Connection refused"}, now=120)
    store.record(service, "unreachable", {"reason": "Connection refused"}, now=130)
    failed = status("probe", 135)
    assert failed["state"] == "unreachable"
    assert failed["since"] == "1970-01-01T00:02:00+00:00"
    assert failed["age_seconds"] == 35
    assert failed["last_known"] == {"http_status": 204}
    assert failed["detail"]["reason"] == "Connection refused"


def test_auth_csrf_and_tokens(client):
    assert client.get("/api/entries").status_code == 401
    assert client.post("/api/setup", json={"password": PASSWORD}, headers={"Origin": "https://other.invalid"}).status_code == 403
    csrf = setup(client)
    assert client.post("/api/setup", json={"password": PASSWORD}).status_code == 409
    node = {"kind": "node", "name": "Remote"}
    assert client.post("/api/entries", json=node).status_code == 403
    assert client.post("/api/entries", json=node, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    entry_id = client.post("/api/entries", json=node, headers=csrf).json()["id"]
    node_token, api_token = secrets.token_hex(32), secrets.token_hex(32)

    def issue(owner, value):
        result = client.put(f"/api/tokens/{owner}", json={"token": value}, headers=csrf)
        assert result.status_code == 204 and not result.content

    issue(entry_id, node_token)
    issue("external", api_token)
    node_auth = {"Authorization": f"Bearer {node_token}"}
    api_auth = {"Authorization": f"Bearer {api_token}"}
    report = {"scope": "host", "load_1m": 0.05}
    assert client.post(f"/api/agent/{entry_id}", json=report, headers=node_auth).status_code == 204
    assert client.post(f"/api/agent/{entry_id}", json=report, headers=api_auth).status_code == 401
    assert client.post("/api/agent/external", json=report, headers=api_auth).status_code == 404
    assert client.get("/api/v1/status").status_code == 401
    assert client.get("/api/v1/status", headers=node_auth).status_code == 401
    status = client.get("/api/v1/status", headers=api_auth)
    assert status.status_code == 200
    assert status.json()[1]["last_known"] == report
    assert client.get("/api/v1/connectors", headers=api_auth).json() == []
    assert client.get("/openapi.json").json()["paths"]["/api/v1/status"]["get"]["security"]
    assert client.delete(f"/api/tokens/{entry_id}", headers=csrf).status_code == 204
    assert client.post(f"/api/agent/{entry_id}", json=report, headers=node_auth).status_code == 401
    issue("external", secrets.token_hex(32))
    assert client.get("/api/v1/status", headers=api_auth).status_code == 401
    assert client.post("/api/logout", headers=csrf).status_code == 204
    assert client.get("/api/entries").status_code == 401
    assert client.post("/api/login", json={"password": "incorrect-password"}).status_code == 401
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200


def test_secret_non_leakage(client, endpoint, tmp_path, caplog):
    csrf = setup(client)
    secret = "synthetic-connector-token"
    value = secrets.token_hex(32)
    result = client.post("/api/entries", headers=csrf, json={
        "kind": "ai", "name": "Model server", "target": endpoint + "/echo/v1", "secret": secret,
    })
    entry_id = result.json()["id"]
    checked = client.post(f"/api/entries/{entry_id}/check", headers=csrf)
    assert checked.json()["last_known"]["models"] == [{"id": "Bearer [redacted]"}]
    assert client.put("/api/tokens/external", headers=csrf, json={"token": value}).status_code == 204
    rejected = client.put("/api/tokens/external", headers=csrf, json={"token": secret})
    assert rejected.status_code == 422
    for output in (result.text, rejected.text, checked.text, caplog.text,
                   client.get("/api/entries").text, client.get("/api/config.yaml").text,
                   client.get("/api/v1/connectors", headers={"Authorization": f"Bearer {value}"}).text):
        assert secret not in output and value not in output
    with sqlite3.connect(tmp_path / "hub.sqlite") as db:
        ciphertext = db.execute("SELECT secret FROM entries WHERE id=?", (entry_id,)).fetchone()[0]
        assert ciphertext and secret not in ciphertext
        assert db.execute("SELECT digest FROM tokens").fetchone()[0] != value
    assert (tmp_path / "instance.key").stat().st_mode & 0o777 == 0o600
    backup = client.get("/api/backup").content
    assert ciphertext.encode() not in backup
    assert value.encode() not in backup


def test_backup_restore(client, tmp_path):
    csrf = setup(client)
    added = client.post("/api/entries", headers=csrf, json={"kind": "node", "name": "Spare node"}).json()
    backup = client.get("/api/backup")
    assert backup.status_code == 200
    assert client.delete(f"/api/entries/{added['id']}", headers=csrf).status_code == 204
    assert client.post("/api/restore", content=b"invalid", headers=csrf).status_code == 422
    assert [entry["id"] for entry in client.get("/api/entries").json()] == ["local"]
    wrong_schema = tmp_path / "wrong.sqlite"
    with sqlite3.connect(wrong_schema) as db:
        db.execute("CREATE TABLE unrelated (id INTEGER)")
        db.execute("PRAGMA user_version=1")
    assert client.post("/api/restore", content=wrong_schema.read_bytes(), headers=csrf).status_code == 422
    assert client.post("/api/restore", content=backup.content, headers=csrf).status_code == 204
    assert client.get("/api/entries").status_code == 401
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
    assert [entry["id"] for entry in client.get("/api/entries").json()] == ["local", added["id"]]
    with sqlite3.connect(tmp_path / "hub.sqlite") as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_restore_into_fresh_instance(client, tmp_path):
    csrf = setup(client)
    client.post("/api/entries", headers=csrf, json={"kind": "node", "name": "Portable node"})
    backup = client.get("/api/backup").content
    with TestClient(create_app(Path(tmp_path) / "fresh", polling=False)) as fresh:
        fresh_csrf = setup(fresh)
        assert fresh.post("/api/restore", headers=fresh_csrf, content=backup).status_code == 204
        assert fresh.post("/api/login", json={"password": PASSWORD}).status_code == 200
        assert fresh.get("/api/entries").json()[1]["name"] == "Portable node"


def test_secure_cookie_at_https_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_SECURE_COOKIE", "1")
    monkeypatch.setenv("HUB_ORIGIN", "https://hub.example.org")
    with TestClient(create_app(tmp_path, polling=False), base_url="https://hub.example.org") as client:
        response = client.post("/api/setup", json={"password": PASSWORD}, headers={"Origin": "https://hub.example.org"})
        assert response.status_code == 200
        assert "; Secure" in response.headers["Set-Cookie"]
        assert client.get("/api/entries").status_code == 200


def test_restore_rejects_malformed_config(client, tmp_path):
    csrf = setup(client)
    path = tmp_path / "altered.sqlite"
    path.write_bytes(client.get("/api/backup").content)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE entries SET config=?", (json.dumps({"priority": "wrong"}),))
    assert client.post("/api/restore", content=path.read_bytes(), headers=csrf).status_code == 422
    assert client.get("/api/entries").json()[0]["name"] == "Local node"


@pytest.mark.parametrize("kind", ["http", "tcp"])
def test_connection_refused_reports_real_cause(kind):
    with socket.socket() as reserved:
        reserved.bind(("localhost", 0))
        port = reserved.getsockname()[1]
        config = {"target": f"http://localhost:{port}" if kind == "http" else "localhost",
                  "port": port, "timeout": 1}
        state, detail, reading = asyncio.run(probe(kind, config))
    assert state == "unreachable"
    assert detail["reason"] == "Connection refused"
    assert "Connection refused" in detail["diagnostic"]
    assert reading is None


def test_non_tcp_ports_and_connector_credentials(client, tmp_path):
    csrf = setup(client)
    connector = {"kind": "ai", "name": "Endpoint", "target": "https://example.org/v1", "port": 443}
    created = client.post("/api/entries", headers=csrf, json={**connector, "secret": "example-token"})
    assert created.status_code == 201
    entry_id = created.json()["id"]
    assert "port" not in created.json()
    with sqlite3.connect(tmp_path / "hub.sqlite") as db:
        raw_config, ciphertext = db.execute("SELECT config,secret FROM entries WHERE id=?", (entry_id,)).fetchone()
        assert "port" not in json.loads(raw_config)
        db.execute("UPDATE entries SET config=json_set(config,'$.port',443) WHERE id=?", (entry_id,))
    assert "port" not in client.get("/api/entries").json()[1]
    assert "port:" not in client.get("/api/config.yaml").text

    edited = client.put(f"/api/entries/{entry_id}", headers=csrf, json={**connector, "name": "Renamed", "interval": 45})
    assert edited.json()["has_token"]
    with sqlite3.connect(tmp_path / "hub.sqlite") as db:
        raw_config, kept_secret = db.execute("SELECT config,secret FROM entries WHERE id=?", (entry_id,)).fetchone()
        assert "port" not in json.loads(raw_config)
        assert kept_secret == ciphertext
    assert not client.put(f"/api/entries/{entry_id}", headers=csrf,
                          json={**connector, "target": "https://example.net/v1"}).json()["has_token"]
    tcp = client.post("/api/entries", headers=csrf, json={
        "kind": "tcp", "name": "TCP", "target": "localhost", "port": 1234,
    })
    assert tcp.json()["port"] == 1234


def test_health_and_docker_capability(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_DOCKER_URL", "http://docker-proxy:2375")
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/healthz").json()["scheduler"] == "running"
        assert client.get("/api/entries").status_code == 401
        setup(client)
        response = client.get("/api/entries")
        assert response.headers["X-Hub-Docker-Configured"] == "true"
        assert "docker-proxy" not in response.text


def test_docker_discovery_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("HUB_DOCKER_URL", raising=False)
    with TestClient(create_app(tmp_path, polling=False)) as client:
        setup(client)
        response = client.get("/api/docker/containers")
        assert response.status_code == 503
        assert response.json() == {"detail": "Docker socket proxy is not configured"}
        assert response.headers["Cache-Control"] == "no-store"


def test_docker_discovery_admin_and_allowlist(endpoint, tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_DOCKER_URL", endpoint)
    with TestClient(create_app(tmp_path, polling=False)) as client:
        assert client.get("/api/docker/containers").status_code == 401
        csrf = setup(client)
        for target in ("running-example", "b" * 12):
            assert client.post("/api/entries", headers=csrf, json={
                "kind": "docker", "name": target, "target": target,
            }).status_code == 201
        token = secrets.token_hex(32)
        assert client.put("/api/tokens/external", headers=csrf, json={"token": token}).status_code == 204
        response = client.get("/api/docker/containers")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == [
            {"id": "a" * 64, "name": "running-example", "image": "example/service:latest",
             "state": "running", "status": "Up 3 hours", "tracked": True},
            {"id": "b" * 64, "name": "stopped-example", "image": "example/service:stable",
             "state": "exited", "status": "Exited (0)", "tracked": True},
        ]
        client.cookies.clear()
        assert client.get("/api/docker/containers", headers={"Authorization": f"Bearer {token}"}).status_code == 401


@pytest.mark.parametrize(("prefix", "message"), [
    ("/error", "Docker socket proxy returned HTTP 500"),
    ("/unexpected", "Docker socket proxy returned HTTP 201"),
    ("/redirect", "Docker socket proxy returned HTTP 302"),
    ("/malformed", "Invalid response from the Docker socket proxy"),
])
def test_docker_discovery_proxy_errors(endpoint, tmp_path, monkeypatch, prefix, message):
    monkeypatch.setenv("HUB_DOCKER_URL", endpoint + prefix)
    with TestClient(create_app(tmp_path, polling=False)) as client:
        setup(client)
        response = client.get("/api/docker/containers")
        assert response.status_code == 502
        assert response.json() == {"detail": message}


def test_docker_discovery_unreachable(tmp_path, monkeypatch):
    with socket.socket() as reserved:
        reserved.bind(("localhost", 0))
        monkeypatch.setenv("HUB_DOCKER_URL", f"http://localhost:{reserved.getsockname()[1]}")
        with TestClient(create_app(tmp_path, polling=False)) as client:
            setup(client)
            response = client.get("/api/docker/containers")
            assert response.status_code == 502
            assert response.json() == {"detail": "Docker socket proxy is unreachable"}


def test_export_with_unusable_temp_dirs(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    unusable = tmp_path / "not-a-directory"
    unusable.touch()
    monkeypatch.setenv("TMPDIR", str(unusable))
    monkeypatch.setenv("SQLITE_TMPDIR", str(unusable))
    with store.open() as db:
        db.execute("INSERT INTO admin VALUES (1,'password-hash')")
        db.execute("INSERT INTO sessions VALUES ('session-digest','csrf-secret',1)")
        db.execute("INSERT INTO tokens VALUES ('external','api-token-digest')")
        db.execute("UPDATE entries SET secret='connector-ciphertext', reading=hex(zeroblob(6000000))")

    statements = []
    connect = sqlite3.connect

    def trace(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", trace)
    backup = store.directory / "export.sqlite"
    backup.touch(mode=0o600)
    store.export(backup)
    assert "PRAGMA temp_store=MEMORY" in statements
    assert any(statement.startswith("VACUUM INTO ") for statement in statements)
    with store.open(backup, immutable=True) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 0
        assert tuple(db.execute("SELECT secret,length(reading) FROM entries").fetchone()) == (None, 12000000)
        assert db.execute("SELECT password FROM admin").fetchone()[0] == "password-hash"
    raw_backup = backup.read_bytes()
    for secret in (b"session-digest", b"csrf-secret", b"api-token-digest", b"connector-ciphertext"):
        assert secret not in raw_backup
    assert sorted(path.name for path in store.directory.iterdir()) == ["export.sqlite", "hub.sqlite", "instance.key"]
