"""Object domain helpers and tools."""

from __future__ import annotations

import base64 as b64
from typing import Any

from s3_mcp import runtime
from s3_mcp.client import Client
from s3_mcp.results import (
    CopyObjectResult,
    DeleteObjectResult,
    GetObjectResult,
    ListObjectsResult,
    ObjectInfo,
    PresignResult,
    PutObjectResult,
    StatObjectResult,
)
from s3_mcp.runtime import (
    READ_ONLY,
    WRITE_DESTRUCTIVE,
    WRITE_SAFE,
    S3McpError,
    mcp,
    s3_errors,
)
from s3_mcp.schema import (
    Base64,
    Bucket,
    Confirm,
    ContinuationToken,
    ExpiresS,
    Key,
    MaxKeys,
    Prefix,
)

_MAX_PRESIGN_S = 604800
_MAX_PAGE_SIZE = 1000


@s3_errors
def do_list_objects(
    client: Client,
    bucket: str,
    prefix: str = "",
    max_keys: int = 1000,
    continuation_token: str | None = None,
) -> ListObjectsResult:
    page_size = max(1, min(int(max_keys), _MAX_PAGE_SIZE))
    kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": page_size}
    if continuation_token:
        kwargs["ContinuationToken"] = continuation_token
    resp = client.list_objects_v2(**kwargs)
    objects: list[ObjectInfo] = []
    for obj in resp.get("Contents", []):
        entry: ObjectInfo = {
            "key": obj["Key"],
            "size": obj.get("Size", 0),
            "last_modified": obj["LastModified"].isoformat(),
        }
        if obj.get("ETag"):
            entry["etag"] = obj["ETag"]
        objects.append(entry)
    has_more = bool(resp.get("IsTruncated", False))
    raw_token = resp.get("NextContinuationToken")
    return {
        "bucket": bucket,
        "prefix": prefix,
        "items": objects,
        "total_count": None,
        "returned_count": len(objects),
        "has_more": has_more,
        "next_continuation_token": raw_token if has_more and raw_token else None,
        "query_id": runtime.current_query_id() or runtime.new_correlation_id(),
    }


def _too_large(bucket: str, key: str, cap: int) -> S3McpError:
    return S3McpError(
        "INVALID_INPUT",
        f"get_object: {bucket}/{key} exceeds the {cap}-byte cap "
        "(S3_MAX_GET_BYTES); use presign_get to fetch it without the cap",
    )


def _read_bounded(body: Any, cap: int, bucket: str, key: str) -> bytes:
    """Read at most cap+1 bytes so an oversized body is never fully buffered.

    boto3 StreamingBody.read(amount) honours the bound. Test doubles whose
    read() takes no amount fall back to a plain read, whose length is still
    checked against the cap before any decoding happens.
    """
    try:
        data: bytes = body.read(cap + 1)
    except TypeError:
        data = body.read()
    if len(data) > cap:
        raise _too_large(bucket, key, cap)
    return data


@s3_errors
def do_get_object(
    client: Client, bucket: str, key: str, max_bytes: int | None = None
) -> GetObjectResult:
    cap = runtime.get_max_get_bytes() if max_bytes is None else int(max_bytes)
    if cap < 1:
        raise ValueError(f"max_get_bytes must be >= 1 (got {cap})")
    resp = client.get_object(Bucket=bucket, Key=key)
    content_length = resp.get("ContentLength")
    if (
        isinstance(content_length, int)
        and not isinstance(content_length, bool)
        and content_length > cap
    ):
        raise _too_large(bucket, key, cap)
    body = _read_bounded(resp["Body"], cap, bucket, key)
    content_type = resp.get("ContentType") or "application/octet-stream"
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "bucket": bucket,
            "key": key,
            "encoding": "base64",
            "content_type": content_type,
            "size": len(body),
            "base64": b64.b64encode(body).decode("ascii"),
        }
    return {
        "bucket": bucket,
        "key": key,
        "encoding": "utf-8",
        "content_type": content_type,
        "size": len(body),
        "text": text,
    }


@s3_errors
def do_stat_object(client: Client, bucket: str, key: str) -> StatObjectResult:
    resp = client.head_object(Bucket=bucket, Key=key)
    info: StatObjectResult = {
        "bucket": bucket,
        "key": key,
        "size": resp.get("ContentLength", 0),
    }
    if resp.get("ETag") is not None:
        info["etag"] = resp["ETag"]
    if resp.get("LastModified") is not None:
        info["last_modified"] = resp["LastModified"].isoformat()
    if resp.get("ContentType") is not None:
        info["content_type"] = resp["ContentType"]
    return info


def _presign(client: Client, method: str, bucket: str, key: str, expires_s: int) -> PresignResult:
    expires_s = int(expires_s)
    if not 1 <= expires_s <= _MAX_PRESIGN_S:
        raise ValueError(f"expires_s must be between 1 and {_MAX_PRESIGN_S}")
    url = client.generate_presigned_url(
        method, Params={"Bucket": bucket, "Key": key}, ExpiresIn=expires_s
    )
    return {
        "url": url,
        "bucket": bucket,
        "key": key,
        "expires_s": expires_s,
        "method": method,
    }


