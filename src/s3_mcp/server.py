"""s3-mcp entrypoint: settings, wiring, logging and stdio startup.

Configuration comes exclusively from environment variables; a single
boto3 client serves the process. Read tools register at import; write
tools register only after settings are loaded and only when the process
is not read-only, via the single helpers.register_writes() gate.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field

import structlog

from s3_mcp import runtime
from s3_mcp._version import __version__
from s3_mcp.client import Client, create_client

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Settings:
    endpoint_url: str | None
    region: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    path_style: bool
    tls_insecure: bool
    ca_bundle: str | None
    read_only: bool = False
    max_get_bytes: int = runtime.DEFAULT_MAX_GET_BYTES


def env_bool(name: str, env: Mapping[str, str], default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise RuntimeError(f"Invalid boolean for {name}: {raw!r} (use true/false/1/0)")


def _env_int(name: str, raw: str, *, minimum: int) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"Invalid {name}: {raw!r}") from None
    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}: {value!r}")
    return value


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Load and validate settings. The only os.environ reader."""
    env = os.environ if env is None else env
    access_key_id = env.get("AWS_ACCESS_KEY_ID", "").strip()
    secret_access_key = env.get("AWS_SECRET_ACCESS_KEY", "").strip()
    if not access_key_id:
        raise RuntimeError("AWS_ACCESS_KEY_ID is required")
    if not secret_access_key:
        raise RuntimeError("AWS_SECRET_ACCESS_KEY is required")
    endpoint_url = env.get("S3_ENDPOINT_URL", "").strip() or None
    region = env.get("AWS_REGION", "").strip() or "us-east-1"
    ca_bundle = env.get("SSL_CERT_FILE", "").strip() or None
    max_get_bytes_raw = env.get("S3_MAX_GET_BYTES", "").strip()
    max_get_bytes = (
        _env_int("S3_MAX_GET_BYTES", max_get_bytes_raw, minimum=1)
        if max_get_bytes_raw
        else runtime.DEFAULT_MAX_GET_BYTES
    )
    return Settings(
        endpoint_url=endpoint_url,
        region=region,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        path_style=env_bool("S3_PATH_STYLE", env, True),
        tls_insecure=env_bool("S3_TLS_INSECURE", env, False),
        ca_bundle=ca_bundle,
        # D3 (user ruling): S3_READ_ONLY defaults to False (writes
        # default-on, guarded) -- intentionally unlike the dispatch/
        # forgejo secure-by-default siblings. Do not flip this default.
        read_only=env_bool("S3_READ_ONLY", env, False),
        max_get_bytes=max_get_bytes,
    )


def register_helpers(read_only: bool) -> None:
    """Apply runtime flags and register write tools unless read-only.

    Read tools register when s3_mcp.helpers is imported. This function
    is deliberately separate from module import so S3_READ_ONLY takes
    effect before any write tool reaches the MCP registry.
    """
    runtime.set_read_only(read_only)
    if not read_only:
        from s3_mcp import helpers

        helpers.register_writes()


def _configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            runtime._add_correlation_id,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        handlers=[logging.StreamHandler(sys.stderr)],
    )


def main() -> None:
    """Wire the client and run the stdio MCP server."""
    settings = load_settings()
    _configure_logging()
    runtime.set_client(create_client(settings), settings.region)
    runtime.set_max_get_bytes(settings.max_get_bytes)
    register_helpers(settings.read_only)
    runtime.logger.info(
        "server_start",
        read_only=settings.read_only,
        max_get_bytes=settings.max_get_bytes,
        version=__version__,
    )
    runtime.mcp.run(transport="stdio")


# Importing the helper package registers every read tool (and defines the
# write-tool registration functions). It imports runtime, not this
# module, so there is no import cycle.
from s3_mcp import helpers  # noqa: E402,F401

# Backwards-compatible re-exports for tests and integrations written against
# the original single-module layout.
from s3_mcp.client import ClientHandle  # noqa: E402,F401
from s3_mcp.helpers.buckets import do_create_bucket, do_delete_bucket, do_list_buckets  # noqa: E402,F401
from s3_mcp.helpers.objects import (  # noqa: E402,F401
    do_copy_object,
    do_delete_object,
    do_get_object,
    do_list_objects,
    do_presign_get,
    do_presign_put,
    do_put_object,
    do_stat_object,
)
from s3_mcp.runtime import (  # noqa: E402,F401
    READ_ONLY,
    WRITE_DESTRUCTIVE,
    WRITE_SAFE,
    S3McpError,
    get_client,
    mcp,
    require_confirm,
    s3_errors,
    set_client,
)

__all__ = [
    "READ_ONLY",
    "WRITE_DESTRUCTIVE",
    "WRITE_SAFE",
    "__version__",
    "Client",
    "ClientHandle",
    "S3McpError",
    "Settings",
    "create_client",
    "do_copy_object",
    "do_create_bucket",
    "do_delete_bucket",
    "do_delete_object",
    "do_get_object",
    "do_list_buckets",
    "do_list_objects",
    "do_presign_get",
    "do_presign_put",
    "do_put_object",
    "do_stat_object",
    "env_bool",
    "get_client",
    "load_settings",
    "main",
    "mcp",
    "require_confirm",
    "register_helpers",
    "s3_errors",
    "set_client",
]

if __name__ == "__main__":
    main()
