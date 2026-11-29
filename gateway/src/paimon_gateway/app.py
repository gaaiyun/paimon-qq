from __future__ import annotations

import mimetypes
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from paimon_gateway.auth.device_connections import DeviceConnectionRegistry
from paimon_gateway.auth.device_sessions import PairingAttemptLimiter, TicketStore
from paimon_gateway.config import Settings
from paimon_gateway.hermes.auth import HermesDashboardAuth
from paimon_gateway.hermes.client import HermesRPCClient
from paimon_gateway.hermes.session_hub import HermesClient, SessionHub
from paimon_gateway.independent.provider import (
    FailoverOpenAICompatibleProvider,
    MultiOpenAICompatibleProvider,
    OpenAICompatibleProvider,
    ProviderRoute,
)
from paimon_gateway.independent.service import (
    ConservativeTokenEstimator,
    IndependentChatService,
    IndependentProvider,
)
from paimon_gateway.independent.storage import PrivateConversationStore
from paimon_gateway.noiz_voice import NoizVoice
from paimon_gateway.routes.independent import router as independent_router
from paimon_gateway.routes.pairing import router as pairing_router
from paimon_gateway.routes.voice import router as voice_router
from paimon_gateway.routes.websocket import router as websocket_router
from paimon_gateway.security_headers import SecurityHeadersMiddleware
from paimon_gateway.storage import Storage
from paimon_gateway.voice_relay import VoiceRelay
from paimon_gateway.voice_service import VoiceService


@dataclass(slots=True)
class AppState:
    settings: Settings
    storage: Storage
    tickets: TicketStore
    pairing_limiter: PairingAttemptLimiter
    hub: SessionHub
    voice: VoiceService
    independent: IndependentChatService | None
    private_store: PrivateConversationStore | None
    independent_provider: IndependentProvider | None
    connections: DeviceConnectionRegistry


