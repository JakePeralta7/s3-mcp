import base64
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from s3_mcp import runtime
from s3_mcp.helpers.buckets import do_create_bucket, do_delete_bucket, do_list_buckets
from s3_mcp.helpers.objects import (
    do_copy_object,
    do_delete_object,
    do_get_object,
    do_list_objects,
    do_presign_get,
    do_presign_put,
    do_put_object,
    do_stat_object,
)
from s3_mcp.runtime import S3McpError


class FakeBody:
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
    yield c
    runtime.set_client(None)
    runtime.set_read_only(False)


NOW = datetime(2026, 8, 21, tzinfo=UTC)


class TestListBuckets:
    def test_shape(self, client):
        client.list_buckets.return_value = {
            "Buckets": [
                {"Name": "a", "CreationDate": NOW},
                {"Name": "b"},
            ]
        }
        result = do_list_buckets(client)
        assert result["items"] == [
            {"name": "a", "creation_date": NOW.isoformat()},
            {"name": "b"},
        ]
        assert result["total_count"] == 2
        assert result["returned_count"] == 2
        assert result["has_more"] is False
        assert result["next_page"] is None
        assert isinstance(result["query_id"], str) and result["query_id"]
        assert set(result) == {
            "items",
            "total_count",
            "returned_count",
            "has_more",
            "next_page",
            "query_id",
        }

    def test_client_error_wrapped_coded(self, client):
        client.list_buckets.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "ListBuckets"
        )
        with pytest.raises(S3McpError) as exc_info:
            do_list_buckets(client)
        assert exc_info.value.code == "FORBIDDEN"
        assert "AccessDenied: nope" in str(exc_info.value)
        assert isinstance(exc_info.value.__cause__, ClientError)


class TestListObjects:
    def test_shape(self, client):
        client.list_objects_v2.return_value = {
            "Contents": [{"Key": "dir/a.txt", "Size": 3, "LastModified": NOW, "ETag": '"abc"'}],
            "IsTruncated": True,
            "NextContinuationToken": "tok-next",
        }
        result = do_list_objects(client, "bucket", prefix="dir/", max_keys=10)
        assert result["bucket"] == "bucket"
        assert result["prefix"] == "dir/"
        assert result["items"] == [
            {
                "key": "dir/a.txt",
                "size": 3,
                "last_modified": NOW.isoformat(),
                "etag": '"abc"',
            }
        ]
        assert result["has_more"] is True
        assert result["next_continuation_token"] == "tok-next"
        assert result["returned_count"] == 1
        assert result["total_count"] is None
        assert isinstance(result["query_id"], str) and result["query_id"]
        kwargs = client.list_objects_v2.call_args.kwargs
        assert kwargs == {"Bucket": "bucket", "Prefix": "dir/", "MaxKeys": 10}

    def test_max_keys_clamped(self, client):
        client.list_objects_v2.return_value = {}
        do_list_objects(client, "bucket", max_keys=5000)
        assert client.list_objects_v2.call_args.kwargs["MaxKeys"] == 1000
        do_list_objects(client, "bucket", max_keys=0)
        assert client.list_objects_v2.call_args.kwargs["MaxKeys"] == 1


class TestGetObject:
    def test_utf8_text(self, client):
        client.get_object.return_value = {
            "Body": FakeBody("héllo".encode()),
            "ContentType": "text/plain",
        }
        result = do_get_object(client, "bucket", "key")
        assert result == {
            "bucket": "bucket",
            "key": "key",
            "encoding": "utf-8",
            "content_type": "text/plain",
            "size": 6,
            "text": "héllo",
        }

    def test_binary_base64(self, client):
        raw = bytes(range(256))
        client.get_object.return_value = {
            "Body": FakeBody(raw),
            "ContentType": "application/octet-stream",
        }
        result = do_get_object(client, "bucket", "key")
        assert result["encoding"] == "base64"
        assert base64.b64decode(result["base64"]) == raw
        assert result["size"] == 256
        assert "text" not in result

    def test_missing_content_type_defaults(self, client):
        client.get_object.return_value = {"Body": FakeBody(b"x")}
        result = do_get_object(client, "bucket", "key")
        assert result["content_type"] == "application/octet-stream"


class TestStatObject:
    def test_shape(self, client):
        client.head_object.return_value = {
            "ContentLength": 42,
            "ContentType": "application/json",
            "ETag": '"e"',
            "LastModified": NOW,
        }
        result = do_stat_object(client, "bucket", "key")
        assert result == {
            "bucket": "bucket",
            "key": "key",
            "size": 42,
            "etag": '"e"',
            "last_modified": NOW.isoformat(),
            "content_type": "application/json",
        }


