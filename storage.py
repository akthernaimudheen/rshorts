"""storage.py — private object storage for user media.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

WHAT THIS REPLACES
------------------
Upstream mounted the whole output directory at ``/videos`` with StaticFiles.
Every tenant's rendered clips were readable by anyone who could guess or
observe a path, with no authentication and no ownership check. That is
disqualifying for a product people pay for, so the mount is gone and all media
now moves through this module.

DESIGN
------
* ``StorageBackend`` is the interface. ``LocalFilesystemBackend`` is the beta
  implementation; an S3-compatible backend can be added without touching call
  sites, which is why nothing outside this file ever sees a filesystem path.
* **Keys are opaque and unguessable** (32 bytes of URL-safe randomness). A key
  is never derived from the filename, the user id or the job id — derived keys
  leak structure and invite enumeration.
* **Reads are authorised elsewhere.** This module refuses to be a security
  boundary on its own: the API checks ownership, then asks for bytes. The
  signed-URL helper exists for short-lived, single-purpose links.
* **Filenames are display data only.** What the user called their file is
  sanitised and used for the Content-Disposition name; it never touches disk.
"""

import hashlib
import hmac
import mimetypes
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

# --------------------------------------------------------------------------- #
# limits + accepted types
# --------------------------------------------------------------------------- #

# Only formats the pipeline can actually decode. An allow-list, not a
# deny-list: a deny-list is a promise to keep up with every new container.
ALLOWED_UPLOAD_TYPES = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/webm": ".webm",
    "video/x-msvideo": ".avi",
    "video/mpeg": ".mpeg",
}

ALLOWED_UPLOAD_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".mpeg",
                             ".mpg", ".m4v"}

# Magic-number prefixes. Content-Type is caller-supplied and trivially forged,
# so the bytes get a look too.
_MAGIC_SIGNATURES = (
    (4, b"ftyp", 4),        # ISO-BMFF (mp4/mov/m4v): 'ftyp' at offset 4
    (0, b"\x1a\x45\xdf\xa3", 0),   # Matroska / WebM (EBML)
    (0, b"RIFF", 0),        # AVI
    (0, b"\x00\x00\x01\xba", 0),   # MPEG program stream
    (0, b"\x00\x00\x01\xb3", 0),   # MPEG video stream
)

MAX_UPLOAD_BYTES = int(os.environ.get("BETA_MAX_UPLOAD_BYTES",
                                      str(2 * 1024 ** 3)))
MAX_DOWNLOAD_NAME = 120


class StorageError(Exception):
    pass


class UnsupportedMedia(StorageError):
    pass


# --------------------------------------------------------------------------- #
# naming + validation
# --------------------------------------------------------------------------- #

_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]")
_DOTS = re.compile(r"\.{2,}")


def new_storage_key() -> str:
    """Opaque, unguessable, never derived from user data."""
    return secrets.token_urlsafe(32)


def safe_display_name(name: str, fallback: str = "video.mp4") -> str:
    """Sanitise a user-supplied filename for display and Content-Disposition.

    Strips any directory component first: a name like ``../../etc/passwd`` or
    ``C:\\Windows\\x.mp4`` must not survive as a path, even though we never use
    it as one."""
    if not name:
        return fallback
    name = name.replace("\\", "/").split("/")[-1]
    name = _UNSAFE.sub("_", name).strip(" .")
    name = _DOTS.sub(".", name)
    if not name:
        return fallback
    return name[:MAX_DOWNLOAD_NAME]


def looks_like_supported_video(head: bytes) -> bool:
    """Cheap magic-number check on the first bytes of an upload."""
    if not head or len(head) < 12:
        return False
    for offset, sig, _ in _MAGIC_SIGNATURES:
        if head[offset:offset + len(sig)] == sig:
            return True
    return False


def validate_upload(*, filename: str, content_type: str | None,
                    size_bytes: int, head: bytes | None = None) -> str:
    """Returns the normalised content type, or raises UnsupportedMedia."""
    if size_bytes <= 0:
        raise UnsupportedMedia("The file is empty.")
    if size_bytes > MAX_UPLOAD_BYTES:
        raise UnsupportedMedia(
            f"Maximum upload size is {MAX_UPLOAD_BYTES // (1024**3)} GB.")

    ext = Path(safe_display_name(filename)).suffix.lower()
    ct = (content_type or "").split(";")[0].strip().lower()

    if ct and ct not in ALLOWED_UPLOAD_TYPES and ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise UnsupportedMedia("That file type is not supported.")
    if not ct and ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise UnsupportedMedia("That file type is not supported.")

    # The declared type is a hint; the bytes are the evidence.
    if head is not None and not looks_like_supported_video(head):
        raise UnsupportedMedia("That file does not look like a video.")

    if ct in ALLOWED_UPLOAD_TYPES:
        return ct
    guessed, _ = mimetypes.guess_type(f"x{ext}")
    return guessed or "application/octet-stream"


# --------------------------------------------------------------------------- #
# backend interface
# --------------------------------------------------------------------------- #

@dataclass
class StoredObject:
    key: str
    size_bytes: int
    content_type: str


