"""Tests for read-only mode (S3_READ_ONLY) and the single write gate."""

import json
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

import s3_mcp.settings as settings
from s3_mcp import runtime

READ_TOOLS = ["list_buckets", "list_objects", "get_object", "stat_object", "presign_get"]


def _tool_names_in_fresh_process(register_read_only: bool) -> list[str]:
    """List registered tools in a fresh interpreter.

    The MCP registry is a process-global singleton and writes can only be
    added, never removed, so gate behaviour is exercised out-of-process.
    """
    lines = [
        "import json",
        "from s3_mcp.runtime import mcp",
        "from s3_mcp.server import register_helpers",
        f"register_helpers({register_read_only})",
    ]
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
        assert settings.env_bool("TEST", {"TEST": val}, False) is True


def test_env_bool_false():
    for val in ["false", "FALSE", "0", "no", "off"]:
        assert settings.env_bool("TEST", {"TEST": val}, True) is False


def test_env_bool_default():
    assert settings.env_bool("TEST", {}, True) is True
    assert settings.env_bool("TEST", {}, False) is False


def test_env_bool_invalid():
    with pytest.raises(RuntimeError, match="Invalid boolean"):
        settings.env_bool("TEST", {"TEST": "maybe"}, False)


def test_read_only_env_semantics_preserved(monkeypatch):
    """S3_READ_ONLY unset/false -> writes enabled; true -> read-only. Default NOT flipped."""
    base = {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}
    assert settings.load_settings(base).read_only is False
    assert settings.load_settings({**base, "S3_READ_ONLY": "false"}).read_only is False
    assert settings.load_settings({**base, "S3_READ_ONLY": "true"}).read_only is True


def test_read_only_gate_hides_writes():
    assert _tool_names_in_fresh_process(True) == READ_TOOLS
