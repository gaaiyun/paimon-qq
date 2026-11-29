from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .model_selection import current_model_selection

DEFAULT_ALLOWED_VOICE_PROFILES = (
    "paimon",
    "chiaki",
    "setsuna",
    "rin-hsr",
    "asuka-eva2",
)
DEFAULT_NOIZ_CLOUD_FIRST_PROFILES = (
    "chiaki",
    "setsuna",
    "rin-hsr",
    "asuka-eva2",
)
_VOICE_PROFILE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _as_bool(value: str, default: bool) -> bool:
    if not value:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip().rstrip("/") for item in value.split(",") if item.strip())


def _model_ids(models: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(current_model_selection(model) for model in models if model.strip()))


def _private_provider_routes(value: str) -> tuple[dict[str, Any], ...]:
    if not value.strip():
        return ()
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("PAIMON_PRIVATE_PROVIDER_ROUTES_JSON must be valid JSON") from exc
    if not isinstance(payload, list):
        raise ValueError("PAIMON_PRIVATE_PROVIDER_ROUTES_JSON must be a JSON array")
    inherited_proxy_url = os.getenv("PAIMON_PRIVATE_OPENAI_PROXY_URL", "").strip()
    routes: list[dict[str, Any]] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Private provider route #{index} must be an object")
        slug = str(item.get("slug") or "").strip()
        name = str(item.get("name") or slug).strip()
        base_url = str(item.get("base_url") or item.get("baseURL") or "").strip().rstrip("/")
        has_explicit_proxy = "proxy_url" in item or "proxyURL" in item
        proxy_url = str(item.get("proxy_url") or item.get("proxyURL") or "").strip()
        if not has_explicit_proxy:
            proxy_url = inherited_proxy_url
        reasoning_effort = str(item.get("reasoning_effort") or "medium").strip().lower()
        models_raw = item.get("models", [])
        if not isinstance(models_raw, list):
            raise ValueError(f"Private provider route {slug or index} models must be a list")
        models = _model_ids(str(model) for model in models_raw)
        api_key = str(item.get("api_key") or "").strip()
        api_key_env = str(item.get("api_key_env") or "").strip()
        api_key_file = str(item.get("api_key_file") or "").strip()
        if api_key_env:
            api_key = os.getenv(api_key_env, "").strip()
        if api_key_file:
            try:
                api_key = Path(api_key_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError(f"Unable to read private provider key file for {slug}") from exc
        if not slug or not base_url or not api_key:
            raise ValueError(
                "Each private provider route needs slug, base_url, "
                "and api_key/api_key_env/api_key_file"
            )
        if reasoning_effort not in {"low", "medium", "high"}:
            raise ValueError("Private provider reasoning_effort must be low, medium, or high")
        routes.append(
            {
                "slug": slug,
                "name": name,
                "base_url": base_url,
                "api_key": api_key,
                "proxy_url": proxy_url,
                "reasoning_effort": reasoning_effort,
                "models": models,
            }
        )
    return tuple(routes)


def _selection_model(value: str) -> str:
    marker = " --provider "
    return value.rsplit(marker, 1)[0].strip() if marker in value else value.strip()


def _voice_id_map(value: str) -> tuple[tuple[str, str], ...]:
    if not value.strip():
        return ()
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("NOIZ_VOICE_IDS_JSON must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("NOIZ_VOICE_IDS_JSON must be a JSON object")
    voice_ids: list[tuple[str, str]] = []
    for profile_id, voice_id in payload.items():
        if not isinstance(profile_id, str) or not isinstance(voice_id, str):
            raise ValueError("NOIZ_VOICE_IDS_JSON keys and values must be strings")
        normalized_profile = profile_id.strip()
        normalized_voice_id = voice_id.strip()
        if normalized_profile and normalized_voice_id:
            voice_ids.append((normalized_profile, normalized_voice_id))
    return tuple(voice_ids)


def _voice_profiles(value: str, *, env_name: str) -> tuple[str, ...]:
    profiles = tuple(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))
    invalid = tuple(
        profile for profile in profiles if not _VOICE_PROFILE_PATTERN.fullmatch(profile)
    )
    if invalid:
        raise ValueError(f"{env_name} contains invalid voice profiles: {', '.join(invalid)}")
    return profiles


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path = Path("data")
    bind_host: str = "127.0.0.1"
    bind_port: int = 8788
    pairing_code: str = ""
    secure_cookies: bool = True
    allowed_origins: tuple[str, ...] = ()
    web_dist: Path | None = None
    device_cookie_name: str = "paimon_device"
    ticket_ttl_seconds: int = 30
    ws_auth_timeout_seconds: float = 5.0
    pairing_max_failures: int = 5
    pairing_window_seconds: int = 10 * 60
    pairing_cooldown_seconds: int = 15 * 60
    trusted_proxies: tuple[str, ...] = ()
    max_message_chars: int = 32_000
    max_pending_prompts: int = 32
    turn_timeout_seconds: int = 900
    hermes_http_url: str = "http://127.0.0.1:9119"
    hermes_auth_provider: str = "basic"
    hermes_username: str = ""
    hermes_password: str = ""
    hermes_session_cwd: str = "/opt/data"
    hermes_session_source: str = "paimon"
    voice_worker_token: str = ""
    voice_timeout_seconds: int = 90
    allowed_voice_profiles: tuple[str, ...] = DEFAULT_ALLOWED_VOICE_PROFILES
    noiz_api_key: str = ""
    noiz_voice_id: str = ""
    noiz_voice_ids: tuple[tuple[str, str], ...] = ()
    noiz_cloud_first_profiles: tuple[str, ...] = DEFAULT_NOIZ_CLOUD_FIRST_PROFILES
    noiz_char_limit: int = 80_000
    noiz_api_base_url: str = "https://noiz.ai/v1"
    noiz_relay_token: str = ""
    noiz_proxy_url: str = ""
    private_data_key: str = ""
    private_provider_routes: tuple[dict[str, Any], ...] = ()
    private_default_provider: str = ""
    private_provider_base_url: str = ""
    private_provider_api_key: str = ""
    private_provider_proxy_url: str = ""
    private_fallback_provider_base_url: str = ""
    private_fallback_provider_api_key: str = ""
    private_fallback_provider_proxy_url: str = ""
    private_fallback_model: str = "gpt-5.6-sol"
    private_secondary_fallback_model: str = ""
    private_primary_reasoning_effort: str = "medium"
    private_reasoning_effort: str = "medium"
    private_vision_base_url: str = ""
    private_vision_api_key: str = ""
    private_vision_model: str = ""
    private_vision_timeout_seconds: float = 90.0
    private_vision_max_output_chars: int = 12_000
    private_vision_max_tokens: int = 2_000
    private_allowed_models: tuple[str, ...] = (
        "grok-4.7",
        "grok-4.5",
        "grok-4.3",
        "grok-build-0.1",
        "grok-composer-2.5-fast",
        "gpt-5.5",
        "gpt-5.6",
        "gpt-5.6-sol",
    )
    private_default_model: str = "gpt-5.6-sol"
    private_output_token_limit: int = 8_000
    private_context_token_budget: int = 120_000
    private_context_summary_threshold: float = 0.8
    private_context_recent_turns: int = 24
    private_token_estimate_chars_per_token: float = 3.0
    testing: bool = False

    @property
    def database_path(self) -> Path:
        return self.data_dir / "state.sqlite"

    @property
    def hermes_ws_base_url(self) -> str:
        parsed = urlparse(self.hermes_http_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return parsed._replace(scheme=scheme, path="", params="", query="", fragment="").geturl()

    @classmethod
    def from_env(cls) -> Settings:
        web_dist_raw = os.getenv("PAIMON_WEB_DIST", "").strip()
        return cls(
            data_dir=Path(os.getenv("PAIMON_DATA_DIR", "data")).expanduser(),
            bind_host=os.getenv("PAIMON_BIND_HOST", "127.0.0.1").strip(),
            bind_port=int(os.getenv("PAIMON_BIND_PORT", "8788")),
            pairing_code=os.getenv("PAIMON_PAIRING_CODE", "").strip(),
            secure_cookies=_as_bool(os.getenv("PAIMON_SECURE_COOKIES", ""), True),
            allowed_origins=_csv(os.getenv("PAIMON_ALLOWED_ORIGINS", "")),
            web_dist=Path(web_dist_raw).expanduser() if web_dist_raw else None,
            ticket_ttl_seconds=int(os.getenv("PAIMON_WS_TICKET_TTL", "30")),
            ws_auth_timeout_seconds=float(
                os.getenv("PAIMON_WS_AUTH_TIMEOUT_SECONDS", "5")
            ),
            pairing_max_failures=int(os.getenv("PAIMON_PAIRING_MAX_FAILURES", "5")),
            pairing_window_seconds=int(
                os.getenv("PAIMON_PAIRING_WINDOW_SECONDS", "600")
            ),
            pairing_cooldown_seconds=int(
                os.getenv("PAIMON_PAIRING_COOLDOWN_SECONDS", "900")
            ),
            trusted_proxies=_csv(os.getenv("PAIMON_TRUSTED_PROXIES", "")),
            max_message_chars=int(os.getenv("PAIMON_MAX_MESSAGE_CHARS", "32000")),
            max_pending_prompts=int(os.getenv("PAIMON_MAX_PENDING_PROMPTS", "32")),
            turn_timeout_seconds=int(os.getenv("PAIMON_TURN_TIMEOUT_SECONDS", "900")),
            hermes_http_url=os.getenv(
                "HERMES_HTTP_URL", "http://127.0.0.1:9119"
            ).strip().rstrip("/"),
            hermes_auth_provider=os.getenv(
                "HERMES_DASHBOARD_PROVIDER", "basic"
            ).strip(),
            hermes_username=os.getenv("HERMES_DASHBOARD_USERNAME", "").strip(),
            hermes_password=os.getenv("HERMES_DASHBOARD_PASSWORD", ""),
            hermes_session_cwd=os.getenv("HERMES_SESSION_CWD", "/opt/data").strip(),
            hermes_session_source=os.getenv("HERMES_SESSION_SOURCE", "paimon").strip(),
            voice_worker_token=os.getenv("PAIMON_VOICE_WORKER_TOKEN", "").strip(),
            voice_timeout_seconds=int(os.getenv("PAIMON_VOICE_TIMEOUT_SECONDS", "90")),
            allowed_voice_profiles=_voice_profiles(
                os.getenv(
                    "PAIMON_ALLOWED_VOICE_PROFILES",
                    ",".join(DEFAULT_ALLOWED_VOICE_PROFILES),
                ),
                env_name="PAIMON_ALLOWED_VOICE_PROFILES",
            ),
            noiz_api_key=os.getenv("NOIZ_API_KEY", "").strip(),
            noiz_voice_id=os.getenv("NOIZ_VOICE_ID", "").strip(),
            noiz_voice_ids=_voice_id_map(
                os.getenv("NOIZ_VOICE_IDS_JSON", "")
            ),
            noiz_cloud_first_profiles=_voice_profiles(
                os.getenv(
                    "NOIZ_CLOUD_FIRST_PROFILES",
                    ",".join(DEFAULT_NOIZ_CLOUD_FIRST_PROFILES),
                ),
                env_name="NOIZ_CLOUD_FIRST_PROFILES",
            ),
            noiz_char_limit=int(os.getenv("NOIZ_CHAR_LIMIT", "80000")),
            noiz_api_base_url=os.getenv(
                "NOIZ_API_BASE_URL", "https://noiz.ai/v1"
            ).strip().rstrip("/"),
            noiz_relay_token=os.getenv("NOIZ_RELAY_TOKEN", "").strip(),
            noiz_proxy_url=os.getenv("NOIZ_PROXY_URL", "").strip(),
            private_data_key=os.getenv("PAIMON_PRIVATE_DATA_KEY", "").strip(),
            private_provider_routes=_private_provider_routes(
                os.getenv("PAIMON_PRIVATE_PROVIDER_ROUTES_JSON", "")
            ),
            private_default_provider=os.getenv(
                "PAIMON_PRIVATE_DEFAULT_PROVIDER", ""
            ).strip(),
            private_provider_base_url=os.getenv(
                "PAIMON_PRIVATE_OPENAI_BASE_URL", ""
            ).strip().rstrip("/"),
            private_provider_api_key=os.getenv(
                "PAIMON_PRIVATE_OPENAI_API_KEY", ""
            ).strip(),
            private_provider_proxy_url=os.getenv(
                "PAIMON_PRIVATE_OPENAI_PROXY_URL", ""
            ).strip(),
            private_fallback_provider_base_url=os.getenv(
                "PAIMON_PRIVATE_FALLBACK_OPENAI_BASE_URL", ""
            ).strip().rstrip("/"),
            private_fallback_provider_api_key=os.getenv(
                "PAIMON_PRIVATE_FALLBACK_OPENAI_API_KEY", ""
            ).strip(),
            private_fallback_provider_proxy_url=os.getenv(
                "PAIMON_PRIVATE_FALLBACK_OPENAI_PROXY_URL", ""
            ).strip(),
            private_fallback_model=current_model_selection(
                os.getenv("PAIMON_PRIVATE_FALLBACK_MODEL", "gpt-5.6-sol")
            ),
            private_secondary_fallback_model=current_model_selection(
                os.getenv("PAIMON_PRIVATE_SECONDARY_FALLBACK_MODEL", "")
            ),
            private_primary_reasoning_effort=os.getenv(
                "PAIMON_PRIVATE_PRIMARY_REASONING_EFFORT", "medium"
            ).strip().lower(),
            private_reasoning_effort=os.getenv(
                "PAIMON_PRIVATE_REASONING_EFFORT", "medium"
            ).strip().lower(),
            private_vision_base_url=os.getenv(
                "PAIMON_PRIVATE_VISION_BASE_URL", ""
            ).strip().rstrip("/"),
            private_vision_api_key=os.getenv(
                "PAIMON_PRIVATE_VISION_API_KEY", ""
            ).strip(),
            private_vision_model=os.getenv(
                "PAIMON_PRIVATE_VISION_MODEL", ""
            ).strip(),
            private_vision_timeout_seconds=float(
                os.getenv("PAIMON_PRIVATE_VISION_TIMEOUT_SECONDS", "90")
            ),
            private_vision_max_output_chars=int(
                os.getenv("PAIMON_PRIVATE_VISION_MAX_OUTPUT_CHARS", "12000")
            ),
            private_vision_max_tokens=int(
                os.getenv("PAIMON_PRIVATE_VISION_MAX_TOKENS", "2000")
            ),
            private_allowed_models=_model_ids(
                os.getenv(
                    "PAIMON_PRIVATE_ALLOWED_MODELS",
                    "grok-4.7,grok-4.5,grok-4.3,grok-build-0.1,grok-composer-2.5-fast,gpt-5.5,gpt-5.6,gpt-5.6-sol",
                ).split(",")
            ),
            private_default_model=current_model_selection(
                os.getenv("PAIMON_PRIVATE_DEFAULT_MODEL", "gpt-5.6-sol")
            ),
            private_output_token_limit=int(
                os.getenv("PAIMON_PRIVATE_OUTPUT_TOKEN_LIMIT", "8000")
            ),
            private_context_token_budget=int(
                os.getenv("PAIMON_PRIVATE_CONTEXT_TOKEN_BUDGET", "120000")
            ),
            private_context_summary_threshold=float(
                os.getenv("PAIMON_PRIVATE_CONTEXT_SUMMARY_THRESHOLD", "0.8")
            ),
            private_context_recent_turns=int(
                os.getenv("PAIMON_PRIVATE_CONTEXT_RECENT_TURNS", "24")
            ),
            private_token_estimate_chars_per_token=float(
                os.getenv("PAIMON_PRIVATE_TOKEN_ESTIMATE_CHARS_PER_TOKEN", "3")
            ),
        )

    def validate(self) -> None:
        if not 0 < self.ws_auth_timeout_seconds <= 5:
            raise ValueError(
                "PAIMON_WS_AUTH_TIMEOUT_SECONDS must be positive and at most 5"
            )
        if self.pairing_max_failures < 1:
            raise ValueError("PAIMON_PAIRING_MAX_FAILURES must be at least 1")
        if self.pairing_window_seconds < 1:
            raise ValueError("PAIMON_PAIRING_WINDOW_SECONDS must be at least 1")
        if self.pairing_cooldown_seconds < 1:
            raise ValueError("PAIMON_PAIRING_COOLDOWN_SECONDS must be at least 1")
        if not self.allowed_voice_profiles:
            raise ValueError("PAIMON_ALLOWED_VOICE_PROFILES must not be empty")
        unknown_voice_ids = {profile for profile, _ in self.noiz_voice_ids}.difference(
            self.allowed_voice_profiles
        )
        if unknown_voice_ids:
            profiles = ", ".join(sorted(unknown_voice_ids))
            raise ValueError(
                f"NOIZ_VOICE_IDS_JSON must use allowed voice profiles: {profiles}"
            )
        unknown_cloud_first = set(self.noiz_cloud_first_profiles).difference(
            self.allowed_voice_profiles
        )
        if unknown_cloud_first:
            profiles = ", ".join(sorted(unknown_cloud_first))
            raise ValueError(
                f"NOIZ_CLOUD_FIRST_PROFILES must be allowed voice profiles: {profiles}"
            )
        if self.private_context_token_budget < 1:
            raise ValueError("PAIMON_PRIVATE_CONTEXT_TOKEN_BUDGET must be at least 1")
        if not 0 < self.private_context_summary_threshold <= 1:
            raise ValueError(
                "PAIMON_PRIVATE_CONTEXT_SUMMARY_THRESHOLD must be greater than 0 and at most 1"
            )
        if not 1 <= self.private_context_recent_turns <= 100:
            raise ValueError(
                "PAIMON_PRIVATE_CONTEXT_RECENT_TURNS must be between 1 and 100"
            )
        if not 0 < self.private_token_estimate_chars_per_token <= 8:
            raise ValueError(
                "PAIMON_PRIVATE_TOKEN_ESTIMATE_CHARS_PER_TOKEN must be greater than 0 "
                "and at most 8"
            )
        private_vision_values = (
            self.private_vision_base_url,
            self.private_vision_api_key,
            self.private_vision_model,
        )
        if any(private_vision_values) and not all(private_vision_values):
            raise ValueError(
                "PAIMON_PRIVATE_VISION_BASE_URL, PAIMON_PRIVATE_VISION_API_KEY, and "
                "PAIMON_PRIVATE_VISION_MODEL must be configured together"
            )
        if not 0 < self.private_vision_timeout_seconds <= 180:
            raise ValueError(
                "PAIMON_PRIVATE_VISION_TIMEOUT_SECONDS must be greater than 0 and at most 180"
            )
        if not 1 <= self.private_vision_max_output_chars <= 32_000:
            raise ValueError(
                "PAIMON_PRIVATE_VISION_MAX_OUTPUT_CHARS must be between 1 and 32000"
            )
        if not 1 <= self.private_vision_max_tokens <= 8_000:
            raise ValueError(
                "PAIMON_PRIVATE_VISION_MAX_TOKENS must be between 1 and 8000"
            )
        if self.testing:
            return
        if len(self.pairing_code) < 12:
            raise ValueError("PAIMON_PAIRING_CODE must contain at least 12 characters")
        if not self.hermes_username or not self.hermes_password:
            raise ValueError("Hermes dashboard username and password are required")
        legacy_private_values = (
            self.private_provider_base_url,
            self.private_provider_api_key,
        )
        if self.private_data_key and not (
            self.private_provider_routes or all(legacy_private_values)
        ):
            raise ValueError(
                "Private chat requires PAIMON_PRIVATE_PROVIDER_ROUTES_JSON or "
                "PAIMON_PRIVATE_OPENAI_BASE_URL/API_KEY"
            )
        if any(legacy_private_values) and not all(legacy_private_values):
            raise ValueError(
                "PAIMON_PRIVATE_OPENAI_BASE_URL and API_KEY must be configured together"
            )
        if (
            self.private_default_provider
            and self.private_provider_routes
            and self.private_default_provider
            not in {str(route["slug"]) for route in self.private_provider_routes}
        ):
            raise ValueError("PAIMON_PRIVATE_DEFAULT_PROVIDER must be configured")
        if (
            self.private_data_key
            and _selection_model(self.private_default_model)
            not in self.private_allowed_models
        ):
            raise ValueError("PAIMON_PRIVATE_DEFAULT_MODEL must be allowed")
        fallback_values = (
            self.private_fallback_provider_base_url,
            self.private_fallback_provider_api_key,
        )
        if any(fallback_values) and not all(fallback_values):
            raise ValueError(
                "PAIMON_PRIVATE_FALLBACK_OPENAI_BASE_URL and API_KEY must be configured together"
            )
        if (
            self.private_fallback_model
            and _selection_model(self.private_fallback_model) not in self.private_allowed_models
        ):
            raise ValueError("PAIMON_PRIVATE_FALLBACK_MODEL must be allowed")
        for name, value in (
            ("PAIMON_PRIVATE_PRIMARY_REASONING_EFFORT", self.private_primary_reasoning_effort),
            ("PAIMON_PRIVATE_REASONING_EFFORT", self.private_reasoning_effort),
        ):
            if value not in {"low", "medium", "high"}:
                raise ValueError(f"{name} must be low, medium, or high")
        if self.bind_host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("Paimon Gateway must bind to loopback; use a private reverse proxy")
