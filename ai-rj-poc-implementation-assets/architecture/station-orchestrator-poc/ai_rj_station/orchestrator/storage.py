"""Media storage (ENG-098): the music library and rendered segments, on the local filesystem (default)
or in S3 / MinIO with a local SSD cache that playout reads from.

Objects are addressed by a relative POSIX key that mirrors the DATA_DIR layout ("music/x.flac",
"rendered/171..._link_x.flac"), so local mode is exactly today's behaviour (key -> DATA_DIR/key) and
`key_for(path)` maps any file under DATA_DIR (or the cache) back to its key.

    STORAGE_BACKEND=local   (default) files live in STORAGE_ROOT (default DATA_DIR)
    STORAGE_BACKEND=s3      S3_BUCKET (default airj-media); S3_BUCKET_<TOP> overrides the bucket for keys
                            under <top>/ (e.g. S3_BUCKET_RENDERED=airj-rendered); S3_ENDPOINT_URL for MinIO
                            (http://minio:9000); S3_REGION (us-east-1); S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY
                            (or *_FILE secrets, else the standard AWS credential chain); S3_PREFIX (optional
                            key prefix inside the bucket); STORAGE_CACHE_DIR (default DATA_DIR/objcache).

Playout never streams from S3: `get_local_path(key)` downloads into the cache (atomically) and returns
a path Liquidsoap can read (the cache is under DATA_DIR, which Liquidsoap mounts). `put` uploads and
leaves the file in the cache, so a freshly rendered segment is pushed without a round trip.
boto3 is imported lazily: it is only needed with STORAGE_BACKEND=s3.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from pathlib import Path, PurePosixPath
from typing import Iterable

from paths import data_dir, secret, storage_cache_dir

log = logging.getLogger("storage")


def normalize_key(key) -> str:
    k = PurePosixPath(str(key).replace("\\", "/")).as_posix().lstrip("/")
    if not k or k == "." or any(part == ".." for part in PurePosixPath(k).parts):
        raise ValueError(f"bad storage key {key!r}")
    return k


class Storage:
    """Interface shared by both backends."""
    name = "base"
    root: Path              # local directory whose layout mirrors the keys (data dir or cache)

    def put(self, key, src) -> str:                       # src: path or bytes; returns the normalised key
        raise NotImplementedError

    def get_local_path(self, key) -> Path:                # readable local file (downloaded if needed)
        raise NotImplementedError

    def exists(self, key) -> bool:
        raise NotImplementedError

    def delete(self, key) -> None:
        raise NotImplementedError

    def list(self, prefix: str = "") -> list[str]:        # keys under prefix, sorted
        raise NotImplementedError

    # ---- shared helpers ------------------------------------------------------------ #

    def key_for(self, path) -> str:
        """Key of a file under this storage's root (or DATA_DIR), e.g. /data/rendered/x.flac -> rendered/x.flac."""
        p = Path(path).resolve()
        for base in (self.root, data_dir()):
            try:
                return normalize_key(p.relative_to(Path(base).resolve()).as_posix())
            except ValueError:
                continue
        raise ValueError(f"{path} is not under {self.root} or DATA_DIR; pass an explicit key")

    def publish(self, path, key=None) -> Path:
        """Store a locally produced file (e.g. a rendered segment) and return the path to push to
        Liquidsoap. Local backend: no copy when the file is already in place."""
        k = normalize_key(key) if key is not None else self.key_for(path)
        self.put(k, Path(path))
        return self.get_local_path(k)

    def fetch_prefix(self, prefix: str, suffixes: Iterable[str] | None = None) -> Path:
        """Make every object under `prefix` (optionally only these suffixes) available locally and return
        the local directory that mirrors it (for scan_library on a bucket)."""
        sfx = {s.lower() for s in suffixes} if suffixes else None
        for k in self.list(prefix):
            if sfx is None or PurePosixPath(k).suffix.lower() in sfx:
                self.get_local_path(k)
        return self.root / normalize_key(prefix) if prefix else self.root


