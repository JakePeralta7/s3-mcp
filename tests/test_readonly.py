"""Tests for read-only mode (S3_READ_ONLY) and the single write gate."""

import json
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

import s3_mcp.server as server
from s3_mcp import runtime

READ_TOOLS = ["list_buckets", "list_objects", "get_object", "stat_object", "presign_get"]
WRITE_TOOLS = [
    "presign_put",
    "put_object",
    "delete_object",
    "copy_object",
    "create_bucket",
    "delete_bucket",
]
ALL_TOOLS = READ_TOOLS + WRITE_TOOLS


def _tool_names_in_fresh_process(register_read_only: bool | None) -> list[str]:
    """List registered tools in a fresh interpreter.

    The MCP registry is a process-global singleton and writes can only be
    added, never removed, so gate behaviour is exercised out-of-process.
    ``register_read_only=None`` means import only (no register_helpers call).
    """
    lines = [
        "import json",
        "from s3_mcp.server import mcp",
    ]
    if register_read_only is not None:
        lines.append("from s3_mcp.server import register_helpers")
        lines.append(f"register_helpers({register_read_only})")
        if register_read_only is False:
            # Once-guarded: a second call must not duplicate tools.
            lines.append("register_helpers(False)")
    lines.append("print(json.dumps([t.name for t in mcp._tool_manager.list_tools()]))")
    result = subprocess.run(
        [sys.executable, "-c", "; ".join(lines)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.fixture
def client():
    c = MagicMock()
    runtime.set_client(c)
    runtime.set_read_only(False)
    yield c
    runtime.set_client(None)
    runtime.set_read_only(False)


def test_env_bool_true():
    for val in ["true", "TRUE", "1", "yes", "on"]:
        assert server.env_bool("TEST", {"TEST": val}, False) is True


def test_env_bool_false():
    for val in ["false", "FALSE", "0", "no", "off"]:
        assert server.env_bool("TEST", {"TEST": val}, True) is False


def test_env_bool_default():
    assert server.env_bool("TEST", {}, True) is True
    assert server.env_bool("TEST", {}, False) is False


def test_env_bool_invalid():
    with pytest.raises(RuntimeError, match="Invalid boolean"):
        server.env_bool("TEST", {"TEST": "maybe"}, False)


def test_read_only_env_semantics_preserved(monkeypatch):
    """S3_READ_ONLY unset/false -> writes enabled; true -> read-only. Default NOT flipped."""
    base = {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}
    assert server.load_settings(base).read_only is False
    assert server.load_settings({**base, "S3_READ_ONLY": "false"}).read_only is False
    assert server.load_settings({**base, "S3_READ_ONLY": "true"}).read_only is True


def test_read_only_gate_hides_writes():
    assert _tool_names_in_fresh_process(True) == READ_TOOLS


def test_tool_count_parity_eleven_tools():
    names = _tool_names_in_fresh_process(False)
    assert names == ALL_TOOLS
    assert len(names) == 11
