"""Refuse to write to a bucket that does not encrypt (docs/design/encryption-blueprint.md section 6)."""
from __future__ import annotations

from typing import Any

import structlog

from shared.messages import get_message

log = structlog.get_logger()


class UnencryptedBucketError(Exception):
    """Upload refused: the bucket has no default encryption, or that could not be confirmed."""


def require_encrypted_bucket(client: Any, bucket: str) -> None:
    """Sync (minio.Minio is sync). Fails closed."""
    try:
        config = client.get_bucket_encryption(bucket)
    except Exception as exc:
        log.error("storage.encryption_unconfirmed", bucket=bucket, error=type(exc).__name__)
        config = None
    if config is None:
        log.error("storage.upload_refused_unencrypted", bucket=bucket)
        raise UnencryptedBucketError(get_message("PLATFORM_BUCKET_NOT_ENCRYPTED", bucket=bucket))