class StorageBackend:
    """Everything the app needs from storage. Implement this to move to S3."""

    def write_stream(self, key: str, chunks, content_type: str) -> StoredObject:
        raise NotImplementedError

    def import_file(self, key: str, source_path: str, content_type: str
                    ) -> StoredObject:
        raise NotImplementedError

    def open_stream(self, key: str):
        raise NotImplementedError

    def local_path(self, key: str) -> str | None:
        """Path for ffmpeg to read directly, or None if the backend has no
        local file. Callers must tolerate None and fall back to streaming."""
        raise NotImplementedError

    def size(self, key: str) -> int:
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        raise NotImplementedError

    def delete(self, key: str) -> bool:
        raise NotImplementedError

    def presigned_download_url(self, key: str, expires_in_seconds: int = 3600,
                               display_name: str | None = None) -> str | None:
        """Generate direct presigned download URL if supported by backend, else None."""
        return None


class LocalFilesystemBackend(StorageBackend):
    """Private directory on the API/worker host.

    Not web-served: nothing maps a URL onto this tree. Files are fanned out
    two levels by key prefix so one directory does not accumulate millions of
    entries."""

    def __init__(self, root: str | None = None):
        self.root = Path(root or os.environ.get(
            "STORAGE_ROOT", "./private_storage")).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        # Keys are our own token_urlsafe output; reject anything else outright
        # rather than trying to sanitise a caller-supplied path.
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
            raise StorageError("Invalid storage key.")
        return self.root / key[:2] / key[2:4] / key

    def write_stream(self, key, chunks, content_type) -> StoredObject:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp name and rename, so an interrupted upload never
        # leaves a half file that looks complete.
        tmp = path.with_suffix(".partial")
        total = 0
        try:
            with open(tmp, "wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_UPLOAD_BYTES:
                        raise UnsupportedMedia("Upload exceeds the size limit.")
                    fh.write(chunk)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return StoredObject(key=key, size_bytes=total, content_type=content_type)

    def import_file(self, key, source_path, content_type) -> StoredObject:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, path)
        return StoredObject(key=key, size_bytes=path.stat().st_size,
                            content_type=content_type)

    def open_stream(self, key):
        path = self._path(key)
        if not path.exists():
            raise StorageError("Object not found.")
        return open(path, "rb")

    def local_path(self, key):
        path = self._path(key)
        return str(path) if path.exists() else None

    def size(self, key) -> int:
        path = self._path(key)
        return path.stat().st_size if path.exists() else 0

    def exists(self, key) -> bool:
        return self._path(key).exists()

    def delete(self, key) -> bool:
        path = self._path(key)
        if not path.exists():
            return False
        path.unlink()
        # Tidy now-empty fan-out directories; ignore races.
        for parent in (path.parent, path.parent.parent):
            try:
                parent.rmdir()
            except OSError:
                break
        return True


_backend: StorageBackend | None = None




