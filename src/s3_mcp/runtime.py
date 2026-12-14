"""Shared runtime state for s3-mcp.

Leaf module for tool helpers: owns the single MCP server instance, the
injected S3 client handle, the per-call correlation ID, the tool
annotations, the read-only gate, and coded error mapping. Keeping it
separate from ``server.py`` avoids the import cycle between the
entrypoint and the helper modules (mirrors forgejo-mcp ``runtime.py``).
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from typing import Any

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from s3_mcp._version import __version__
from s3_mcp.client import Client, ClientHandle

_NAME = "s3-mcp"
DEFAULT_MAX_GET_BYTES = 5 * 1024 * 1024

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)
WRITE_SAFE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
WRITE_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=True,
)

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

# Set in server.main from settings (via register_helpers).
# D3 (ecosystem unification, user ruling): do NOT flip this default to
# read-only like the dispatch/forgejo siblings (secure-by-default).
# S3 writes stay default-on (S3_READ_ONLY unset/false) and are guarded
# instead: WRITE_SAFE/WRITE_DESTRUCTIVE annotations, confirm=true on
# deletes, and coded errors. Read-only takes effect only when
# S3_READ_ONLY=true is set explicitly. This divergence is intentional.
READ_ONLY_MODE = False
MAX_GET_BYTES = DEFAULT_MAX_GET_BYTES

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

_client_handle: ClientHandle | None = None


def _add_correlation_id(
    _: Any, __: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Add correlation_id from ContextVar to log event."""
    cid = correlation_id.get()
    if cid:
        event_dict["correlation_id"] = cid
    return event_dict


class S3McpError(ToolError):
    """An anticipated tool failure with a machine-readable code.

    Stable code taxonomy (do not rename): NOT_FOUND, FORBIDDEN,
    AUTH_FAILED, CONFLICT, S3_ERROR (unmapped ClientError codes),
    UPSTREAM_ERROR, INVALID_INPUT, READ_ONLY, CONFIG_ERROR,
    INTERNAL_ERROR, plus CONFIRMATION_REQUIRED for destructive tools
    called without confirm=true.
    """

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def set_client(client: Client | None, region: str | None = None) -> None:
    """Inject the S3 client (and its region). Production wiring does this in main()."""
    global _client_handle
    if client is None:
        _client_handle = None
        return
    resolved_region = region or (_client_handle.region if _client_handle else "us-east-1")
    _client_handle = ClientHandle(client=client, region=resolved_region)


def get_client() -> Client:
    """Return the injected client, failing loudly if none was wired.

    There is deliberately no lazy environment-based auto-create: calling a
    tool path without main() wiring is a configuration error.
    """
    if _client_handle is None:
        raise S3McpError("CONFIG_ERROR", "S3 client is not configured")
    return _client_handle.client


def get_region() -> str:
    """Return the region from the injected handle (originates in Settings)."""
    if _client_handle is None:
        raise S3McpError("CONFIG_ERROR", "S3 client is not configured")
    return _client_handle.region


def set_read_only(value: bool) -> None:
    """Record whether the process is running read-only."""
    global READ_ONLY_MODE
    READ_ONLY_MODE = value


def get_read_only() -> bool:
    """Return whether the process is running read-only."""
    return READ_ONLY_MODE


def ensure_writes_allowed() -> None:
    """Fail closed when a write reaches a read-only process."""
    if READ_ONLY_MODE:
        raise S3McpError(
            "READ_ONLY",
            "write operations are disabled; set S3_READ_ONLY=false to enable them",
        )


def require_confirm(confirm: bool, action: str) -> None:
    """Require an explicit confirmation for a destructive operation."""
    if not confirm:
        raise S3McpError(
            "CONFIRMATION_REQUIRED",
            f"{action}: pass confirm=true to proceed",
        )


def set_max_get_bytes(value: int) -> None:
    """Set the hard byte cap on a get_object response body."""
    global MAX_GET_BYTES
    MAX_GET_BYTES = value


def get_max_get_bytes() -> int:
    """Return the configured get_object byte cap."""
    return MAX_GET_BYTES


def new_correlation_id() -> str:
    """Generate a new correlation ID for request tracing."""
    return uuid.uuid4().hex[:12]


def set_correlation_id(cid: str | None = None) -> str:
    """Set and return a correlation ID (generates new if not provided)."""
    cid = cid or new_correlation_id()
    correlation_id.set(cid)
    return cid


def get_correlation_id() -> str | None:
    """Get the current correlation ID."""
    return correlation_id.get()


def current_query_id() -> str:
    """Return the current correlation ID for result envelopes."""
    return get_correlation_id() or ""


