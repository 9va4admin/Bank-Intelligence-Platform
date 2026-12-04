"""One-off encryption of data stored before encryption was switched on."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from scripts.encrypt_at_rest import encrypt_names, encrypt_objects


@pytest.mark.asyncio
async def test_names_are_encrypted_and_plain_text_cleared():
    conn = MagicMock(); conn.execute = AsyncMock(return_value="UPDATE 3")
    assert await encrypt_names(conn, "kbl", "k1") == 6
    for call in conn.execute.await_args_list:
        sql, bank, key = call.args
        assert "pgp_sym_encrypt" in sql and "= NULL" in sql and "bank_id = $1" in sql
        assert (bank, key) == ("kbl", "k1")


@pytest.mark.asyncio
async def test_names_refused_without_key():
    with pytest.raises(ValueError):
        await encrypt_names(MagicMock(), "kbl", "")


def test_only_unencrypted_objects_are_rewritten_and_verified():
    client = MagicMock()
    obj = MagicMock(object_name="a.png", is_dir=False)
    client.list_objects.return_value = [obj]
    plain = MagicMock(metadata={})
    enc = MagicMock(metadata={"x-amz-server-side-encryption": "AES256"})
    client.stat_object.side_effect = [plain, enc]
    client.get_object.return_value.read.return_value = b"img"
    assert encrypt_objects(client, ["cts-images"]) == (1, 0)
    assert client.put_object.call_args.args[:2] == ("cts-images", "a.png")

    client.reset_mock(); client.stat_object.side_effect = [enc]
    assert encrypt_objects(client, ["cts-images"]) == (0, 0)
    client.put_object.assert_not_called()


def test_object_still_plain_after_rewrite_counts_as_failed():
    client = MagicMock()
    client.list_objects.return_value = [MagicMock(object_name="a.png", is_dir=False)]
    client.stat_object.return_value = MagicMock(metadata={})
    client.get_object.return_value.read.return_value = b"img"
    assert encrypt_objects(client, ["cts-images"]) == (0, 1)
