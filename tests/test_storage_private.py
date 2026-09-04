"""Private storage: keys, validation, signed links, cleanup.

FIRST-PARTY TEST. The upstream build served every tenant's media from a public
StaticFiles mount; these cover the properties that replaced it.
"""

import time

import pytest

import storage


@pytest.fixture()
def backend(tmp_path):
    b = storage.LocalFilesystemBackend(root=str(tmp_path / "store"))
    storage.reset_backend_for_tests(b)
    yield b
    storage.reset_backend_for_tests(None)


MP4_HEAD = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00"


# --------------------------------------------------------------------------- #
# keys
# --------------------------------------------------------------------------- #

def test_keys_are_unguessable_and_unique():
    keys = {storage.new_storage_key() for _ in range(500)}
    assert len(keys) == 500
    assert all(len(k) >= 40 for k in keys)


def test_key_is_not_derived_from_user_data():
    """A key derived from a filename or user id leaks structure and invites
    enumeration."""
    a, b = storage.new_storage_key(), storage.new_storage_key()
    assert a != b


def test_backend_rejects_a_path_shaped_key(backend):
    for bad in ["../../etc/passwd", "a/b", "", "short", "x" * 200, "has space"]:
        with pytest.raises(storage.StorageError):
            backend._path(bad)


# --------------------------------------------------------------------------- #
# filename sanitisation
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("raw,expected_absent", [
    ("../../etc/passwd", "/"),
    (r"C:\Windows\System32\evil.mp4", "\\"),
    ("nul\x00byte.mp4", "\x00"),
])
def test_display_name_strips_path_and_control_characters(raw, expected_absent):
    safe = storage.safe_display_name(raw)
    assert expected_absent not in safe


def test_display_name_falls_back_when_empty():
    assert storage.safe_display_name("") == "video.mp4"
    assert storage.safe_display_name("...") == "video.mp4"


def test_display_name_is_length_bounded():
    assert len(storage.safe_display_name("a" * 500 + ".mp4")) <= 120


# --------------------------------------------------------------------------- #
# upload validation
# --------------------------------------------------------------------------- #

def test_accepts_a_real_mp4():
    ct = storage.validate_upload(filename="clip.mp4", content_type="video/mp4",
                                 size_bytes=1024, head=MP4_HEAD)
    assert ct == "video/mp4"


def test_rejects_empty_file():
    with pytest.raises(storage.UnsupportedMedia):
        storage.validate_upload(filename="a.mp4", content_type="video/mp4",
                                size_bytes=0)


def test_rejects_oversize_file():
    with pytest.raises(storage.UnsupportedMedia):
        storage.validate_upload(filename="a.mp4", content_type="video/mp4",
                                size_bytes=storage.MAX_UPLOAD_BYTES + 1)


def test_rejects_non_video_type():
    with pytest.raises(storage.UnsupportedMedia):
        storage.validate_upload(filename="a.exe",
                                content_type="application/x-msdownload",
                                size_bytes=1024)


def test_declared_video_type_does_not_beat_the_bytes():
    """Content-Type is caller-supplied and trivially forged, so a payload that
    is not actually a video must be refused even when it claims to be one."""
    with pytest.raises(storage.UnsupportedMedia):
        storage.validate_upload(filename="totally.mp4",
                                content_type="video/mp4", size_bytes=4096,
                                head=b"MZ\x90\x00" + b"\x00" * 20)


def test_magic_check_accepts_known_containers():
    assert storage.looks_like_supported_video(MP4_HEAD)
    assert storage.looks_like_supported_video(b"\x1a\x45\xdf\xa3" + b"\x00" * 12)
    assert not storage.looks_like_supported_video(b"not a video at all")


# --------------------------------------------------------------------------- #
# round-trip + deletion
# --------------------------------------------------------------------------- #

def test_write_read_delete_round_trip(backend):
    key = storage.new_storage_key()
    obj = backend.write_stream(key, [b"abc", b"def"], "video/mp4")
    assert obj.size_bytes == 6
    assert backend.exists(key)
    with backend.open_stream(key) as fh:
        assert fh.read() == b"abcdef"
    assert backend.delete(key) is True
    assert backend.exists(key) is False
    assert backend.delete(key) is False


def test_interrupted_write_leaves_no_readable_object(backend):
    """A failed upload must not leave something that looks complete."""
    key = storage.new_storage_key()

    def exploding():
        yield b"partial data"
        raise RuntimeError("connection dropped")

    with pytest.raises(RuntimeError):
        backend.write_stream(key, exploding(), "video/mp4")
    assert backend.exists(key) is False


def test_oversize_stream_is_cut_off(backend, monkeypatch):
    monkeypatch.setattr(storage, "MAX_UPLOAD_BYTES", 10)
    key = storage.new_storage_key()
    with pytest.raises(storage.UnsupportedMedia):
        backend.write_stream(key, [b"x" * 50], "video/mp4")
    assert backend.exists(key) is False


def test_sweep_removes_stale_partials(backend):
    import os
    key = storage.new_storage_key()
    p = backend._path(key).with_suffix(".partial")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"abandoned")
    os.utime(p, (time.time() - 7200, time.time() - 7200))
    assert storage.sweep_partials(older_than_seconds=3600) == 1
    assert not p.exists()


def test_sweep_leaves_fresh_partials_alone(backend):
    key = storage.new_storage_key()
    p = backend._path(key).with_suffix(".partial")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"in flight")
    assert storage.sweep_partials(older_than_seconds=3600) == 0
    assert p.exists()


# --------------------------------------------------------------------------- #
# signed download links
# --------------------------------------------------------------------------- #

def test_signature_round_trips():
    sig, exp = storage.sign_download("asset-1", "user-1")
    assert storage.verify_download("asset-1", "user-1", exp, sig) is True


def test_signature_is_bound_to_the_user(monkeypatch):
    """Handing the link to someone else must not authorise them."""
    sig, exp = storage.sign_download("asset-1", "user-1")
    assert storage.verify_download("asset-1", "user-2", exp, sig) is False


def test_signature_is_bound_to_the_asset():
    sig, exp = storage.sign_download("asset-1", "user-1")
    assert storage.verify_download("asset-2", "user-1", exp, sig) is False


def test_expired_signature_is_refused():
    sig, _ = storage.sign_download("asset-1", "user-1")
    assert storage.verify_download("asset-1", "user-1",
                                   int(time.time()) - 5, sig) is False


def test_tampered_signature_is_refused():
    sig, exp = storage.sign_download("asset-1", "user-1")
    assert storage.verify_download("asset-1", "user-1", exp,
                                   "0" * len(sig)) is False
    assert storage.verify_download("asset-1", "user-1", exp, "") is False


# --------------------------------------------------------------------------- #
# configuration safety
# --------------------------------------------------------------------------- #

def test_unknown_backend_fails_loudly(monkeypatch):
    """Silently falling back to local disk in production would scatter customer
    media across ephemeral hosts."""
    storage.reset_backend_for_tests(None)
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    with pytest.raises(storage.StorageError):
        storage.backend()
    storage.reset_backend_for_tests(None)


def test_production_requires_a_signing_key(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "")
    with pytest.raises(storage.StorageError):
        storage.sign_download("a", "u")
