"""Bucket domain helpers and tools (list/create/delete buckets)."""

from __future__ import annotations

from typing import Any

from s3_mcp import runtime
from s3_mcp.client import Client
from s3_mcp.runtime import READ_ONLY, mcp, s3_errors


@s3_errors
def do_list_buckets(client: Client) -> list[dict[str, Any]]:
    buckets = []
    for item in client.list_buckets().get("Buckets", []):
        bucket: dict[str, Any] = {"name": item["Name"]}
        if item.get("CreationDate") is not None:
            bucket["creation_date"] = item["CreationDate"].isoformat()
        buckets.append(bucket)
    return buckets


@s3_errors
def do_create_bucket(client: Client, bucket: str, region: str) -> dict[str, Any]:
    runtime.ensure_writes_allowed()
    kwargs: dict[str, Any] = {"Bucket": bucket}
    if region and region != "us-east-1":
        kwargs["CreateBucketConfiguration"] = {"LocationConstraint": region}
    client.create_bucket(**kwargs)
    return {"created": True, "bucket": bucket}


@s3_errors
def do_delete_bucket(client: Client, bucket: str) -> dict[str, Any]:
    runtime.ensure_writes_allowed()
    client.delete_bucket(Bucket=bucket)
    return {"deleted": True, "bucket": bucket}


@mcp.tool(annotations=READ_ONLY)
def list_buckets() -> list[dict[str, Any]]:
    """List all buckets accessible with the configured credentials."""
    return do_list_buckets(runtime.get_client())


def register_writes() -> None:
    """Register bucket write tools. Called only via the single gate."""

    @mcp.tool()
    def create_bucket(bucket: str) -> dict[str, Any]:
        """Create a bucket in the configured region."""
        return do_create_bucket(runtime.get_client(), bucket, runtime.get_region())

    @mcp.tool()
    def delete_bucket(bucket: str) -> dict[str, Any]:
        """Delete a bucket (must be empty)."""
        return do_delete_bucket(runtime.get_client(), bucket)


__all__ = [
    "do_create_bucket",
    "do_delete_bucket",
    "do_list_buckets",
    "list_buckets",
    "register_writes",
]
