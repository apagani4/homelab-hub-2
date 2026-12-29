# HomeLab Hub 2

HomeLab Hub 2 is a self-hosted status hub for small homelabs. It tracks local and remote nodes, HTTP and TCP checks, optional Docker container state, and the models listed by OpenAI-compatible endpoints. When an observation fails, the overview keeps the last reading and shows when the failure began. Experimental entries are hidden by default and have their own issue count.

## Install

With Docker Engine and Docker Compose installed, run this from the repository root:

```sh
docker compose up -d
```

Open [http://localhost:8080](http://localhost:8080) on the Docker host. Create the local admin password, name the local node, and optionally add a service and an AI endpoint. Compose publishes the port on host loopback by default. Keep that setting for first-run setup. The first client to create an admin owns the hub. Optional overrides are listed in [.env.example](.env.example).

The hub runs as UID/GID 10001, uses one named volume at `/data`, and listens on container port 8080. The root filesystem is read-only. Backup and restore stage their files on `/data`, which also provides writable temporary storage for Python and SQLite. Targets are reached from the hub process. A hostname must resolve from that process, and a loopback URL inside the container points to the container itself. Associate services with nodes to organize the dashboard. The association does not change where a probe runs.

### Nodes and metrics

The local node registers automatically. The default container reports usage of the underlying filesystem mounted at `/data`. This reading describes the filesystem. Container disk quota is unavailable. Host memory, load and temperatures are unavailable in that deployment. For host memory, disk and one-minute load, run the standard-library agent on the host itself. CPU temperature and GPU metrics are not collected.

Add a remote node under **Infrastructure → Nodes** and create its token. Copy the startup command once. On the reporting machine, run it from a copy of this repository with Python 3.11 or newer. Use a hub address reachable from the reporting machine, preferably HTTPS. Treat the startup command as a secret. For a persistent deployment, inject `HUB_NODE_TOKEN` from protected environment configuration instead of pasting it into shell history. The agent reports every 15 seconds by default. Set the node's stale threshold above the reporting interval. Rotate or revoke the token from the node details. Each node creates outbound requests only.

### Services and AI endpoints

HTTP checks request the configured URL with GET and expect a 2xx response. TCP checks connect to the configured host and port. Probes record redirect responses as HTTP statuses. Keep credentials out of URLs and labels, especially query strings. Config exports include those fields as entered.

For an AI endpoint, enter a base URL ending in `/v1` and an optional bearer token. **Save and test connection** checks `GET /v1/models`. An empty list means the server responded and lists no models. A populated list shows what the server advertises, which can include models loaded on demand. The hub makes no inference requests and cannot verify that a model is loaded in memory or ready to generate. Context length appears only when the server returns a supported field.

### Optional Docker status

Use the included `compose.docker.yaml` override to run a Docker socket proxy on a dedicated private Docker network shared with the hub, leaving the proxy's port unpublished:

```bash
docker compose -f compose.yaml -f compose.docker.yaml up -d
```

On Linux/macOS, you can optionally set `COMPOSE_FILE=compose.yaml:compose.docker.yaml` in `.env` so plain `docker compose` commands include the proxy automatically.

Under **Infrastructure → Containers**, add a container check with its name or ID. Enter a name manually or select **Load from Docker** to browse running and stopped containers on demand. Discovery returns only container ID, name, image, state, status, and whether a check already monitors it. Picking a container fills the form. Select **Save** to add the check. The view and counts cover monitored containers. `compose.docker.yaml` pins the multi-arch proxy image index by digest for reproducible deployments, so `docker compose pull` will not update it automatically; update the digest manually to pull upstream security releases. [Docker Socket Proxy upstream configuration](https://github.com/Tecnativa/docker-socket-proxy#grant-or-revoke-access-to-certain-api-sections)

**Mounting the Docker socket directly gives the mounted process host-root-equivalent access, even with `:ro`.** Give that mount only to the proxy. The proxy's allowed Docker reads can expose sensitive metadata to clients on its network. Keep the network restricted to the two services.

## API and HTTPS

Create a read-only token in **Settings**. Send it as `Authorization: Bearer <token>` to `GET /api/v1/status` or `GET /api/v1/connectors`. Consult `/openapi.json` for the schema. Rotating or revoking the token takes effect immediately.

For a reverse proxy, forward requests at the root of a dedicated hostname, preserve the original `Host`, and set `HUB_SECURE_COOKIE=1` and `HUB_ORIGIN` to the exact public HTTPS origin. Keep the default loopback bind for a reverse proxy on the same host. For a proxy in Docker, connect it to the hub’s Docker network and forward to the hub service on port 8080. If a separate proxy host, a private LAN, or a tailnet needs direct access, set `HUB_BIND` to the required host interface address after setup. Restrict direct access to that interface. Ensure the proxy accepts uploads up to 32 MiB for restore. A private tailnet can also carry browser and agent traffic. Use HTTPS for credentials where the connection is not otherwise protected. Keep the hub and its setup endpoint off untrusted networks.

## Backup, restore, upgrade and removal

- In **Settings**, choose **Export backup** for a consistent SQLite snapshot. It includes the inventory, readings, and admin password hash. **Backups exclude sessions, read-only API tokens, remote node tokens, outbound AI endpoint bearer tokens (including encrypted values), and the instance key.** Keep the file private.
- To restore after data loss, start a fresh hub and create a temporary admin. In **Settings**, choose the backup, review the replacement, and confirm. Sign in with the password from the backup and re-enter AI endpoint bearer tokens and reissue remote node and read-only API tokens. Restore rejects backups containing stored connector credentials, sessions, or token hashes. Restore replaces current state and invalidates sessions. Keep another copy of the backup.
- **Export YAML** creates an export-only configuration reference. Stored credentials and readings are excluded. URLs and labels are exported as entered. To use the YAML on a new hub, recreate the entries in the UI.
- Before upgrading, export a backup. Update the checkout to the intended release and run `docker compose up -d --build`. Use the same Compose project name to keep the volume.
- `docker compose down` removes the containers and leaves the volume intact. After exporting a backup, use `docker compose down -v` only if you intend to delete the hub's persistent data.

## Development

From the repository root:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-test.lock
npm --prefix frontend ci
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
.venv/bin/python -m pytest -q
HUB_DATA=.tmp/data .venv/bin/uvicorn backend.app:create_app --factory --port 8080 --no-access-log
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for the observation model and security assumptions. Licensed under the [Apache License 2.0](LICENSE) (see [NOTICE](NOTICE)).