def _safe_args(
    fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> dict[str, Any]:
    """Return a safe representation of args for logging (redact sensitive data by param name)."""
    sig = inspect.signature(fn)
    param_names = list(sig.parameters.keys())
    sensitive_params = {
        "secret_access_key",
        "access_key_id",
        "secret_key",
        "password",
        "token",
        "secret",
    }
    safe: dict[str, Any] = {}
    for i, arg in enumerate(args):
        param_name = param_names[i] if i < len(param_names) else f"arg_{i}"
        if param_name == "client":
            continue
        safe[param_name] = "[REDACTED]" if param_name in sensitive_params else str(arg)[:200]
    for k, v in kwargs.items():
        safe[k] = "[REDACTED]" if k in sensitive_params else str(v)[:200]
    return safe


_NOT_FOUND_CODES = {"NotFound", "NoSuchKey", "NoSuchBucket", "NoSuchUpload", "404"}
_FORBIDDEN_CODES = {"AccessDenied", "Forbidden", "403"}
_AUTH_CODES = {
    "InvalidAccessKeyId",
    "InvalidSecurityToken",
    "SignatureDoesNotMatch",
    "AuthFailure",
    "401",
}
_CONFLICT_CODES = {"BucketAlreadyExists", "BucketAlreadyOwnedByYou", "409"}


def _client_error_code(error_code: str) -> str:
    if error_code in _NOT_FOUND_CODES:
        return "NOT_FOUND"
    if error_code in _FORBIDDEN_CODES:
        return "FORBIDDEN"
    if error_code in _AUTH_CODES:
        return "AUTH_FAILED"
    if error_code in _CONFLICT_CODES:
        return "CONFLICT"
    return "S3_ERROR"


def s3_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Map helper failures to coded S3McpError (ToolError) values."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        _ = set_correlation_id()
        logger.debug(
            "tool_call_start",
            tool=fn.__name__,
            args=_safe_args(fn, args, kwargs),
        )
        try:
            result = fn(*args, **kwargs)
        except (S3McpError, ToolError):
            logger.error("tool_call_error", tool=fn.__name__)
            raise
        except ClientError as exc:
            error = (exc.response or {}).get("Error", {})
            code_str = str(error.get("Code", "") or "")
            text = str(error.get("Message", "") or "")
            message = f"{code_str}: {text}".strip(": ") or str(exc).strip()
            message = message or exc.__class__.__name__
            logger.error("tool_call_error", tool=fn.__name__, error=message)
            raise S3McpError(_client_error_code(code_str), message) from exc
        except (BotoCoreError, OSError) as exc:
            message = str(exc).strip() or exc.__class__.__name__
            logger.error("tool_call_error", tool=fn.__name__, error=message)
            raise S3McpError("UPSTREAM_ERROR", message) from exc
        except ValueError as exc:
            message = str(exc).strip() or exc.__class__.__name__
            logger.error("tool_call_error", tool=fn.__name__, error=message)
            raise S3McpError("INVALID_INPUT", message) from exc
        except Exception as exc:  # unexpected bug: keep details server-side only
            message = str(exc).strip() or exc.__class__.__name__
            logger.exception("tool_call_crash", tool=fn.__name__)
            raise S3McpError("INTERNAL_ERROR", f"{exc.__class__.__name__}: {message}") from exc
        logger.debug("tool_call_end", tool=fn.__name__, success=True)
        return result

    return wrapper


mcp = MCPServer(
    _NAME,
    title="S3",
    description=(
        "Generic S3-protocol MCP server (stdio) for any S3-compatible "
        "endpoint: RustFS, MinIO, R2, B2, AWS."
    ),
    instructions=(
        "S3 MCP. Use list_buckets, list_objects (continuation-token "
        "pagination) and stat_object to discover bucket and key names "
        "before acting; never invent them. Write tools are registered "
        "by default (S3_READ_ONLY=false, decision D3) unless "
        "S3_READ_ONLY=true; destructive delete tools additionally "
        "require confirm=true. get_object is capped at "
        "S3_MAX_GET_BYTES; use presign_get for larger objects."
    ),
    version=__version__,
)

__all__ = [
    "DEFAULT_MAX_GET_BYTES",
    "MAX_GET_BYTES",
    "READ_ONLY",
    "READ_ONLY_MODE",
    "WRITE_DESTRUCTIVE",
    "WRITE_SAFE",
    "S3McpError",
    "_add_correlation_id",
    "correlation_id",
    "current_query_id",
    "ensure_writes_allowed",
    "get_client",
    "get_correlation_id",
    "get_max_get_bytes",
    "get_read_only",
    "get_region",
    "logger",
    "mcp",
    "new_correlation_id",
    "require_confirm",
    "s3_errors",
    "set_client",
    "set_correlation_id",
    "set_max_get_bytes",
    "set_read_only",
]
