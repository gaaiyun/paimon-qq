from __future__ import annotations

import pytest

from paimon_gateway.config import Settings, _voice_id_map

EXPECTED_DEFAULT_PROFILES = (
    "paimon",
    "chiaki",
    "setsuna",
    "rin-hsr",
    "asuka-eva2",
)


def test_voice_id_map_parses_profile_mapping() -> None:
    assert _voice_id_map('{"paimon":"voice-a","chiaki":"voice-b"}') == (
        ("paimon", "voice-a"),
        ("chiaki", "voice-b"),
    )


def test_voice_id_map_rejects_non_object_json() -> None:
    with pytest.raises(ValueError, match="JSON object"):
        _voice_id_map('["voice-a"]')


def test_settings_default_to_existing_voice_profiles() -> None:
    settings = Settings()

    assert settings.allowed_voice_profiles == EXPECTED_DEFAULT_PROFILES
    assert settings.noiz_cloud_first_profiles == (
        "chiaki",
        "setsuna",
        "rin-hsr",
        "asuka-eva2",
    )


def test_settings_parse_voice_policy_from_environment(monkeypatch) -> None:
    monkeypatch.setenv(
        "PAIMON_ALLOWED_VOICE_PROFILES",
        "paimon, setsuna, rin-hsr",
    )
    monkeypatch.setenv("NOIZ_CLOUD_FIRST_PROFILES", "setsuna, rin-hsr")

    settings = Settings.from_env()

    assert settings.allowed_voice_profiles == ("paimon", "setsuna", "rin-hsr")
    assert settings.noiz_cloud_first_profiles == ("setsuna", "rin-hsr")


def test_settings_reject_voice_id_profile_outside_allowlist() -> None:
    settings = Settings(
        allowed_voice_profiles=("paimon",),
        noiz_voice_ids=(("untrusted", "voice-id"),),
        noiz_cloud_first_profiles=(),
        testing=True,
    )

    with pytest.raises(ValueError, match="untrusted"):
        settings.validate()
