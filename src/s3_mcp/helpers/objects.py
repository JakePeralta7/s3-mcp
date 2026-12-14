"""Object domain helpers and tools."""

from __future__ import annotations

import base64 as b64
from typing import Any

from s3_mcp import runtime
from s3_mcp.client import Client
from s3_mcp.runtime import READ_ONLY, mcp, s3_errors

_MAX_PRESIGN_S = 604800


@s3_errors
def do_list_objects(
    client: Client, bucket: str, prefix: str = "", max_keys: int = 1000
) -> dict[str, Any]:
    max_keys = max(1, min(int(max_keys), 1000))
    resp = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=max_keys)
    objects = [
        {
            "key": obj["Key"],
            "size": obj.get("Size", 0),
            "last_modified": obj["LastModified"].isoformat(),
            **({"etag": obj["ETag"]} if obj.get("ETag") else {}),
        }
        for obj in resp.get("Contents", [])
    ]
    return {
        "bucket": bucket,
        "prefix": prefix,
        "key_count": len(objects),
        "objects": objects,
        "truncated": bool(resp.get("IsTruncated", False)),
    }


@s3_errors
def do_get_object(client: Client, bucket: str, key: str) -> dict[str, Any]:
    resp = client.get_object(Bucket=bucket, Key=key)
    body: bytes = resp["Body"].read()
    content_type = resp.get("ContentType") or "application/octet-stream"
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "encoding": "base64",
            "content_type": content_type,
            "size": len(body),
            "base64": b64.b64encode(body).decode("ascii"),
        }
    return {
        "encoding": "utf-8",
        "content_type": content_type,
        "size": len(body),
        "text": text,
    }


@s3_errors
def do_stat_object(client: Client, bucket: str, key: str) -> dict[str, Any]:
    resp = client.head_object(Bucket=bucket, Key=key)
    info: dict[str, Any] = {
        "bucket": bucket,
        "key": key,
        "size": resp.get("ContentLength", 0),
        "etag": resp.get("ETag"),
        "last_modified": (resp["LastModified"].isoformat() if resp.get("LastModified") else None),
    }
    if resp.get("ContentType"):
        info["content_type"] = resp["ContentType"]
    return {k: v for k, v in info.items() if v is not None}


def _presign(client: Client, method: str, bucket: str, key: str, expires_s: int) -> str:
    expires_s = int(expires_s)
    if not 1 <= expires_s <= _MAX_PRESIGN_S:
        raise ValueError(f"expires_s must be between 1 and {_MAX_PRESIGN_S}")
    return client.generate_presigned_url(
        method, Params={"Bucket": bucket, "Key": key}, ExpiresIn=expires_s
    )


@s3_errors
def do_presign_get(client: Client, bucket: str, key: str, expires_s: int = 3600) -> str:
    return _presign(client, "get_object", bucket, key, expires_s)


@s3_errors
def do_presign_put(client: Client, bucket: str, key: str, expires_s: int = 3600) -> str:
    runtime.ensure_writes_allowed()
    return _presign(client, "put_object", bucket, key, expires_s)


@s3_errors
def do_put_object(
    client: Client, bucket: str, key: str, body: str, base64: bool = False
) -> dict[str, Any]:
    runtime.ensure_writes_allowed()
    data = b64.b64decode(body, validate=True) if base64 else body.encode("utf-8")
    client.put_object(Bucket=bucket, Key=key, Body=data)
    return {"bucket": bucket, "key": key, "size": len(data)}


@s3_errors
def do_delete_object(client: Client, bucket: str, key: str) -> dict[str, Any]:
    runtime.ensure_writes_allowed()
    client.delete_object(Bucket=bucket, Key=key)
    return {"deleted": True, "bucket": bucket, "key": key}


@s3_errors
def do_copy_object(
    client: Client, src_bucket: str, src_key: str, dst_bucket: str, dst_key: str
) -> dict[str, Any]:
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
def list_objects(bucket: str, prefix: str = "", max_keys: int = 1000) -> dict[str, Any]:
    """List objects in a bucket (single page, up to max_keys).

    Returns objects with key/size/last_modified plus a truncated flag when
    more results exist.
    """
    return do_list_objects(runtime.get_client(), bucket, prefix, max_keys)


@mcp.tool(annotations=READ_ONLY)
def get_object(bucket: str, key: str) -> dict[str, Any]:
    """Read an object. UTF-8 content returns as text; anything else as base64."""
    return do_get_object(runtime.get_client(), bucket, key)


@mcp.tool(annotations=READ_ONLY)
def stat_object(bucket: str, key: str) -> dict[str, Any]:
    """Get object metadata (size, etag, content type, last modified)."""
    return do_stat_object(runtime.get_client(), bucket, key)


@mcp.tool(annotations=READ_ONLY)
def presign_get(bucket: str, key: str, expires_s: int = 3600) -> str:
    """Generate a pre-signed GET URL valid for expires_s seconds (max 604800)."""
    return do_presign_get(runtime.get_client(), bucket, key, expires_s)


def register_writes() -> None:
    """Register object write tools. Called only via the single gate."""

    @mcp.tool()
    def presign_put(bucket: str, key: str, expires_s: int = 3600) -> str:
        """Generate a pre-signed PUT URL valid for expires_s seconds (max 604800)."""
        return do_presign_put(runtime.get_client(), bucket, key, expires_s)

    @mcp.tool()
    def put_object(bucket: str, key: str, body: str, base64: bool = False) -> dict[str, Any]:
        """Write an object. Set base64=true when body is base64-encoded binary."""
        return do_put_object(runtime.get_client(), bucket, key, body, base64)

    @mcp.tool()
    def delete_object(bucket: str, key: str) -> dict[str, Any]:
        """Delete an object from a bucket."""
        return do_delete_object(runtime.get_client(), bucket, key)

    @mcp.tool()
    def copy_object(src_bucket: str, src_key: str, dst_bucket: str, dst_key: str) -> dict[str, Any]:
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
