"""s3-mcp entrypoint: wiring, logging and stdio startup.

Configuration comes exclusively from environment variables (see
settings.py); a single boto3 client serves the process. Read tools
register at import; write tools register only after settings are loaded
and only when the process is not read-only, via the single
helpers.register_writes() gate.
"""

from __future__ import annotations

import logging
import sys

import structlog

from s3_mcp import runtime
from s3_mcp._version import __version__
from s3_mcp.client import create_client
from s3_mcp.settings import load_settings

logger = logging.getLogger(__name__)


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

__all__ = [
    "__version__",
    "main",
    "register_helpers",
]

if __name__ == "__main__":
    main()
