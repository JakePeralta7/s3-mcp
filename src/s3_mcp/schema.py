"""Shared argument schemas for tool registrations.

Keeping descriptions and constraints in one place means the MCP input
schema and the helper signatures cannot drift apart (sibling
dispatch-mcp / forgejo-mcp schema.py pattern). Tool wrappers annotate
parameters with these aliases; the underlying do_* helpers keep plain
types.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

Bucket = Annotated[
    str,
    Field(description="Bucket name.", min_length=1),
]

Key = Annotated[
    str,
    Field(description="Object key.", min_length=1),
]

Prefix = Annotated[
    str,
    Field(description="Only return objects whose keys start with this prefix."),
]

MaxKeys = Annotated[
    int,
    Field(
        description=(
            "Maximum keys to return in one page (default 1000). "
            "Values above 1000 are clamped to the hard cap of 1000."
        )
    ),
]

ContinuationToken = Annotated[
    str | None,
    Field(
        description=(
            "Opaque continuation token from a previous list_objects "
            "response (next_continuation_token). Omit for the first page."
        )
    ),
]

ExpiresS = Annotated[
    int,
    Field(
        description="URL lifetime in seconds (default 3600, maximum 604800).",
    ),
]

Base64 = Annotated[
    bool,
    Field(description="Set true when body is base64-encoded binary data."),
]

Confirm = Annotated[
    bool,
    Field(
        description=("Must be true to perform this destructive or hard-to-reverse operation."),
    ),
]

__all__ = [
    "Base64",
    "Bucket",
    "Confirm",
    "ContinuationToken",
    "ExpiresS",
    "Key",
    "MaxKeys",
    "Prefix",
]
