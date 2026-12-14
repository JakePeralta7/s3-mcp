"""Bucket domain helpers and tools (list/create/delete buckets)."""

from __future__ import annotations

from s3_mcp import runtime
from s3_mcp.client import Client
from s3_mcp.results import (
    BucketInfo,
    CreateBucketResult,
    DeleteBucketResult,
    ListBucketsResult,
)
from s3_mcp.runtime import READ_ONLY, WRITE_DESTRUCTIVE, WRITE_SAFE, mcp, s3_errors
from s3_mcp.schema import Bucket, Confirm


@s3_errors
def do_list_buckets(client: Client) -> ListBucketsResult:
    items: list[BucketInfo] = []
    for item in client.list_buckets().get("Buckets", []):
        bucket: BucketInfo = {"name": item["Name"]}
        if item.get("CreationDate") is not None:
            bucket["creation_date"] = item["CreationDate"].isoformat()
        items.append(bucket)
    return {
        "items": items,
        "total_count": len(items),
        "returned_count": len(items),
        "has_more": False,
        "next_page": None,
        "query_id": runtime.current_query_id() or runtime.new_correlation_id(),
    }


@s3_errors
def do_create_bucket(client: Client, bucket: str, region: str) -> CreateBucketResult:
    runtime.ensure_writes_allowed()
    kwargs: dict[str, object] = {"Bucket": bucket}
    if region and region != "us-east-1":
        kwargs["CreateBucketConfiguration"] = {"LocationConstraint": region}
    client.create_bucket(**kwargs)
    return {"created": True, "bucket": bucket}


@s3_errors
def do_delete_bucket(client: Client, bucket: str, confirm: bool = False) -> DeleteBucketResult:
    runtime.ensure_writes_allowed()
    runtime.require_confirm(confirm, "delete_bucket")
    client.delete_bucket(Bucket=bucket)
    return {"deleted": True, "bucket": bucket}


@mcp.tool(annotations=READ_ONLY)
def list_buckets() -> ListBucketsResult:
    """List all buckets accessible with the configured credentials."""
    return do_list_buckets(runtime.get_client())


def register_writes() -> None:
    """Register bucket write tools. Called only via the single gate."""

    @mcp.tool(annotations=WRITE_SAFE)
    def create_bucket(bucket: Bucket) -> CreateBucketResult:
        """Create a bucket in the configured region."""
        return do_create_bucket(runtime.get_client(), bucket, runtime.get_region())

    @mcp.tool(annotations=WRITE_DESTRUCTIVE)
    def delete_bucket(bucket: Bucket, confirm: Confirm = False) -> DeleteBucketResult:
        """Delete a bucket (must be empty; requires confirm=true)."""
        return do_delete_bucket(runtime.get_client(), bucket, confirm)


__all__ = [
    "do_create_bucket",
    "do_delete_bucket",
    "do_list_buckets",
    "list_buckets",
    "register_writes",
]
