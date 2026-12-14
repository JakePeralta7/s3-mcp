"""Tests for read-only mode (S3_READ_ONLY) and the single write gate."""

import json
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

import s3_mcp.server as server
from s3_mcp import runtime
from s3_mcp.helpers.objects import do_put_object
from s3_mcp.runtime import S3McpError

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


def test_load_settings_read_only(monkeypatch):
    monkeypatch.setenv("S3_READ_ONLY", "true")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    settings = server.load_settings()
    assert settings.read_only is True
    monkeypatch.setenv("S3_READ_ONLY", "false")
    settings = server.load_settings()
    assert settings.read_only is False


def test_import_registers_read_tools_only():
    # In this process only reads are registered (no register_helpers(False)
    # has run here); writes must never register at import time.
    names = [t.name for t in runtime.mcp._tool_manager.list_tools()]
    assert names == READ_TOOLS


def test_read_only_gate_hides_writes():
    assert _tool_names_in_fresh_process(True) == READ_TOOLS


def test_tool_count_parity_eleven_tools():
    names = _tool_names_in_fresh_process(False)
    assert names == ALL_TOOLS
    assert len(names) == 11


def test_write_helper_blocked_when_read_only(client):
    runtime.set_read_only(True)
    try:
        with pytest.raises(S3McpError) as exc_info:
            do_put_object(client, "bucket", "key", "data")
        assert exc_info.value.code == "READ_ONLY"
    finally:
        runtime.set_read_only(False)


def test_unwired_client_fails_loudly():
    runtime.set_client(None)
    try:
        with pytest.raises(S3McpError) as exc_info:
            runtime.get_client()
        assert exc_info.value.code == "CONFIG_ERROR"
    finally:
        runtime.set_client(None)


def test_no_per_tool_env_gates_remain():
    # The six duplicated _register_* blocks and their import-time
    # S3_READ_ONLY reads are gone; exactly one gate lives in helpers.
    import inspect

    import s3_mcp.helpers as helpers
    import s3_mcp.helpers.buckets as buckets
    import s3_mcp.helpers.objects as objects

    for module in (helpers, buckets, objects):
        source = inspect.getsource(module)
        assert 'env_bool("S3_READ_ONLY"' not in source
        assert "os.environ" not in source
        assert "_register_" not in source
    assert hasattr(helpers, "register_writes")
    assert hasattr(helpers, "writes_registered")
