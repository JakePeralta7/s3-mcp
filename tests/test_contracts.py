"""Structural contracts: annotations, D3 default, confirm gate, paging, cap.

Registration behaviour is exercised in a fresh interpreter (the MCP
registry is a process-global singleton and writes can only be added,
never removed), mirroring test_readonly.py. Helper-level contracts call
the do_* helpers directly with a MagicMock client, per AGENTS.md.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from s3_mcp import runtime
from s3_mcp._version import __version__
from s3_mcp.helpers.buckets import do_delete_bucket
from s3_mcp.helpers.objects import do_delete_object, do_get_object, do_list_objects
from s3_mcp.runtime import S3McpError

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 8, 21, tzinfo=UTC)

READ_TOOLS = ["list_buckets", "list_objects", "get_object", "stat_object", "presign_get"]
WRITE_SAFE_TOOLS = ["presign_put", "put_object", "copy_object", "create_bucket"]
WRITE_DESTRUCTIVE_TOOLS = ["delete_object", "delete_bucket"]
ALL_TOOLS = READ_TOOLS + WRITE_SAFE_TOOLS + WRITE_DESTRUCTIVE_TOOLS

PROFILES: dict[str, tuple[bool, bool, bool, bool]] = {
    **{name: (True, False, True, True) for name in READ_TOOLS},
    **{name: (False, False, False, True) for name in WRITE_SAFE_TOOLS},
    **{name: (False, True, False, True) for name in WRITE_DESTRUCTIVE_TOOLS},
}

EXPECTED_OUTPUT_PROPERTIES: dict[str, set[str]] = {
    "list_buckets": {
        "items",
        "total_count",
        "returned_count",
        "has_more",
        "next_page",
        "query_id",
    },
    "list_objects": {
        "bucket",
        "prefix",
        "items",
        "total_count",
        "returned_count",
        "has_more",
        "next_continuation_token",
        "query_id",
    },
    "get_object": {"bucket", "key", "encoding", "content_type", "size", "text", "base64"},
    "stat_object": {"bucket", "key", "size", "etag", "last_modified", "content_type"},
    "presign_get": {"url", "bucket", "key", "expires_s", "method"},
    "presign_put": {"url", "bucket", "key", "expires_s", "method"},
    "put_object": {"bucket", "key", "size"},
    "copy_object": {"copied", "source", "destination"},
    "create_bucket": {"created", "bucket"},
    "delete_bucket": {"deleted", "bucket"},
    "delete_object": {"deleted", "bucket", "key"},
}


class FakeBody:
    """Body double recording the amounts requested from read()."""

    def __init__(self, data: bytes):
        self._data = data
        self.read_amounts: list[int] = []

    def read(self, amount: int = -1) -> bytes:
        self.read_amounts.append(amount)
        if amount is None or amount < 0:
            return self._data
        return self._data[:amount]


@pytest.fixture
def client():
    c = MagicMock()
    runtime.set_client(c, region="eu-west-1")
    runtime.set_read_only(False)
    runtime.set_max_get_bytes(runtime.DEFAULT_MAX_GET_BYTES)
    yield c
    runtime.set_client(None)
    runtime.set_read_only(False)
    runtime.set_max_get_bytes(runtime.DEFAULT_MAX_GET_BYTES)


_FRESH_SCRIPT = """
import json

from s3_mcp.server import load_settings, mcp, register_helpers

settings = load_settings()
register_helpers(settings.read_only)


def _schema(tool, *attrs):
    for attr in attrs:
        try:
            value = getattr(tool, attr)
        except Exception:
            continue
        if isinstance(value, dict) and value:
            return value
    return {}


tools = []
for tool in mcp._tool_manager.list_tools():
    annotations = tool.annotations.model_dump(by_alias=True) if tool.annotations else None
    tools.append(
        {
            "name": tool.name,
            "description": tool.description,
            "annotations": annotations,
            "input_schema": _schema(tool, "input_schema", "parameters"),
            "output_schema": _schema(tool, "output_schema"),
        }
    )