class S3StorageBackend(StorageBackend):
    """S3-compatible private object storage (Cloudflare R2 / AWS S3).

    Zero egress costs with Cloudflare R2. Media objects remain private and
    are accessible either via authenticated streaming or short-lived presigned URLs.
    """

    def __init__(
        self,
        endpoint_url: str | None = None,
        bucket: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        region: str | None = None,
    ):
        self.endpoint_url = endpoint_url or os.environ.get("S3_ENDPOINT_URL") or os.environ.get("AWS_S3_ENDPOINT_URL")
        self.bucket = bucket or os.environ.get("S3_BUCKET") or os.environ.get("AWS_S3_BUCKET")
        self.access_key_id = access_key_id or os.environ.get("S3_ACCESS_KEY_ID") or os.environ.get("AWS_ACCESS_KEY_ID") or os.environ.get("AWS_ACCESS_KEY")
        self.secret_access_key = secret_access_key or os.environ.get("S3_SECRET_ACCESS_KEY") or os.environ.get("AWS_SECRET_ACCESS_KEY") or os.environ.get("AWS_SECRET_KEY")
        self.region = region or os.environ.get("S3_REGION") or os.environ.get("AWS_REGION") or "auto"

        if not self.bucket:
            raise StorageError("S3 configuration error: S3_BUCKET is required when STORAGE_BACKEND=s3.")
        if not self.access_key_id or not self.secret_access_key:
            raise StorageError("S3 configuration error: S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY are required.")

        try:
            import boto3
            from botocore.config import Config
            from botocore.exceptions import ClientError
        except ImportError as err:
            raise StorageError("boto3 is required for S3StorageBackend.") from err

        self.ClientError = ClientError
        self.s3 = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key_id,
            aws_secret_access_key=self.secret_access_key,
            region_name=self.region,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
        )

    def _validate_key(self, key: str):
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
            raise StorageError("Invalid storage key.")

    def write_stream(self, key: str, chunks, content_type: str) -> StoredObject:
        self._validate_key(key)
        import tempfile
        tmp = tempfile.NamedTemporaryFile(prefix="s3-upload-", delete=False)
        total = 0
        try:
            for chunk in chunks:
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise UnsupportedMedia("Upload exceeds the size limit.")
                tmp.write(chunk)
            tmp.flush()
            tmp.close()

            self.s3.upload_file(
                tmp.name,
                self.bucket,
                key,
                ExtraArgs={"ContentType": content_type or "application/octet-stream"},
            )
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

        return StoredObject(key=key, size_bytes=total, content_type=content_type)

    def import_file(self, key: str, source_path: str, content_type: str) -> StoredObject:
        self._validate_key(key)
        if not os.path.exists(source_path):
            raise StorageError(f"Source file not found: {source_path}")
        size = os.path.getsize(source_path)
        self.s3.upload_file(
            source_path,
            self.bucket,
            key,
            ExtraArgs={"ContentType": content_type or "application/octet-stream"},
        )
        return StoredObject(key=key, size_bytes=size, content_type=content_type)

    def open_stream(self, key: str):
        self._validate_key(key)
        try:
            resp = self.s3.get_object(Bucket=self.bucket, Key=key)
            return resp["Body"]
        except self.ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404"):
                raise StorageError("Object not found.") from exc
            raise StorageError(f"S3 get_object failed: {exc}") from exc

    def local_path(self, key: str) -> str | None:
        """Remote storage has no local path. Callers must stream or download."""
        self._validate_key(key)
        return None

    def size(self, key: str) -> int:
        self._validate_key(key)
        try:
            resp = self.s3.head_object(Bucket=self.bucket, Key=key)
            return int(resp.get("ContentLength", 0))
        except self.ClientError:
            return 0

    def exists(self, key: str) -> bool:
        self._validate_key(key)
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except self.ClientError:
            return False

    def delete(self, key: str) -> bool:
        self._validate_key(key)
        if not self.exists(key):
            return False
        try:
            self.s3.delete_object(Bucket=self.bucket, Key=key)
            return True
        except self.ClientError:
            return False

    def presigned_download_url(self, key: str, expires_in_seconds: int = 3600,
                               display_name: str | None = None) -> str | None:
        self._validate_key(key)
        params = {"Bucket": self.bucket, "Key": key}
        if display_name:
            safe = safe_display_name(display_name)
            params["ResponseContentDisposition"] = f'attachment; filename="{safe}"'
        try:
            return self.s3.generate_presigned_url("get_object", Params=params, ExpiresIn=expires_in_seconds)
        except Exception:
            return None



def backend() -> StorageBackend:
    global _backend
    if _backend is None:
        kind = os.environ.get("STORAGE_BACKEND", "local").strip().lower()
        if kind == "local":
            _backend = LocalFilesystemBackend()
        elif kind == "s3":
            _backend = S3StorageBackend()
        else:
            # Deliberately explicit: silently falling back to local storage in
            # production would scatter customer media across ephemeral disks.
            raise StorageError(
                f"STORAGE_BACKEND={kind!r} is not implemented. Set STORAGE_BACKEND=local "
                f"or STORAGE_BACKEND=s3.")
    return _backend


def reset_backend_for_tests(new_backend: StorageBackend | None = None):
    global _backend
    _backend = new_backend


# --------------------------------------------------------------------------- #
# short-lived signed links
# --------------------------------------------------------------------------- #

def _signing_key() -> bytes:
    key = os.environ.get("DOWNLOAD_SIGNING_KEY", "").strip()
    if not key:
        if os.environ.get("APP_ENV", "development").lower() == "production":
            raise StorageError(
                "DOWNLOAD_SIGNING_KEY is required in production.")
        key = "dev-only-download-signing-key"
    return key.encode("utf-8")


DEFAULT_LINK_TTL = int(os.environ.get("DOWNLOAD_LINK_TTL_SECONDS", "300"))


def sign_download(asset_id: str, user_id: str, ttl: int = DEFAULT_LINK_TTL
                  ) -> tuple[str, int]:
    """(signature, expiry). Bound to BOTH the asset and the user, so a link
    handed to someone else does not authorise them."""
    expires = int(time.time()) + max(30, ttl)
    payload = f"{asset_id}:{user_id}:{expires}".encode("utf-8")
    sig = hmac.new(_signing_key(), payload, hashlib.sha256).hexdigest()
    return sig, expires


def verify_download(asset_id: str, user_id: str, expires: int, signature: str
                    ) -> bool:
    if not signature or int(expires) < int(time.time()):
        return False
    payload = f"{asset_id}:{user_id}:{int(expires)}".encode("utf-8")
    expected = hmac.new(_signing_key(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


# --------------------------------------------------------------------------- #
# housekeeping
# --------------------------------------------------------------------------- #

def sweep_partials(older_than_seconds: int = 3600) -> int:
    """Remove abandoned .partial files from interrupted uploads."""
    b = backend()
    if not isinstance(b, LocalFilesystemBackend):
        return 0
    cutoff = time.time() - older_than_seconds
    removed = 0
    for partial in b.root.rglob("*.partial"):
        try:
            if partial.stat().st_mtime < cutoff:
                partial.unlink()
                removed += 1
        except OSError:
            continue
    return removed
