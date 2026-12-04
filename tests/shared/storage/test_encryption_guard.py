"""Nothing may be written to a bucket that does not encrypt."""
import pathlib
import re
from unittest.mock import MagicMock

import pytest

from shared.storage.encryption import UnencryptedBucketError, require_encrypted_bucket
from shared.storage.minio_client import MinioObjectStore

ROOT = pathlib.Path(__file__).resolve().parents[3]


def _client(config):
    client = MagicMock()
    client.get_bucket_encryption = MagicMock(return_value=config)
    return client


def _store(client):
    store = MinioObjectStore.__new__(MinioObjectStore)
    store._client = client
    return store


def test_encrypted_bucket_passes():
    require_encrypted_bucket(_client(object()), "b")


def test_unencrypted_bucket_refused():
    with pytest.raises(UnencryptedBucketError):
        require_encrypted_bucket(_client(None), "b")


def test_cannot_tell_means_refused():
    client = MagicMock()
    client.get_bucket_encryption = MagicMock(side_effect=RuntimeError("denied"))
    with pytest.raises(UnencryptedBucketError):
        require_encrypted_bucket(client, "b")


@pytest.mark.asyncio
async def test_store_refuses_upload_and_upload_link_for_unencrypted_bucket():
    client = _client(None)
    with pytest.raises(UnencryptedBucketError):
        await _store(client).upload_bytes("b", "k", b"x")
    with pytest.raises(UnencryptedBucketError):
        await _store(client).presigned_put_url("b", "k")
    client.put_object.assert_not_called()
    client.presigned_put_object.assert_not_called()


@pytest.mark.parametrize("path", [
    "modules/cts/lot/lot_store.py", "modules/cts/vaults/vault_upload_processor.py",
    "modules/cts/workflows/activities/generate_session_report.py",
    "modules/cts/workflows/activities/ngch_lot_assembly_activity.py",
    "modules/cts/feedback/corpus_manager.py",
])
def test_every_direct_upload_checks_the_bucket_first(path):
    source = (ROOT / path).read_text(encoding="utf-8")
    puts = len(re.findall(r"\.put_object\(", source))
    guards = len(re.findall(r"require_encrypted_bucket\(", source))
    assert puts and guards >= puts
