import asyncio
import json
import os
import socket
import ssl
import time
from urllib.parse import quote

import httpx
from cryptography.fernet import InvalidToken


async def docker_container_list(docker_url):
    target = f"{docker_url.rstrip('/')}/containers/json"
    async with asyncio.timeout(5), httpx.AsyncClient(trust_env=False) as client:
        async with client.stream("GET", target, params={"all": "1"}) as response:
            if response.status_code != 200:
                raise httpx.HTTPStatusError("Unexpected Docker proxy status", request=response.request, response=response)
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                body.extend(chunk)
                if len(body) > 2 * 1024 * 1024:
                    raise ValueError("Docker container list exceeds 2 MiB")
    containers = json.loads(body)
    if not isinstance(containers, list):
        raise ValueError("Expected a Docker container list")
    return containers


async def probe(kind, config, secret=None, docker_url=None):
    start = time.monotonic()
    detail = {}
    reading = None
    state = "unreachable"
    try:
        async with asyncio.timeout(config["timeout"]):
            if kind == "tcp":
                _, writer = await asyncio.open_connection(config["target"], config["port"], all_errors=True)
                writer.close()
                await writer.wait_closed()
                state, reading = "ok", {"result": "TCP connection accepted"}
            elif kind == "docker" and not docker_url:
                state, detail["reason"] = "not_reported", "Docker socket proxy is not configured"
            else:
                target = config["target"]
                if kind == "ai":
                    target = target.rstrip("/") + "/models"
                elif kind == "docker":
                    target = f"{docker_url.rstrip('/')}/containers/{quote(target, safe='')}/json"
                headers = {"Authorization": f"Bearer {secret}"} if secret else {}
                async with httpx.AsyncClient(trust_env=False) as client:
                    async with client.stream("GET", target, headers=headers) as response:
                        code = response.status_code
                        detail["http_status"] = code
                        if not 200 <= code < 300:
                            state = "auth_failed" if code in (401, 403) else "error"
                            detail["reason"] = f"HTTP {code}"
                        elif kind == "http":
                            state, reading = "ok", {"http_status": code}
                        else:
                            body = bytearray()
                            async for chunk in response.aiter_bytes(chunk_size=16384):
                                body.extend(chunk)
                                if len(body) > 1024 * 1024:
                                    raise ValueError("Response exceeds 1 MiB")
                            try:
                                data = json.loads(body)
                            except (ValueError, RecursionError):
                                raise ValueError("Invalid JSON") from None
                            state, reading = parse_reading(kind, data, secret)
    except (TimeoutError, httpx.TimeoutException):
        detail["reason"] = "Connection or response timed out"
    except (httpx.NetworkError, OSError, ExceptionGroup) as exc:
        detail.update(network_failure(exc))
    except (ValueError, httpx.HTTPError, httpx.InvalidURL) as exc:
        state = "error"
        detail["reason"] = str(exc) if type(exc) is ValueError else "Invalid HTTP response or URL"
    detail["latency_ms"] = round((time.monotonic() - start) * 1000)
    return state, detail, reading


def network_failure(exc):
    pending = [exc]
    visited = set()
    reasons, diagnostics = [], []
    while pending:
        cause = pending.pop()
        if cause in visited:
            continue
        visited.add(cause)
        pending.extend(item for item in (cause.__context__, cause.__cause__) if item is not None)
        if isinstance(cause, BaseExceptionGroup):
            pending.extend(cause.exceptions)
        elif isinstance(cause, ssl.SSLError):
            reasons.append(f"TLS error: {cause.reason or 'handshake failed'}")
            if isinstance(cause, ssl.SSLCertVerificationError):
                diagnostics.append(cause.verify_message)
        elif isinstance(cause, socket.gaierror):
            reasons.append("DNS lookup failed")
            diagnostics.append(cause.strerror)
        elif isinstance(cause, OSError) and cause.errno:
            reasons.append("Connection refused" if isinstance(cause, ConnectionRefusedError) else os.strerror(cause.errno))
            diagnostics.append(f"OS error {cause.errno}: {os.strerror(cause.errno)}")
    detail = {"reason": " / ".join(dict.fromkeys(reasons)) or "Network connection failed"}
    if diagnostics:
        detail["diagnostic"] = " / ".join(dict.fromkeys(diagnostics))
    return detail


def parse_reading(kind, data, secret):
    if kind == "ai":
        models = data.get("data") if isinstance(data, dict) else None
        if not isinstance(models, list):
            raise ValueError("Expected a model list in data")
        listed = []
        for model in models:
            if not isinstance(model, dict) or not isinstance(model.get("id"), str) or not model["id"].strip():
                raise ValueError("Invalid model entry")
            name = model["id"]
            entry = {"id": name.replace(secret, "[redacted]") if secret else name}
            for field in ("context_length", "max_context_length", "context_window"):
                length = model.get(field)
                if type(length) is int and length > 0:
                    entry["context_length"] = length
                    break
            listed.append(entry)
        return ("models_listed" if listed else "no_models"), {"models": listed}
    status = data.get("State") if isinstance(data, dict) else None
    allowed = {"created", "running", "paused", "restarting", "removing", "exited", "dead"}
    if not isinstance(status, dict) or not isinstance(status.get("Status"), str) or status["Status"] not in allowed:
        raise ValueError("Docker container state was not reported")
    health = status.get("Health")
    health = health.get("Status") if isinstance(health, dict) else None
    reading = {"container_state": status["Status"]}
    if health in ("starting", "healthy", "unhealthy"):
        reading["health"] = health
    return ("ok" if status["Status"] == "running" and health in (None, "healthy") else "degraded"), reading


class Monitor:
    def __init__(self, store, local_metrics):
        self.store = store
        self.local_metrics = local_metrics
        self.running = set()

    async def check(self, row, generation=None):
        generation = self.store.generation if generation is None else generation
        if generation != self.store.generation:
            return
        key = row["id"], row["revision"], generation
        if key in self.running:
            return
        self.running.add(key)
        try:
            if row["id"] == "local":
                result = ("ok", {}, self.local_metrics())
            else:
                try:
                    secret = self.store.cipher.decrypt(row["secret"].encode()).decode() if row["secret"] else None
                except InvalidToken:
                    result = ("error", {"reason": "Connector credential cannot be decrypted"}, None)
                else:
                    result = await probe(row["kind"], json.loads(row["config"]), secret, os.getenv("HUB_DOCKER_URL"))
            if key[2] == self.store.generation:
                self.store.record(row, *result)
        finally:
            self.running.remove(key)

    async def run(self):
        async with asyncio.TaskGroup() as group:
            while True:
                generation = self.store.generation
                with self.store.open() as db:
                    rows = db.execute("SELECT * FROM entries WHERE kind!='node' OR id='local'").fetchall()
                for row in rows:
                    interval = json.loads(row["config"]).get("interval", 15)
                    if row["attempted"] is None or time.time() - row["attempted"] >= interval:
                        if len(self.running) >= 16:
                            break
                        group.create_task(self.check(row, generation))
                        await asyncio.sleep(0)
                await asyncio.sleep(1)
