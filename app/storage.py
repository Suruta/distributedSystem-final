"""S3-compatible object storage (MinIO AIStor) behind a small interface."""
import logging
from typing import Protocol

import boto3
from botocore.client import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.config import get_settings
from app.errors import ServiceUnavailable

log = logging.getLogger(__name__)


class ObjectStorage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def delete(self, key: str) -> None: ...
    def presigned_url(self, key: str) -> str: ...
    def ping(self) -> bool: ...


class S3Storage:
    def __init__(self) -> None:
        s = get_settings()
        self._bucket = s.s3_bucket
        self._ttl = s.presign_ttl_seconds
        cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"},
                     connect_timeout=3, read_timeout=10, retries={"max_attempts": 2})
        common = dict(aws_access_key_id=s.s3_access_key, aws_secret_access_key=s.s3_secret_key,
                      region_name=s.s3_region, config=cfg)
        self._client = boto3.client("s3", endpoint_url=s.s3_endpoint, **common)
        # Presigning is a local computation; it only needs the *browser-reachable* host.
        self._public = boto3.client("s3", endpoint_url=s.s3_public_endpoint, **common)
        self._bucket_ready = False

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            try:
                self._client.create_bucket(Bucket=self._bucket)
            except ClientError as exc:  # lost a creation race with another replica
                if exc.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                    raise
        self._bucket_ready = True

    def put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            self._ensure_bucket()
            self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)
        except (BotoCoreError, ClientError) as exc:
            log.error("object storage put failed: %s", exc)
            raise ServiceUnavailable("Object storage is unavailable, please retry") from exc

    def delete(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            log.warning("object storage delete failed for %s: %s", key, exc)

    def presigned_url(self, key: str) -> str:
        return self._public.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=self._ttl)

    def ping(self) -> bool:
        """Healthy = reachable AND bucket present (created on demand, so a fresh stack is ready)."""
        try:
            self._ensure_bucket()
            return True
        except (BotoCoreError, ClientError):
            return False


_storage: ObjectStorage | None = None


def get_storage() -> ObjectStorage:
    global _storage
    if _storage is None:
        _storage = S3Storage()
    return _storage
