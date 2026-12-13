import os

from cryptography.exceptions import InvalidTag
import pytest

from backend.recovery import CHUNK, crypt


def test_backup_authentication_detects_modified_archive(tmp_path):
    data = os.urandom(CHUNK + 9)
    key = os.urandom(32)
    original = tmp_path / "snapshot"
    encrypted = tmp_path / "encrypted"
    original.write_bytes(data)
    crypt(original, encrypted, key)
    assert encrypted.read_bytes() != data
    restored = tmp_path / "restored"
    crypt(encrypted, restored, key, decrypt=True)
    assert restored.read_bytes() == data
    with pytest.raises(FileExistsError):
        crypt(original, encrypted, key)
    damaged = bytearray(encrypted.read_bytes())
    damaged[100] ^= 1
    encrypted.write_bytes(damaged)
    with pytest.raises(InvalidTag):
        crypt(encrypted, tmp_path / "invalid", key, decrypt=True)
