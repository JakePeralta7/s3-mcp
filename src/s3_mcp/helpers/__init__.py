"""Domain modules and the write-tool registration entry point.

Importing this package registers every read tool. Write tools are
registered by register_writes, the single gate, which server.main calls
only after settings are loaded and only when the process is not
read-only (S3_READ_ONLY unset/false). No module reads S3_READ_ONLY at
import time.
"""

from __future__ import annotations

from s3_mcp.helpers import buckets, objects

# Import order above registers reads as list_buckets, list_objects,
# get_object, stat_object, presign_get (baseline order). _MODULES order
# preserves baseline write order: presign_put, put_object, delete_object,
# copy_object, create_bucket, delete_bucket.
_MODULES = (objects, buckets)

_WRITE_REGISTRARS = tuple(module.register_writes for module in _MODULES)

_writes_registered = False


def register_writes() -> None:
    """Register write tools for every domain exactly once."""
    global _writes_registered
    if _writes_registered:
        return
    for registrar in _WRITE_REGISTRARS:
        registrar()
    _writes_registered = True


def writes_registered() -> bool:
    """Report whether write tools were registered in this process."""
    return _writes_registered


__all__ = ["register_writes", "writes_registered"]
