from __future__ import annotations

from pathlib import Path

import pytest

from paimon_gateway.storage import Storage


def test_device_tokens_are_hashed_and_revocable(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    try:
        device, token = storage.create_device("手机")
        assert token
        assert storage.authenticate_device(token) == device
        assert storage.authenticate_device("not-the-token") is None
        assert storage.revoke_device(device.id)
        assert storage.authenticate_device(token) is None
    finally:
        storage.close()


def test_settings_round_trip(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    try:
        assert storage.get_setting("session") is None
        storage.set_setting("session", "abc")
        storage.set_setting("session", "def")
        assert storage.get_setting("session") == "def"
        storage.delete_setting("session")
        assert storage.get_setting("session") is None
    finally:
        storage.close()


def test_pairing_code_rotation_persists_without_storing_plaintext(tmp_path: Path) -> None:
    database = tmp_path / "state.sqlite"
    initial_code = "initial-pairing-code"

    storage = Storage(database)
    try:
        storage.initialize_pairing_code(initial_code)
        assert storage.pairing_code_matches(initial_code)
        rotated_code = storage.rotate_pairing_code()
        assert rotated_code != initial_code
        assert storage.pairing_code_matches(rotated_code)
        assert not storage.pairing_code_matches(initial_code)
        assert rotated_code not in database.read_text(encoding="latin-1")
    finally:
        storage.close()

    reopened = Storage(database)
    try:
        reopened.initialize_pairing_code(initial_code)
        assert reopened.pairing_code_matches(rotated_code)
        assert not reopened.pairing_code_matches(initial_code)
    finally:
        reopened.close()


def test_changed_bootstrap_pairing_code_overrides_runtime_rotation(tmp_path: Path) -> None:
    database = tmp_path / "state.sqlite"
    storage = Storage(database)
    try:
        storage.initialize_pairing_code("initial-pairing-code")
        rotated_code = storage.rotate_pairing_code()
    finally:
        storage.close()

    reopened = Storage(database)
    try:
        reopened.initialize_pairing_code("admin-rotated-pairing-code")
        assert reopened.pairing_code_matches("admin-rotated-pairing-code")
        assert not reopened.pairing_code_matches(rotated_code)
    finally:
        reopened.close()


def test_private_data_failure_does_not_revoke_device(tmp_path: Path, monkeypatch) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    try:
        device, token = storage.create_device("保留设备")

        def fail_private_delete(_device_id: int) -> None:
            raise RuntimeError("injected private-data failure")

        monkeypatch.setattr(storage, "_delete_private_data_locked", fail_private_delete)

        with pytest.raises(RuntimeError, match="injected private-data failure"):
            storage.revoke_device(device.id, delete_private_data=True)

        assert storage.authenticate_device(token) is not None
    finally:
        storage.close()