@s3_errors
def do_presign_get(client: Client, bucket: str, key: str, expires_s: int = 3600) -> PresignResult:
    return _presign(client, "get_object", bucket, key, expires_s)


@s3_errors
def do_presign_put(client: Client, bucket: str, key: str, expires_s: int = 3600) -> PresignResult:
    runtime.ensure_writes_allowed()
    return _presign(client, "put_object", bucket, key, expires_s)


@s3_errors
def do_put_object(
    client: Client, bucket: str, key: str, body: str, base64: bool = False
) -> PutObjectResult:
    runtime.ensure_writes_allowed()
    data = b64.b64decode(body, validate=True) if base64 else body.encode("utf-8")
    client.put_object(Bucket=bucket, Key=key, Body=data)
    return {"bucket": bucket, "key": key, "size": len(data)}


@s3_errors
def do_delete_object(
    client: Client, bucket: str, key: str, confirm: bool = False
) -> DeleteObjectResult:
    runtime.ensure_writes_allowed()
    runtime.require_confirm(confirm, "delete_object")
    client.delete_object(Bucket=bucket, Key=key)
    return {"deleted": True, "bucket": bucket, "key": key}


@s3_errors
def do_copy_object(
    client: Client, src_bucket: str, src_key: str, dst_bucket: str, dst_key: str
) -> CopyObjectResult:
    runtime.ensure_writes_allowed()
    client.copy_object(
        Bucket=dst_bucket,
        Key=dst_key,
        CopySource={"Bucket": src_bucket, "Key": src_key},
    )
    return {
        "copied": True,
        "source": f"{src_bucket}/{src_key}",
        "destination": f"{dst_bucket}/{dst_key}",
    }


@mcp.tool(annotations=READ_ONLY)
def list_objects(
    bucket: Bucket,
    prefix: Prefix = "",
    max_keys: MaxKeys = 1000,
    continuation_token: ContinuationToken = None,
) -> ListObjectsResult:
    """List one page of objects in a bucket (continuation-token paginated)."""
    return do_list_objects(runtime.get_client(), bucket, prefix, max_keys, continuation_token)


@mcp.tool(annotations=READ_ONLY)
def get_object(bucket: Bucket, key: Key) -> GetObjectResult:
    """Read an object up to S3_MAX_GET_BYTES (oversized objects error; use presign_get)."""
    return do_get_object(runtime.get_client(), bucket, key)


@mcp.tool(annotations=READ_ONLY)
def stat_object(bucket: Bucket, key: Key) -> StatObjectResult:
    """Get object metadata (size, etag, content type, last modified)."""
    return do_stat_object(runtime.get_client(), bucket, key)


@mcp.tool(annotations=READ_ONLY)
def presign_get(bucket: Bucket, key: Key, expires_s: ExpiresS = 3600) -> PresignResult:
    """Generate a pre-signed GET URL valid for expires_s seconds (max 604800)."""
    return do_presign_get(runtime.get_client(), bucket, key, expires_s)


def register_writes() -> None:
    """Register object write tools. Called only via the single gate."""

    @mcp.tool(annotations=WRITE_SAFE)
    def presign_put(bucket: Bucket, key: Key, expires_s: ExpiresS = 3600) -> PresignResult:
        """Generate a pre-signed PUT URL valid for expires_s seconds (max 604800)."""
        return do_presign_put(runtime.get_client(), bucket, key, expires_s)

    @mcp.tool(annotations=WRITE_SAFE)
    def put_object(bucket: Bucket, key: Key, body: str, base64: Base64 = False) -> PutObjectResult:
        """Write an object. Set base64=true when body is base64-encoded binary."""
        return do_put_object(runtime.get_client(), bucket, key, body, base64)

    @mcp.tool(annotations=WRITE_DESTRUCTIVE)
    def delete_object(bucket: Bucket, key: Key, confirm: Confirm = False) -> DeleteObjectResult:
        """Delete an object from a bucket (requires confirm=true)."""
        return do_delete_object(runtime.get_client(), bucket, key, confirm)

    @mcp.tool(annotations=WRITE_SAFE)
    def copy_object(
        src_bucket: Bucket, src_key: Key, dst_bucket: Bucket, dst_key: Key
    ) -> CopyObjectResult:
        """Copy an object within or across buckets on the same endpoint."""
        return do_copy_object(runtime.get_client(), src_bucket, src_key, dst_bucket, dst_key)


__all__ = [
    "do_copy_object",
    "do_delete_object",
    "do_get_object",
    "do_list_objects",
    "do_presign_get",
    "do_presign_put",
    "do_put_object",
    "do_stat_object",
    "get_object",
    "list_objects",
    "presign_get",
    "register_writes",
    "stat_object",
]