print(json.dumps({"read_only": settings.read_only, "tools": tools}))
"""


@pytest.fixture(scope="module")
def fresh_registry(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Tool registry + settings from a fresh interpreter with no S3_READ_ONLY."""
    script = tmp_path_factory.mktemp("fresh") / "dump_tools.py"
    script.write_text(_FRESH_SCRIPT, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in {"S3_READ_ONLY", "S3_MAX_GET_BYTES"}}
    env.update(
        {
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
            "PYTHONPATH": str(ROOT / "src"),
        }
    )
    result = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        cwd=ROOT,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    return payload, {tool["name"]: tool for tool in payload["tools"]}


class TestD3DefaultOn:
    def test_writes_registered_by_default_in_fresh_process(self, fresh_registry):
        # D3 pinned: with S3_READ_ONLY unset, settings default to
        # read_only=False and every write tool registers (no flip).
        payload, tools = fresh_registry
        assert payload["read_only"] is False
        assert set(tools) == set(ALL_TOOLS)
        assert len(tools) == 11


class TestAnnotations:
    def test_annotation_profile_per_tool(self, fresh_registry):
        _, tools = fresh_registry
        assert set(tools) == set(PROFILES)
        for name, expected in PROFILES.items():
            annotations = tools[name]["annotations"]
            assert annotations is not None, name
            actual = (
                annotations["readOnlyHint"],
                annotations["destructiveHint"],
                annotations["idempotentHint"],
                annotations["openWorldHint"],
            )
            assert actual == expected, name

    def test_tool_descriptions_are_one_line(self, fresh_registry):
        _, tools = fresh_registry
        for name, tool in tools.items():
            assert tool["description"], name
            assert "\n" not in tool["description"], name


class TestOutputSchemas:
    def test_every_tool_publishes_meaningful_output_schema(self, fresh_registry):
        _, tools = fresh_registry
        for name, expected in EXPECTED_OUTPUT_PROPERTIES.items():
            schema = tools[name]["output_schema"]
            assert schema, name
            assert schema.get("type") == "object", name
            assert set(schema.get("properties", {})) == expected, name
            # Not the bare {"result": ...} wrapper a dict return produces.
            assert set(schema.get("properties", {})) != {"result"}, name

    def test_list_schemas_carry_pagination_envelope(self, fresh_registry):
        _, tools = fresh_registry
        for name in ("list_buckets", "list_objects"):
            properties = tools[name]["output_schema"]["properties"]
            assert {"items", "returned_count", "has_more", "query_id"} <= set(properties), name
        assert "next_continuation_token" in tools["list_objects"]["output_schema"]["properties"]


class TestConfirmSchema:
    def test_only_destructive_tools_expose_confirm_default_false(self, fresh_registry):
        _, tools = fresh_registry
        for name, tool in tools.items():
            properties = tool["input_schema"].get("properties", {})
            if name in WRITE_DESTRUCTIVE_TOOLS:
                assert properties["confirm"]["type"] == "boolean", name
                assert properties["confirm"]["default"] is False, name
            else:
                assert "confirm" not in properties, name

    def test_list_objects_exposes_continuation_token(self, fresh_registry):
        _, tools = fresh_registry
        properties = tools["list_objects"]["input_schema"].get("properties", {})
        assert "continuation_token" in properties
        assert "max_keys" in properties


class TestServerMetadata:
    def test_complete_metadata_from_single_version_source(self):
        assert runtime.mcp.name == "s3-mcp"
        assert runtime.mcp.title == "S3"
        assert runtime.mcp.description
        assert runtime.mcp.instructions
        assert "confirm=true" in runtime.mcp.instructions
        assert "S3_READ_ONLY" in runtime.mcp.instructions
        assert runtime.mcp.version == __version__
        # The hard-coded _version.py value must not drift from pyproject.
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
        assert match is not None
        assert match.group(1) == __version__