class TestPresign:
    def test_get(self, client):
        client.generate_presigned_url.return_value = "https://signed"
        result = do_presign_get(client, "bucket", "key", 60)
        assert result == {
            "url": "https://signed",
            "bucket": "bucket",
            "key": "key",
            "expires_s": 60,
            "method": "get_object",
        }
        args, kwargs = client.generate_presigned_url.call_args
        assert args[0] == "get_object"
        assert kwargs["Params"] == {"Bucket": "bucket", "Key": "key"}
        assert kwargs["ExpiresIn"] == 60

    def test_put(self, client):
        client.generate_presigned_url.return_value = "https://signed"
        result = do_presign_put(client, "bucket", "key", 30)
        assert result["url"] == "https://signed"
        assert result["method"] == "put_object"
        assert result["expires_s"] == 30
        assert client.generate_presigned_url.call_args.args[0] == "put_object"

    @pytest.mark.parametrize("expires_s", [0, -5, 604801])
    def test_out_of_range_raises_coded(self, client, expires_s):
        with pytest.raises(S3McpError) as exc_info:
            do_presign_get(client, "bucket", "key", expires_s)
        assert exc_info.value.code == "INVALID_INPUT"
        assert "expires_s" in str(exc_info.value)


class TestPutObject:
    def test_text_body_encoded_utf8(self, client):
        result = do_put_object(client, "bucket", "key", "héllo")
        kwargs = client.put_object.call_args.kwargs
        assert kwargs["Body"] == "héllo".encode()
        assert result["size"] == 6

    def test_base64_decoded(self, client):
        raw = b"\x00\x01\xff"
        body = base64.b64encode(raw).decode()
        result = do_put_object(client, "bucket", "key", body, base64=True)
        assert client.put_object.call_args.kwargs["Body"] == raw
        assert result["size"] == 3

    def test_invalid_base64_raises_coded(self, client):
        with pytest.raises(S3McpError) as exc_info:
            do_put_object(client, "bucket", "key", "!!!not-b64!!!", base64=True)
        assert exc_info.value.code == "INVALID_INPUT"


class TestDeleteAndCopy:
    def test_delete_object(self, client):
        result = do_delete_object(client, "bucket", "key", confirm=True)
        client.delete_object.assert_called_once_with(Bucket="bucket", Key="key")
        assert result["deleted"] is True

    def test_delete_bucket(self, client):
        result = do_delete_bucket(client, "bucket", confirm=True)
        client.delete_bucket.assert_called_once_with(Bucket="bucket")
        assert result["deleted"] is True

    def test_copy_object_source_mapping(self, client):
        result = do_copy_object(client, "src", "a.txt", "dst", "b.txt")
        client.copy_object.assert_called_once_with(
            Bucket="dst", Key="b.txt", CopySource={"Bucket": "src", "Key": "a.txt"}
        )
        assert result["copied"] is True


class TestCreateBucket:
    def test_us_east_1_no_constraint(self, client):
        do_create_bucket(client, "bucket", "us-east-1")
        client.create_bucket.assert_called_once_with(Bucket="bucket")

    def test_other_region_adds_constraint(self, client):
        do_create_bucket(client, "bucket", "eu-west-1")
        client.create_bucket.assert_called_once_with(
            Bucket="bucket",
            CreateBucketConfiguration={"LocationConstraint": "eu-west-1"},
        )


class TestErrorWrapping:
    def test_boto_core_error_wrapped_coded(self, client):
        from botocore.exceptions import EndpointConnectionError

        client.list_objects_v2.side_effect = EndpointConnectionError(endpoint_url="http://x")
        with pytest.raises(S3McpError) as exc_info:
            do_list_objects(client, "bucket")
        assert exc_info.value.code == "UPSTREAM_ERROR"

    def test_os_error_wrapped_coded(self, client):
        client.list_buckets.side_effect = OSError("connection reset")
        with pytest.raises(S3McpError) as exc_info:
            do_list_buckets(client)
        assert exc_info.value.code == "UPSTREAM_ERROR"
        assert "connection reset" in str(exc_info.value)

    def test_client_error_cause_not_double_wrapped(self, client):
        client.list_buckets.side_effect = ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "ListBuckets"
        )
        with pytest.raises(S3McpError) as exc_info:
            do_list_buckets(client)
        assert exc_info.value.code == "NOT_FOUND"
        assert isinstance(exc_info.value.__cause__, ClientError)
        assert not isinstance(exc_info.value.__cause__, S3McpError)

    def test_write_blocked_in_read_only_mode(self, client):
        runtime.set_read_only(True)
        try:
            with pytest.raises(S3McpError) as exc_info:
                do_put_object(client, "bucket", "key", "data")
            assert exc_info.value.code == "READ_ONLY"
        finally:
            runtime.set_read_only(False)

    def test_unwired_client_fails_loudly(self, client):
        runtime.set_client(None)
        with pytest.raises(S3McpError) as exc_info:
            runtime.get_client()
        assert exc_info.value.code == "CONFIG_ERROR"
