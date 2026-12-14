"""Typed result envelopes returned by the tool helpers.

Returning TypedDicts instead of dict[str, Any] lets the MCP SDK publish a
real outputSchema and validate structuredContent (sibling dispatch-mcp /
forgejo-mcp pattern). List envelopes carry items / returned_count /
has_more / next_* plus a query_id following the sibling convention.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class BucketInfo(TypedDict, total=False):
    """One bucket entry in a list_buckets response."""

    name: str
    creation_date: str


class ObjectInfo(TypedDict, total=False):
    """One object entry in a list_objects response."""

    key: str
    size: int
    last_modified: str
    etag: str


class ListBucketsResult(TypedDict):
    """Uniform envelope for the (unpaginated) bucket list."""

    items: list[BucketInfo]
    total_count: int | None
    returned_count: int
    has_more: bool
    next_page: int | None
    query_id: str


class ListObjectsResult(TypedDict):
    """One continuation-token page of objects in a bucket."""

    bucket: str
    prefix: str
    items: list[ObjectInfo]
    total_count: int | None
    returned_count: int
    has_more: bool
    next_continuation_token: str | None
    query_id: str


class GetObjectResult(TypedDict, total=False):
    """Object content: text for UTF-8 bodies, base64 otherwise."""

    bucket: str
    key: str
    encoding: Literal["utf-8", "base64"]
    content_type: str
    size: int
    text: str
    base64: str


class StatObjectResult(TypedDict, total=False):
    """Object metadata; fields the endpoint omits are absent."""

    bucket: str
    key: str
    size: int
    etag: str
    last_modified: str
    content_type: str


class PresignResult(TypedDict):
    """A pre-signed URL for one bucket/key operation."""

    url: str
    bucket: str
    key: str
    expires_s: int
    method: str


class PutObjectResult(TypedDict):
    """Envelope for a completed put_object write."""

    bucket: str
    key: str
    size: int


class CreateBucketResult(TypedDict):
    """Envelope for a completed create_bucket write."""

    created: bool
    bucket: str


class DeleteBucketResult(TypedDict):
    """Envelope for a completed delete_bucket write."""

    deleted: bool
    bucket: str


class DeleteObjectResult(TypedDict):
    """Envelope for a completed delete_object write."""

    deleted: bool
    bucket: str
    key: str


class CopyObjectResult(TypedDict):
    """Envelope for a completed copy_object write."""

    copied: bool
    source: str
    destination: str


__all__ = [
    "BucketInfo",
    "CopyObjectResult",
    "CreateBucketResult",
    "DeleteBucketResult",
    "DeleteObjectResult",
    "GetObjectResult",
    "ListBucketsResult",
    "ListObjectsResult",
    "ObjectInfo",
    "PresignResult",
    "PutObjectResult",
    "StatObjectResult",
]