class TestConfirmGate:
    @pytest.mark.parametrize("confirm", [False, None])
    def test_delete_object_without_confirm_makes_no_boto_call(self, client, confirm):
        with pytest.raises(S3McpError) as exc_info:
            if confirm is None:
                do_delete_object(client, "bucket", "key")
            else:
                do_delete_object(client, "bucket", "key", confirm=confirm)
        assert exc_info.value.code == "CONFIRMATION_REQUIRED"
        assert "confirm=true" in str(exc_info.value)
        assert client.mock_calls == []

    @pytest.mark.parametrize("confirm", [False, None])
    def test_delete_bucket_without_confirm_makes_no_boto_call(self, client, confirm):
        with pytest.raises(S3McpError) as exc_info:
            if confirm is None:
                do_delete_bucket(client, "bucket")
            else:
                do_delete_bucket(client, "bucket", confirm=confirm)
        assert exc_info.value.code == "CONFIRMATION_REQUIRED"
        assert "confirm=true" in str(exc_info.value)
        assert client.mock_calls == []

    def test_delete_object_with_confirm_calls_boto_once(self, client):
        result = do_delete_object(client, "bucket", "key", confirm=True)
        assert result["deleted"] is True
        client.delete_object.assert_called_once_with(Bucket="bucket", Key="key")


class TestContinuationPaging:
    def test_paging_round_trip_via_fake(self, client):
        client.list_objects_v2.side_effect = [
            {
                "Contents": [
                    {"Key": "a.txt", "Size": 1, "LastModified": NOW},
                    {"Key": "b.txt", "Size": 2, "LastModified": NOW},
                ],
                "IsTruncated": True,
                "NextContinuationToken": "tok-page-2",
            },
            {
                "Contents": [{"Key": "c.txt", "Size": 3, "LastModified": NOW}],
                "IsTruncated": False,
            },
        ]
        first = do_list_objects(client, "bucket", max_keys=2)
        assert [item["key"] for item in first["items"]] == ["a.txt", "b.txt"]
        assert first["returned_count"] == 2
        assert first["has_more"] is True
        assert first["next_continuation_token"] == "tok-page-2"
        assert "ContinuationToken" not in client.list_objects_v2.call_args_list[0].kwargs

        second = do_list_objects(
            client,
            "bucket",
            max_keys=2,
            continuation_token=first["next_continuation_token"],
        )
        assert [item["key"] for item in second["items"]] == ["c.txt"]
        assert second["returned_count"] == 1
        assert second["has_more"] is False
        assert second["next_continuation_token"] is None
        assert client.list_objects_v2.call_args_list[1].kwargs["ContinuationToken"] == "tok-page-2"


class TestGetObjectCap:
    def test_explicit_cap_rejects_oversized_body_without_full_read(self, client):
        body = FakeBody(b"12345")
        client.get_object.return_value = {"Body": body, "ContentType": "text/plain"}
        with pytest.raises(S3McpError) as exc_info:
            do_get_object(client, "bucket", "key", max_bytes=4)
        assert exc_info.value.code == "INVALID_INPUT"
        assert "exceeds" in str(exc_info.value)
        assert "S3_MAX_GET_BYTES" in str(exc_info.value)
        assert "presign_get" in str(exc_info.value)
        # Only cap+1 bytes were ever requested from the stream.
        assert body.read_amounts == [5]

    def test_runtime_cap_from_settings_is_enforced(self, client):
        body = FakeBody(b"12345")
        client.get_object.return_value = {"Body": body}
        runtime.set_max_get_bytes(4)
        try:
            with pytest.raises(S3McpError) as exc_info:
                do_get_object(client, "bucket", "key")
        finally:
            runtime.set_max_get_bytes(runtime.DEFAULT_MAX_GET_BYTES)
        assert exc_info.value.code == "INVALID_INPUT"
        assert body.read_amounts == [5]

    def test_content_length_precheck_skips_body_read(self, client):
        body = FakeBody(b"small")
        client.get_object.return_value = {"Body": body, "ContentLength": 9999}
        with pytest.raises(S3McpError) as exc_info:
            do_get_object(client, "bucket", "key", max_bytes=4)
        assert exc_info.value.code == "INVALID_INPUT"
        assert body.read_amounts == []

    def test_object_exactly_at_cap_is_allowed(self, client):
        client.get_object.return_value = {
            "Body": FakeBody(b"1234"),
            "ContentType": "text/plain",
        }
        result = do_get_object(client, "bucket", "key", max_bytes=4)
        assert result["size"] == 4
        assert result["text"] == "1234"

    def test_invalid_cap_rejected_before_boto_call(self, client):
        with pytest.raises(S3McpError) as exc_info:
            do_get_object(client, "bucket", "key", max_bytes=0)
        assert exc_info.value.code == "INVALID_INPUT"
        client.get_object.assert_not_called()