def create_app(
    settings: Settings | None = None,
    *,
    hermes_client: HermesClient | None = None,
    independent_provider: IndependentProvider | None = None,
) -> FastAPI:
    resolved = settings or Settings.from_env()
    resolved.validate()
    storage = Storage(resolved.database_path)
    storage.initialize_pairing_code(resolved.pairing_code)
    if hermes_client is None:
        auth = HermesDashboardAuth(
            base_url=resolved.hermes_http_url,
            provider=resolved.hermes_auth_provider,
            username=resolved.hermes_username,
            password=resolved.hermes_password,
        )
        hermes_client = HermesRPCClient(
            ws_base_url=resolved.hermes_ws_base_url,
            auth=auth,
        )
    hub = SessionHub(
        client=hermes_client,
        storage=storage,
        source=resolved.hermes_session_source,
        cwd=resolved.hermes_session_cwd,
        max_pending_prompts=resolved.max_pending_prompts,
        turn_timeout_seconds=resolved.turn_timeout_seconds,
    )
    local_voice = VoiceRelay(timeout_seconds=resolved.voice_timeout_seconds)
    cloud_voice = NoizVoice(
        api_key=resolved.noiz_api_key,
        voice_id=resolved.noiz_voice_id,
        voice_ids=dict(resolved.noiz_voice_ids),
        data_dir=resolved.data_dir,
        char_limit=resolved.noiz_char_limit,
        timeout_seconds=resolved.voice_timeout_seconds,
        api_base_url=resolved.noiz_api_base_url,
        relay_token=resolved.noiz_relay_token,
        proxy_url=resolved.noiz_proxy_url,
    )
    private_store = None
    independent = None
    if resolved.private_data_key:
        private_store = PrivateConversationStore(
            resolved.database_path,
            resolved.private_data_key,
        )
        if independent_provider is None:
            if resolved.private_provider_routes:
                routes = tuple(
                    ProviderRoute(
                        slug=str(route["slug"]),
                        name=str(route["name"]),
                        models=tuple(str(model) for model in route["models"]),
                        provider=OpenAICompatibleProvider(
                            base_url=str(route["base_url"]),
                            api_key=str(route["api_key"]),
                            proxy_url=str(route.get("proxy_url") or ""),
                            reasoning_effort=str(
                                route.get("reasoning_effort")
                                or resolved.private_reasoning_effort
                            ),
                        ),
                    )
                    for route in resolved.private_provider_routes
                )
                independent_provider = MultiOpenAICompatibleProvider(
                    routes,
                    default_provider=resolved.private_default_provider
                    or routes[0].slug,
                    fallback_selection=resolved.private_fallback_model
                    or resolved.private_default_model,
                    secondary_fallback_selection=resolved.private_secondary_fallback_model,
                )
            else:
                primary = OpenAICompatibleProvider(
                    base_url=resolved.private_provider_base_url,
                    api_key=resolved.private_provider_api_key,
                    proxy_url=resolved.private_provider_proxy_url,
                    reasoning_effort=resolved.private_primary_reasoning_effort,
                )
                if (
                    resolved.private_fallback_provider_base_url
                    and resolved.private_fallback_provider_api_key
                ):
                    independent_provider = FailoverOpenAICompatibleProvider(
                        primary,
                        OpenAICompatibleProvider(
                            base_url=resolved.private_fallback_provider_base_url,
                            api_key=resolved.private_fallback_provider_api_key,
                            proxy_url=resolved.private_fallback_provider_proxy_url,
                            reasoning_effort=resolved.private_reasoning_effort,
                        ),
                        resolved.private_fallback_model,
                    )
                else:
                    independent_provider = primary
        independent = IndependentChatService(
            store=private_store,
            provider=independent_provider,
            allowed_models=resolved.private_allowed_models,
            default_model=resolved.private_default_model,
            output_token_limit=resolved.private_output_token_limit,
            context_token_budget=resolved.private_context_token_budget,
            context_summary_threshold=resolved.private_context_summary_threshold,
            context_recent_turns=resolved.private_context_recent_turns,
            token_estimator=ConservativeTokenEstimator(
                chars_per_token=resolved.private_token_estimate_chars_per_token
            ),
        )
    state = AppState(
        settings=resolved,
        storage=storage,
        tickets=TicketStore(resolved.ticket_ttl_seconds),
        pairing_limiter=PairingAttemptLimiter(
            max_failures=resolved.pairing_max_failures,
            window_seconds=resolved.pairing_window_seconds,
            cooldown_seconds=resolved.pairing_cooldown_seconds,
        ),
        hub=hub,
        voice=VoiceService(
            cloud=cloud_voice,
            local=local_voice,
            allowed_profiles=resolved.allowed_voice_profiles,
            cloud_first_profiles=resolved.noiz_cloud_first_profiles,
        ),
        independent=independent,
        private_store=private_store,
        independent_provider=independent_provider,
        connections=DeviceConnectionRegistry(),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.paimon = state
        await state.hub.start()
        try:
            yield
        finally:
            await state.hub.close()
            if state.independent_provider is not None:
                await state.independent_provider.close()
            if state.private_store is not None:
                state.private_store.close()
            state.storage.close()

    app = FastAPI(
        title="Paimon Hermes Gateway",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.paimon = state
    if resolved.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved.allowed_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=[
                "Content-Type",
                "X-Paimon-Client",
                "X-Paimon-Audio-Duration-Ms",
            ],
        )
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(pairing_router)
    app.include_router(independent_router)
    app.include_router(websocket_router)
    app.include_router(voice_router)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok" if state.hub.connected else "degraded",
            "hermes_connected": state.hub.connected,
            "session_ready": bool(state.hub.durable_session_id),
            "voice_ready": state.voice.connected,
            "voice_worker_connected": state.voice.local_connected,
            "asr_worker_connected": state.voice.asr_connected,
            "voice_cloud_enabled": state.voice.cloud_enabled,
            "voice_cloud_profiles": state.voice.cloud_profiles,
            "voice_cloud_used_chars": state.voice.cloud_used_chars,
            "voice_cloud_char_limit": resolved.noiz_char_limit,
            "private_vision_ready": state.independent is not None,
            "private_vision_route": "independent-provider"
            if state.independent is not None
            else "disabled",
        }

    if resolved.web_dist is not None:
        if not resolved.web_dist.is_dir():
            raise ValueError(f"PAIMON_WEB_DIST does not exist: {resolved.web_dist}")
        mimetypes.add_type("image/webp", ".webp")
        app.mount("/", StaticFiles(directory=resolved.web_dist, html=True), name="web")

    return app


def build_app() -> FastAPI:
    """Uvicorn factory; defers environment validation until server startup."""
    return create_app()
