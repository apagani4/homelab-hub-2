# Architecture

HomeLab Hub 2 has one FastAPI/Uvicorn process. It serves the compiled React application and the JSON API from one origin. SQLite in WAL mode holds inventory, credentials, sessions and the latest observations. Run one worker per database. Runtime assets are bundled in the image so pages require no external requests.

## Persistence and observation

`backend/001.sql` is the first numbered migration. SQLite's `user_version` tracks the schema. The migration runs inside one transaction on a new database. Later releases can apply new numbered migrations in order. The small SQLite-only schema does not need a migration framework.

Each entry records the latest attempt, its current state and when that state started, along with a separate last usable reading and timestamp. Connection failures and invalid responses update the attempt without overwriting the reading. Changing a destination clears the reading for the previous destination. A remote node is unknown until it sends its first report. It becomes stale at the receipt timestamp plus its threshold. That records a missed report and does not infer a power or network outage.

The async scheduler checks due entries with bounded concurrency. Each probe has an overall timeout, HTTP redirects are not followed, and response bodies that must be parsed have a size limit. Entry revisions and a restore generation discard results from probes started against superseded state. AI probes and Docker links only read metadata.

The optional agent pushes JSON with a node-specific bearer token. Push keeps the remote node free of inbound listeners and avoids needing direct hub access to its network. The hub records its own receipt time. The agent reports scope and omits unavailable metrics. The hub container's default collector restricts itself to container-visible disk usage so host-wide values from `/proc` are never mistaken for container metrics.

## Accounts, keys and trust

The sole admin password is hashed with Argon2id. Sessions use random bearer cookies with hashed values in SQLite, expire after 12 hours and require a per-session CSRF header on mutations. The cookie uses HttpOnly and SameSite=Lax, with Secure enabled through configuration. Setup and sign-in use a same-origin JSON guard. Only the initial setup can create the first admin. Deploy on a trusted LAN or behind a trusted HTTPS proxy with restricted access.

The browser generates high-entropy node/API tokens and displays them once on creation. The API accepts their values and stores only SHA-256 digests. Connector bearer tokens are encrypted with Fernet using `/data/instance.key` (mode `0600`) or a valid `HUB_KEY` environment value injected into the process. The key stays with the instance. Encryption reduces leaks via database copies or accidental UI exposure. Anyone controlling the hub process, host root or both the database and key can recover the connector tokens. The administrator controls probe destinations and can reach whatever internal networks the hub can reach. Restrict that network access to match the deployment's trust model.

## Backup and restore

Export uses SQLite's online backup API to snapshot a live WAL database. The snapshot removes credentials and sessions, then vacuums the output to exclude their old pages. Restore stages the upload on the data volume, validates integrity and schema, and uses the SQLite backup API in reverse. The destination update is atomic at the database level, including in WAL mode. Requests use short database connections, so new reads see restored state without restarting the process. In-flight probes from before restore are discarded. The YAML export covers configuration only and can be used as a human-readable reference.