def _write_atomic(dst: Path, src) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix=f".{dst.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            if isinstance(src, (bytes, bytearray)):
                f.write(src)
            else:
                with open(src, "rb") as s:
                    shutil.copyfileobj(s, f)
        os.replace(tmp, dst)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class LocalStorage(Storage):
    name = "local"

    def __init__(self, root=None):
        self.root = Path(root) if root is not None else data_dir()

    def _path(self, key) -> Path:
        return self.root / normalize_key(key)

    def put(self, key, src) -> str:
        k = normalize_key(key)
        dst = self._path(k)
        if not isinstance(src, (bytes, bytearray)) and Path(src).resolve() == dst.resolve():
            return k                                   # already in place (rendered straight into DATA_DIR)
        _write_atomic(dst, src)
        return k

    def get_local_path(self, key) -> Path:
        p = self._path(key)
        if not p.is_file():
            raise FileNotFoundError(f"no object {normalize_key(key)!r} in {self.root}")
        return p

    def exists(self, key) -> bool:
        return self._path(key).is_file()

    def delete(self, key) -> None:
        self._path(key).unlink(missing_ok=True)

    def list(self, prefix: str = "") -> list[str]:
        base = self._path(prefix) if prefix else self.root
        if base.is_file():
            return [normalize_key(prefix)]
        if not base.is_dir():
            return []
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*")
                      if p.is_file() and not p.name.endswith(".part"))


def _not_found(e: Exception) -> bool:
    resp = getattr(e, "response", None) or {}
    code = str((resp.get("Error") or {}).get("Code", ""))
    status = (resp.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return code in ("404", "NoSuchKey", "NotFound") or status == 404


class S3Storage(Storage):
    """S3 / MinIO backend with a local read-through cache. `client` is any object with the boto3 S3
    client methods used here (upload_file, put_object, download_file, head_object, delete_object,
    get_paginator('list_objects_v2')); by default a boto3 client is created from the settings."""
    name = "s3"

    def __init__(self, bucket: str, *, cache_dir=None, endpoint_url: str | None = None, region: str | None = None,
                 access_key: str | None = None, secret_key: str | None = None, prefix: str = "",
                 bucket_overrides: dict[str, str] | None = None, client=None):
        self.bucket, self.prefix = bucket, prefix.strip("/")
        self.bucket_overrides = {k.lower(): v for k, v in (bucket_overrides or {}).items()}
        self.root = Path(cache_dir) if cache_dir is not None else storage_cache_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if client is None:
            try:
                import boto3
            except ImportError as e:                   # pragma: no cover - depends on the environment
                raise RuntimeError("STORAGE_BACKEND=s3 needs boto3 (pip install boto3)") from e
            client = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region or None,
                                  aws_access_key_id=access_key or None, aws_secret_access_key=secret_key or None)
        self.client = client

    def _loc(self, key) -> tuple[str, str, str]:
        k = normalize_key(key)
        top = k.split("/", 1)[0].lower()
        bucket = self.bucket_overrides.get(top, self.bucket)
        return k, bucket, f"{self.prefix}/{k}" if self.prefix else k

    def _cache_path(self, key: str) -> Path:
        return self.root / key

    def put(self, key, src) -> str:
        k, bucket, obj = self._loc(key)
        if isinstance(src, (bytes, bytearray)):
            self.client.put_object(Bucket=bucket, Key=obj, Body=bytes(src))
        else:
            self.client.upload_file(str(src), bucket, obj)
        cached = self._cache_path(k)
        if isinstance(src, (bytes, bytearray)) or Path(src).resolve() != cached.resolve():
            _write_atomic(cached, src)                 # keep a local copy: the next push needs no download
        return k

    def get_local_path(self, key) -> Path:
        k, bucket, obj = self._loc(key)
        dst = self._cache_path(k)
        if dst.is_file():
            os.utime(dst)                              # LRU signal for prune_cache
            return dst
        with self._lock:
            if dst.is_file():
                return dst
            dst.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix=f".{dst.name}.", suffix=".part")
            os.close(fd)
            try:
                self.client.download_file(bucket, obj, tmp)
                os.replace(tmp, dst)
            except Exception as e:
                Path(tmp).unlink(missing_ok=True)
                if _not_found(e):
                    raise FileNotFoundError(f"no object {k!r} in s3://{bucket}") from e
                raise
        return dst

    def exists(self, key) -> bool:
        k, bucket, obj = self._loc(key)
        try:
            self.client.head_object(Bucket=bucket, Key=obj)
            return True
        except Exception as e:
            if _not_found(e):
                return False
            raise

    def delete(self, key) -> None:
        k, bucket, obj = self._loc(key)
        self.client.delete_object(Bucket=bucket, Key=obj)
        self._cache_path(k).unlink(missing_ok=True)

    def list(self, prefix: str = "") -> list[str]:
        p = normalize_key(prefix) if prefix else ""
        top = p.split("/", 1)[0].lower() if p else ""
        bucket = self.bucket_overrides.get(top, self.bucket)
        full = "/".join(x for x in (self.prefix, p) if x)
        out = []
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=full):
            for obj in page.get("Contents") or []:
                key = obj["Key"]
                if self.prefix:
                    key = key[len(self.prefix) + 1:]
                if key and not key.endswith("/"):
                    out.append(key)
        return sorted(out)

    def prune_cache(self, max_bytes: int, keep: Iterable = ()) -> int:
        """Evict least-recently-used cached files until the cache is under `max_bytes`. Paths/keys in
        `keep` (queued or on air) are never evicted. Returns the number of files removed."""
        protected = set()
        for x in keep:
            try:
                protected.add(self._cache_path(normalize_key(x)).resolve() if not Path(str(x)).is_absolute()
                              else Path(x).resolve())
            except ValueError:
                pass
        files = [p for p in self.root.rglob("*") if p.is_file() and not p.name.endswith(".part")]
        total = sum(p.stat().st_size for p in files)
        removed = 0
        for p in sorted(files, key=lambda f: f.stat().st_mtime):
            if total <= max_bytes:
                break
            if p.resolve() in protected:
                continue
            size = p.stat().st_size
            p.unlink(missing_ok=True)
            total -= size
            removed += 1
        return removed


