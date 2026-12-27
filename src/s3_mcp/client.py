"""The only place s3-mcp constructs a boto3 S3 client.

Helpers depend on the typed Client protocol below instead of Any or
boto3 directly. create_client is the typed factory; ClientHandle pairs
the client with the region from Settings (replacing the former
module-global _region).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast

import boto3
from botocore.config import Config as BotoConfig

if TYPE_CHECKING:
    from s3_mcp.settings import Settings


class Client(Protocol):
    """Structural type for the boto3 S3 client surface used by helpers."""

    def list_buckets(self) -> dict[str, Any]: ...
    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]: ...
    def get_object(self, **kwargs: Any) -> dict[str, Any]: ...
    def head_object(self, **kwargs: Any) -> dict[str, Any]: ...
    def generate_presigned_url(self, method: str, **kwargs: Any) -> str: ...
    def put_object(self, **kwargs: Any) -> dict[str, Any]: ...
    def delete_object(self, **kwargs: Any) -> dict[str, Any]: ...
    def copy_object(self, **kwargs: Any) -> dict[str, Any]: ...
    def create_bucket(self, **kwargs: Any) -> dict[str, Any]: ...
    def delete_bucket(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ClientHandle:
    """An injected client plus the region it was configured with."""

    client: Client
    region: str = "us-east-1"


def create_client(settings: Settings) -> Client:
    """Build the production boto3 S3 client from validated settings."""
    config = BotoConfig(
        region_name=settings.region,
        s3={"addressing_style": "path" if settings.path_style else "auto"},
        retries={"max_attempts": 3, "mode": "standard"},
        connect_timeout=10,
        read_timeout=120,
    )
    verify: str | bool = settings.ca_bundle or (not settings.tls_insecure)
    return cast(
        Client,
        boto3.client(
            "s3",
            endpoint_url=settings.endpoint_url,
            aws_access_key_id=settings.access_key_id,
            aws_secret_access_key=settings.secret_access_key,
            config=config,
            verify=verify,
        ),
    )


__all__ = ["Client", "ClientHandle", "create_client"]
