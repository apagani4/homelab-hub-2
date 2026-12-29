import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
import yaml
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.background import BackgroundTask

from .agent import metrics
from .probes import Monitor, docker_container_list
from .store import Store, entry_config, observation

COOKIE = "hub_session"
SESSION_SECONDS = 12 * 3600
PASSWORDS = PasswordHasher()
BEARER = HTTPBearer(auto_error=False)
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def url(value, *, query=True):
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                or parts.fragment or (not query and parts.query) or any(c.isspace() for c in value)):
            raise ValueError
        _ = parts.port
    except ValueError:
        raise ValueError("Use an HTTP(S) URL without embedded credentials or fragments") from None
    return parts


class Password(BaseModel):
    password: str = Field(min_length=12, max_length=256)


class Token(BaseModel):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")


class Entry(BaseModel):
    kind: Literal["node", "http", "tcp", "docker", "ai"]
    name: str = Field(min_length=1, max_length=100)
    priority: Literal["essential", "experimental"] = "essential"
    group: str = Field(default="", max_length=100)
    node: str | None = None
    target: str = Field(default="", max_length=2048)
    port: int = Field(default=443, ge=1, le=65535)
    interval: int = Field(default=30, ge=5, le=86400)
    timeout: float = Field(default=3, ge=0.1, le=30)
    stale_after: int = Field(default=60, ge=15, le=86400)
    open_url: str = Field(default="", max_length=2048)
    secret: str | None = Field(default=None, max_length=4096)

    @model_validator(mode="after")
    def validate_entry(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Name is required")
        if self.open_url:
            url(self.open_url)
        if self.kind in ("http", "ai"):
            parts = url(self.target, query=self.kind == "http")
            if self.kind == "ai" and not parts.path.rstrip("/").endswith("/v1"):
                raise ValueError("Base URL must end in /v1")
        if self.kind == "tcp" and (not self.target or re.search(r"[\s/?#@]", self.target)):
            raise ValueError("Enter a hostname or IP address")
        if self.kind == "docker" and not IDENTIFIER.fullmatch(self.target):
            raise ValueError("Enter a container name or ID")
        if self.secret and (self.kind != "ai" or not self.secret.isascii() or not self.secret.isprintable()):
            raise ValueError("Enter a printable ASCII connector token")
        return self


class Metrics(BaseModel):
    scope: Literal["host", "container"]
    disk_total: int | None = Field(default=None, ge=0, le=2**63 - 1)
    disk_used: int | None = Field(default=None, ge=0, le=2**63 - 1)
    memory_total: int | None = Field(default=None, ge=0, le=2**63 - 1)
    memory_used: int | None = Field(default=None, ge=0, le=2**63 - 1)
    load_1m: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Status(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: Literal["node", "http", "tcp", "docker", "ai"]
    name: str
    priority: Literal["essential", "experimental"]
    state: Literal["unknown", "ok", "stale", "unreachable", "error", "auth_failed",
                   "models_listed", "no_models", "degraded", "not_reported"]
    since: str | None
    attempted_at: str | None
    last_known_at: str | None
    age_seconds: int | None
    detail: dict
    last_known: dict | None


def validate_backup_entry(row):
    config = json.loads(row["config"])
    if not isinstance(config, dict) or config.keys() - (Entry.model_fields.keys() - {"kind", "secret"}):
        raise ValueError("Invalid entry configuration")
    Entry(kind=row["kind"], **config)
    if row["id"] != "local" and not re.fullmatch(r"[a-f0-9]{24}", row["id"]):
        raise ValueError("Invalid entry identifier")
    Status.model_validate(observation(row))


def create_app(directory=None, *, polling=True):
    directory = Path(directory or os.getenv("HUB_DATA", "/data"))
    store = Store(directory)
    container = os.getenv("HUB_CONTAINER") == "1"
    monitor = Monitor(store, lambda: metrics("container" if container else "host", directory if container else "/"))
    secure = os.getenv("HUB_SECURE_COOKIE") == "1"
    attempts = []
    docker_url = os.getenv("HUB_DOCKER_URL")
    task = None

    @asynccontextmanager
    async def lifespan(_app):
        nonlocal task
        task = asyncio.create_task(monitor.run()) if polling else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="HomeLab Hub 2", version="0.1.1", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation(_request, exc):
        return JSONResponse({"detail": " | ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()
        )}, status_code=422)

    def session(request):
        value = request.cookies.get(COOKIE)
        if value:
            with store.open() as db:
                return db.execute("SELECT * FROM sessions WHERE digest=? AND expires>?",
                                  (digest(value), time.time())).fetchone()
        return None

    def admin(request: Request):
        row = session(request)
        if row is None:
            raise HTTPException(401, "Sign in to continue")
        if request.method not in ("GET", "HEAD"):
            if not hmac.compare_digest(row["csrf"].encode(), request.headers.get("X-CSRF-Token", "").encode()):
                raise HTTPException(403, "Invalid CSRF token")
        return row

    def bootstrap(request: Request):
        origin = request.headers.get("origin")
        expected = os.getenv("HUB_ORIGIN") or f"{'https' if secure else request.url.scheme}://{request.headers.get('host')}"
        if (request.headers.get("sec-fetch-site") == "cross-site"
                or (origin and origin != expected)
                or request.headers.get("content-type", "").split(";")[0] != "application/json"):
            raise HTTPException(403, "Use a same-origin JSON request")

    def sign_in(db, response):
        value, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest(value), csrf, time.time() + SESSION_SECONDS))
        response.set_cookie(COOKIE, value, max_age=SESSION_SECONDS, httponly=True, samesite="lax", secure=secure)
        return {"configured": True, "csrf": csrf}

    @app.get("/api/session")
    async def session_status(request: Request):
        with store.open() as db:
            configured = db.execute("SELECT 1 FROM admin").fetchone() is not None
        row = session(request)
        return {"configured": configured, "csrf": row["csrf"] if row else None}

    @app.post("/api/setup", dependencies=[Depends(bootstrap)])
    async def setup(body: Password, response: Response):
        with store.open() as db:
            if db.execute("SELECT 1 FROM admin").fetchone():
                raise HTTPException(409, "Admin is already configured")
            db.execute("INSERT INTO admin VALUES (1,?)", (PASSWORDS.hash(body.password),))
            return sign_in(db, response)

    @app.post("/api/login", dependencies=[Depends(bootstrap)])
    async def login(body: Password, response: Response):
        now = time.monotonic()
        attempts[:] = [attempt for attempt in attempts if now - attempt < 60]
        if len(attempts) >= 10:
            raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.")
        with store.open() as db:
            row = db.execute("SELECT password FROM admin").fetchone()
            try:
                if row and PASSWORDS.verify(row["password"], body.password):
                    attempts.clear()
                    if PASSWORDS.check_needs_rehash(row["password"]):
                        db.execute("UPDATE admin SET password=?", (PASSWORDS.hash(body.password),))
                    return sign_in(db, response)
            except VerificationError:
                pass
        attempts.append(now)
        raise HTTPException(401, "Incorrect password")

    @app.post("/api/logout", status_code=204)
    async def logout(response: Response, row=Depends(admin)):
        with store.open() as db:
            db.execute("DELETE FROM sessions WHERE digest=?", (row["digest"],))
        response.delete_cookie(COOKIE)

    def get_row(db, entry_id):
        row = db.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Entry not found")
        return row

    def list_entries(connectors=False, external=False):
        with store.open() as db:
            rows = db.execute("SELECT * FROM entries ORDER BY rowid").fetchall()
        entries = [observation(row) for row in rows if not connectors or row["kind"] == "ai"]
        if external:
            for entry in entries:
                for key in ("target", "open_url", "has_token"):
                    entry.pop(key, None)
        return entries

    @app.get("/api/entries", dependencies=[Depends(admin)])
    async def entries(response: Response):
        response.headers["X-Hub-Docker-Configured"] = str(bool(docker_url)).lower()
        return list_entries()

    @app.get("/api/docker/containers", dependencies=[Depends(admin)])
    async def docker_containers():
        if not docker_url:
            raise HTTPException(503, "Docker socket proxy is not configured")
        try:
            containers = await docker_container_list(docker_url)
        except (TimeoutError, httpx.TimeoutException):
            raise HTTPException(504, "Docker socket proxy timed out") from None
        except httpx.HTTPStatusError as exc:
            raise HTTPException(502, f"Docker socket proxy returned HTTP {exc.response.status_code}") from None
        except (httpx.NetworkError, OSError):
            raise HTTPException(502, "Docker socket proxy is unreachable") from None
        except (ValueError, RecursionError, httpx.HTTPError, httpx.InvalidURL):
            raise HTTPException(502, "Invalid response from the Docker socket proxy") from None

        with store.open() as db:
            targets = {entry_config(row)["target"] for row in db.execute(
                "SELECT kind,config FROM entries WHERE kind='docker'"
            )}
        result = []
        for container in containers:
            if not isinstance(container, dict):
                continue
            container_id = container.get("Id")
            names = container.get("Names")
            if not isinstance(container_id, str) or not re.fullmatch(r"[a-f0-9]{12,64}", container_id):
                continue
            names = [
                name.removeprefix("/") for name in names if isinstance(name, str)
                and IDENTIFIER.fullmatch(name.removeprefix("/"))
            ] if isinstance(names, list) else []
            image, state, status = (container.get(key) for key in ("Image", "State", "Status"))
            if not names or not all(isinstance(value, str) for value in (image, state, status)):
                continue
            tracked = any(name in targets for name in names) or any(
                container_id.startswith(target) for target in targets if re.fullmatch(r"[a-f0-9]{12,64}", target)
            )
            result.append({"id": container_id, "name": names[0], "image": image,
                           "state": state, "status": status, "tracked": tracked})
        return sorted(result, key=lambda item: item["name"].casefold())

    def save(entry_id, body, editing):
        with store.open() as db:
            previous = get_row(db, entry_id) if editing else None
            if previous and previous["kind"] != body.kind:
                raise HTTPException(422, "Entry kind cannot change")
            if body.node and (body.kind == "node" or get_row(db, body.node)["kind"] != "node"):
                raise HTTPException(422, "Select a valid node")
            excluded = {"kind", "secret"}
            if body.kind != "tcp":
                excluded.add("port")
            config = body.model_dump(exclude=excluded)
            encoded = json.dumps(config)
            secret = previous["secret"] if previous else None
            if secret and body.kind == "ai":
                previous_url, next_url = url(json.loads(previous["config"])["target"]), url(body.target)
                if (previous_url.scheme, previous_url.netloc) != (next_url.scheme, next_url.netloc):
                    secret = None
            if body.secret is not None:
                secret = store.cipher.encrypt(body.secret.encode()).decode() if body.secret else None
            revision = secrets.token_hex(16)
            if previous:
                old = json.loads(previous["config"])
                changed_target = body.kind != "node" and (
                    old["target"] != body.target or (body.kind == "tcp" and old["port"] != body.port)
                )
                db.execute("UPDATE entries SET config=?,secret=?,revision=? WHERE id=?",
                           (encoded, secret, revision, entry_id))
                if changed_target:
                    db.execute("""
                        UPDATE entries SET attempted=NULL,state=NULL,since=NULL,detail=NULL,good_at=NULL,reading=NULL
                        WHERE id=?
                    """, (entry_id,))
            else:
                db.execute("INSERT INTO entries(id,kind,config,secret,revision) VALUES(?,?,?,?,?)",
                           (entry_id, body.kind, encoded, secret, revision))
            return observation(get_row(db, entry_id))

    @app.post("/api/entries", status_code=201, dependencies=[Depends(admin)])
    async def add(body: Entry):
        return save(secrets.token_hex(12), body, False)

    @app.put("/api/entries/{entry_id}", dependencies=[Depends(admin)])
    async def edit(entry_id: str, body: Entry):
        return save(entry_id, body, True)

    @app.delete("/api/entries/{entry_id}", status_code=204, dependencies=[Depends(admin)])
    async def delete(entry_id: str):
        if entry_id == "local":
            raise HTTPException(422, "The local node cannot be removed")
        with store.open() as db:
            get_row(db, entry_id)
            db.execute("DELETE FROM entries WHERE id=?", (entry_id,))
            db.execute("DELETE FROM tokens WHERE owner=?", (entry_id,))
            db.execute("UPDATE entries SET config=json_set(config,'$.node',NULL) WHERE json_extract(config,'$.node')=?",
                       (entry_id,))

    @app.post("/api/entries/{entry_id}/check", dependencies=[Depends(admin)])
    async def check(entry_id: str):
        with store.open() as db:
            row = get_row(db, entry_id)
        if row["kind"] == "node" and entry_id != "local":
            raise HTTPException(422, "Remote nodes report on their own schedule")
        if len(monitor.running) >= 16:
            raise HTTPException(429, "Checks are busy. Try again shortly.")
        await monitor.check(row)
        with store.open() as db:
            return observation(get_row(db, entry_id))

    def verify(db, owner, credentials):
        row = db.execute("SELECT digest FROM tokens WHERE owner=?", (owner,)).fetchone()
        if not row or not credentials or not hmac.compare_digest(row["digest"], digest(credentials.credentials)):
            raise HTTPException(401, "Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})

    @app.get("/api/tokens/{owner}", dependencies=[Depends(admin)])
    async def token_state(owner: str):
        with store.open() as db:
            return {"active": db.execute("SELECT 1 FROM tokens WHERE owner=?", (owner,)).fetchone() is not None}

    @app.put("/api/tokens/{owner}", status_code=204, dependencies=[Depends(admin)])
    async def issue(owner: str, body: Token):
        with store.open() as db:
            if owner != "external" and (owner == "local" or get_row(db, owner)["kind"] != "node"):
                raise HTTPException(422, "Select a remote node")
            db.execute("INSERT OR REPLACE INTO tokens VALUES (?,?)", (owner, digest(body.token)))

    @app.delete("/api/tokens/{owner}", status_code=204, dependencies=[Depends(admin)])
    async def revoke(owner: str):
        with store.open() as db:
            db.execute("DELETE FROM tokens WHERE owner=?", (owner,))

    @app.post("/api/agent/{node}", status_code=204)
    async def report(node: str, body: Metrics, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(BEARER)]):
        if node in ("local", "external"):
            raise HTTPException(404, "Remote node not found")
        with store.open() as db:
            verify(db, node, credentials)
            row = get_row(db, node)
        store.record(row, "ok", {}, body.model_dump(exclude_none=True))

    async def reader(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(BEARER)]):
        with store.open() as db:
            verify(db, "external", credentials)

    @app.get("/api/v1/status", response_model=list[Status], dependencies=[Depends(reader)])
    async def external_status():
        return list_entries(external=True)

    @app.get("/api/v1/connectors", response_model=list[Status], dependencies=[Depends(reader)])
    async def connectors():
        return list_entries(connectors=True, external=True)

    @app.get("/api/config.yaml", dependencies=[Depends(admin)])
    async def config():
        with store.open() as db:
            rows = db.execute("SELECT id,kind,config FROM entries ORDER BY rowid").fetchall()
        return PlainTextResponse(yaml.safe_dump({"version": 1, "entries": [
            {"id": row["id"], "kind": row["kind"], **entry_config(row)} for row in rows
        ]}), media_type="application/yaml", headers={"Content-Disposition": 'attachment; filename="homelab-config.yaml"'})

    def temporary():
        fd, path = tempfile.mkstemp(dir=directory, suffix=".sqlite")
        os.close(fd)
        return Path(path)

    @app.get("/api/backup", dependencies=[Depends(admin)])
    async def backup():
        path = temporary()
        try:
            store.export(path)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return FileResponse(path, filename="homelab-backup.sqlite", media_type="application/vnd.sqlite3",
                            background=BackgroundTask(path.unlink, missing_ok=True))

    @app.post("/api/restore", status_code=204, dependencies=[Depends(admin)])
    async def restore(request: Request, response: Response, row=Depends(admin)):
        path = temporary()
        try:
            size = 0
            with path.open("wb") as file:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > 32 * 1024 * 1024:
                        raise HTTPException(413, "Backup exceeds 32 MiB")
                    file.write(chunk)
            if session(request) is None:
                raise HTTPException(401, "Session expired. Sign in again.")
            try:
                store.restore(path, validate_backup_entry)
            except (sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError, OSError):
                raise HTTPException(422, "Invalid or incompatible HomeLab Hub backup") from None
            response.delete_cookie(COOKIE)
        finally:
            path.unlink(missing_ok=True)

    @app.get("/healthz", include_in_schema=False)
    async def health():
        scheduler = "disabled" if not polling else "running" if task and not task.done() else "stopped"
        return JSONResponse(
            {"status": "ok" if scheduler != "stopped" else "degraded", "scheduler": scheduler},
            status_code=503 if scheduler == "stopped" else 200,
            headers={"Cache-Control": "no-store"},
        )

    static = Path(os.getenv("HUB_STATIC", "frontend/dist"))
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="frontend")
    return app
