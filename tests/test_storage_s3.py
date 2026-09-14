"""Unit tests for S3StorageBackend (Cloudflare R2 / AWS S3)."""

from unittest.mock import MagicMock, patch
import io
import os
import pytest
from botocore.exceptions import ClientError

import storage


@pytest.fixture
def mock_s3_client():
    client = MagicMock()
    # default head_object succeeds
    client.head_object.return_value = {"ContentLength": 1024}
    return client


@pytest.fixture
def s3_backend(mock_s3_client, monkeypatch):
    with patch("boto3.client", return_value=mock_s3_client):
        backend = storage.S3StorageBackend(
            endpoint_url="https://r2.example.com",
            bucket="test-bucket",
            access_key_id="test-key",
            secret_access_key="test-secret",
            region="auto",
        )
    return backend


def test_s3_init_requires_bucket():
    with pytest.raises(storage.StorageError, match="S3_BUCKET is required"):
        storage.S3StorageBackend(bucket="", access_key_id="k", secret_access_key="s")


def test_s3_init_requires_credentials():
    with pytest.raises(storage.StorageError, match="S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY are required"):
        storage.S3StorageBackend(bucket="my-bucket", access_key_id="", secret_access_key="")


def test_s3_rejects_invalid_keys(s3_backend):
    for bad in ["../../evil.mp4", "a/b", "has space", "short"]:
        with pytest.raises(storage.StorageError, match="Invalid storage key"):
            s3_backend.exists(bad)
        with pytest.raises(storage.StorageError, match="Invalid storage key"):
            s3_backend.local_path(bad)


def test_s3_local_path_is_always_none(s3_backend):
    key = storage.new_storage_key()
    assert s3_backend.local_path(key) is None


def test_s3_exists_and_size(s3_backend, mock_s3_client):
    key = storage.new_storage_key()
    mock_s3_client.head_object.return_value = {"ContentLength": 2048}
    assert s3_backend.exists(key) is True
    assert s3_backend.size(key) == 2048

    mock_s3_client.head_object.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
    )
    assert s3_backend.exists(key) is False
    assert s3_backend.size(key) == 0


def test_s3_import_file(s3_backend, mock_s3_client, tmp_path):
    key = storage.new_storage_key()
    src = tmp_path / "test.mp4"
    src.write_bytes(b"dummy video data")

    res = s3_backend.import_file(key, str(src), "video/mp4")
    assert res.key == key
    assert res.size_bytes == len(b"dummy video data")
    assert res.content_type == "video/mp4"

    mock_s3_client.upload_file.assert_called_once_with(
        str(src),
        "test-bucket",
        key,
        ExtraArgs={"ContentType": "video/mp4"},
    )


def test_s3_write_stream(s3_backend, mock_s3_client):
    key = storage.new_storage_key()
    chunks = [b"chunk1", b"chunk2", b"chunk3"]

    res = s3_backend.write_stream(key, chunks, "video/mp4")
    assert res.key == key
    assert res.size_bytes == len(b"chunk1chunk2chunk3")
    assert mock_s3_client.upload_file.called


def test_s3_open_stream(s3_backend, mock_s3_client):
    key = storage.new_storage_key()
    mock_body = MagicMock()
    mock_s3_client.get_object.return_value = {"Body": mock_body}

    body = s3_backend.open_stream(key)
    assert body == mock_body
    mock_s3_client.get_object.assert_called_once_with(Bucket="test-bucket", Key=key)


def test_s3_open_stream_not_found(s3_backend, mock_s3_client):
    key = storage.new_storage_key()
    mock_s3_client.get_object.side_effect = ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist."}},
        "GetObject",
    )
    with pytest.raises(storage.StorageError, match="Object not found"):
        s3_backend.open_stream(key)


def test_s3_delete(s3_backend, mock_s3_client):
    key = storage.new_storage_key()
    mock_s3_client.head_object.return_value = {"ContentLength": 100}
    assert s3_backend.delete(key) is True
    mock_s3_client.delete_object.assert_called_once_with(Bucket="test-bucket", Key=key)


def test_s3_presigned_url(s3_backend, mock_s3_client):
    key = storage.new_storage_key()
    mock_s3_client.generate_presigned_url.return_value = "https://r2.example.com/presigned-url"

    url = s3_backend.presigned_download_url(key, expires_in_seconds=1800, display_name="clip.mp4")
    assert url == "https://r2.example.com/presigned-url"
    mock_s3_client.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={"Bucket": "test-bucket", "Key": key, "ResponseContentDisposition": 'attachment; filename="clip.mp4"'},
        ExpiresIn=1800,
    )


def test_storage_backend_factory_s3(monkeypatch):
    storage.reset_backend_for_tests(None)
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_BUCKET", "prod-clips")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "key123")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "sec456")
    monkeypatch.setenv("S3_ENDPOINT_URL", "https://r2.example.com")

    with patch("boto3.client"):
        b = storage.backend()
        assert isinstance(b, storage.S3StorageBackend)
        assert b.bucket == "prod-clips"

    storage.reset_backend_for_tests(None)