def from_env(env=None) -> Storage:
    """Build the configured backend (see module docstring for the variables)."""
    env = os.environ if env is None else env
    backend = (env.get("STORAGE_BACKEND") or "local").strip().lower()
    if backend in ("", "local", "fs", "file"):
        return LocalStorage(env.get("STORAGE_ROOT") or None)
    if backend not in ("s3", "minio"):
        raise ValueError(f"unknown STORAGE_BACKEND {backend!r} (local | s3)")
    overrides = {k[len("S3_BUCKET_"):]: v for k, v in env.items() if k.startswith("S3_BUCKET_") and v}
    return S3Storage(env.get("S3_BUCKET") or "airj-media", cache_dir=env.get("STORAGE_CACHE_DIR") or None,
                     endpoint_url=env.get("S3_ENDPOINT_URL") or None, region=env.get("S3_REGION") or "us-east-1",
                     access_key=secret("S3_ACCESS_KEY_ID") or None, secret_key=secret("S3_SECRET_ACCESS_KEY") or None,
                     prefix=env.get("S3_PREFIX", ""), bucket_overrides=overrides)


_default: Storage | None = None
_default_lock = threading.Lock()


def get_storage() -> Storage:
    """Process-wide storage from the environment (created on first use)."""
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = from_env()
                log.info("media storage: %s (%s)", _default.name, _default.root)
    return _default


def set_storage(storage: Storage | None) -> None:
    """Override (tests) or reset (None) the process-wide storage."""
    global _default
    _default = storage
