# AGENTS.md

## Purpose

A generic MCP server (stdio) for any S3-compatible endpoint (RustFS, MinIO, Cloudflare R2, Backblaze B2, AWS S3): buckets, objects and presigned URLs via boto3. See `README.md`.

## Commands

- Install deps: `uv sync --group dev` (creates `.venv`; Python >= 3.12)
- Tests: `uv run pytest -q` — single test: `uv run pytest tests/test_tools.py -k name`
- Lint: `uv run ruff check .`
- Format: `uv run ruff format .` (check only: `uv run ruff format --check .`)
- Type check: `uv run pyright`
- Build image: `docker build -t s3-mcp:dev .`
- Run server: `uv run python -m s3_mcp` (fails fast with `RuntimeError` unless
  `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` are set)
- Read-only mode: set `S3_READ_ONLY=true` to disable write tools (put_object,
  delete_object, copy_object, create_bucket, delete_bucket, presign_put)
- Committed `pyrightconfig.json` points Pyright at `.venv`: until `uv sync`
  has run, editors show false "Import could not be resolved" errors for
  boto3/mcp/pytest — install deps before trusting diagnostics.
- Dev shell is Windows PowerShell: inline `python -c "..."` breaks on quoting —
  write a temp `.py` file instead.

## Layout / architecture

- Layout mirrors the forgejo-mcp template seams: `src/s3_mcp/server.py`
  (`register_helpers`, `main()` entrypoint wiring only), `settings.py`
  (`Settings`, `load_settings`, the only env reader),
  `runtime.py` (MCP instance, client handle, read-only gate, coded errors),
  `client.py` (typed `Client` protocol + boto3 factory + `ClientHandle`),
  and `helpers/buckets.py` / `helpers/objects.py` (`do_*` helpers + tool
  wrappers), plus `results.py` (TypedDict envelopes), `schema.py`
  (Annotated aliases incl. `Confirm`), and `_version.py` (single version
  source for MCPServer metadata). Read tools register at import; writes
  register only via the single once-guarded `helpers.register_writes()`.
- Entrypoint chain: `python -m s3_mcp` -> `__main__.py` -> `main()` builds ONE
  boto3 client from env, injects it via `runtime.set_client(client, region)`,
  registers writes unless read-only, then `mcp.run(transport="stdio")`.
- Tools are thin wrappers over `do_*` helpers that take the client as first
  arg. New tools must follow this split; tests call helpers directly with a
  MagicMock client and never go through async MCP machinery.
- The client/region live in the `ClientHandle` injected into `runtime`
  (`runtime.set_client(client, region)`); region originates in `Settings`.
  Never build clients at import time, and there is no lazy env auto-create:
  an unwired `get_client()` raises coded `CONFIG_ERROR`.
- The stdlib module is imported as `import base64 as b64` because `put_object`
  has a parameter literally named `base64`.
- **Correlation IDs**: Each tool call gets a 12-char hex correlation ID
  (`uuid.uuid4().hex[:12]`) for request tracing. Included in structured logs.
- **Read-only mode**: Controlled by `S3_READ_ONLY` env var (default
  `false` per decision D3 — writes default-on, guarded by annotations +
  `confirm=true` on deletes; do not flip the default like the siblings).
  When enabled, write tools are not registered at all (hidden from MCP
  clients). `S3_MAX_GET_BYTES` (default 5 MiB) caps `get_object` bodies.
- **Structured logging**: Logs include `correlation_id`, tool name, and
  sanitized arguments (secrets redacted). Output goes to stderr for stdio transport.

## mcp SDK v2 pitfalls (`mcp>=2,<3`)

- Import is `from mcp.server import MCPServer`. `mcp.server.fastmcp.FastMCP`
  was removed in v2 — old tutorials/snippets will not import.
- Pydantic fields are snake_case (`is_error`, `structured_content`,
  `server_info`); the JSON wire stays camelCase via aliases. When inspecting
  annotations use `model_dump(by_alias=True)` (Python attr is
  `read_only_hint`, wire key is `readOnlyHint`).
- Tools return `results.py` TypedDicts, which the SDK publishes as a real
  `outputSchema` and reaches test clients directly as structured content.
  A bare `dict` return would instead arrive wrapped as
  `structured_content == {"result": ...}` with a wrapper-only schema.
- Plain dicts are accepted for `@mcp.tool(annotations={...})`;
  `ToolAnnotations` from `mcp_types` also works.
- Errors: helpers are wrapped in `@s3_errors` (in `runtime.py`), which converts
  ClientError/BotoCoreError/OSError/ValueError into coded `S3McpError`
  (`ToolError` subclass with `.code`: NOT_FOUND/FORBIDDEN/AUTH_FAILED/
  CONFLICT/S3_ERROR/UPSTREAM_ERROR/INVALID_INPUT/READ_ONLY/CONFIG_ERROR/
  INTERNAL_ERROR/CONFIRMATION_REQUIRED). Raise `ValueError` inside helpers for validation failures
  (presign bounds >604800s, bad base64); it maps to INVALID_INPUT. Settings
  errors at startup still fail fast with `RuntimeError`.
- Tool annotations use the four-hint `ToolAnnotations` profiles in
  `runtime.py`: `READ_ONLY` (read, not destructive, idempotent, open
  world), `WRITE_SAFE`, and `WRITE_DESTRUCTIVE` (deletes, which also
  require `confirm=true` via `runtime.require_confirm`).

## Testing rules

- Unit tests must not touch the network — mock the client. Fixtures live in
  the test files (no conftest.py): `test_tools.py` uses `runtime.set_client`.
  Registration-gate tests spawn a fresh interpreter (the MCP registry is a
  process-global singleton; writes can be added but never removed).
- Live checks against a real endpoint are manual only: spawn
  `docker run -i --rm s3-mcp:dev` via `mcp.client.stdio.StdioServerParameters`
  with `-e VAR=...` args. Never hardcode credentials; pass them through env.

## Packaging / release gotchas

- `README.md` is referenced by hatchling AND copied in the Dockerfile builder
  stage — renaming/removing it breaks both builds.
- `uv.lock` is committed; re-run `uv sync` after touching dependencies so it
  updates.
- `.github/workflows/release.yml`: every push to main runs pytest, then builds
  and pushes `ghcr.io/<lowercased repo>:<pyproject version>` plus `:latest`.
  An existing immutable version tag skips the image publish (graceful no-op);
  registry inspect errors still fail closed. Releasing = bump `version` in
  pyproject.toml and push to main. Git tags are NOT used for releases and
  trigger nothing.
- Docker image uses `python:3.12-slim-trixie` (Debian 13) base with uv pinned
  by SHA256 for reproducible builds.
- CI runs on Python 3.12 and 3.13 with lint (ruff), format (ruff), and type
  check (pyright) gates in addition to tests.