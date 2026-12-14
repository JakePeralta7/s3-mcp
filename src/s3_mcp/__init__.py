"""Generic S3-protocol MCP server (stdio) for any S3-compatible endpoint."""

from __future__ import annotations

from s3_mcp._version import __version__
from s3_mcp.server import main

__all__ = ["__version__", "main"]
