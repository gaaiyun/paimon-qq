from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


def split_model_selection(selection: str) -> tuple[str, str]:
    value = selection.strip()
    marker = " --provider "
    if marker in value:
        model, provider = value.rsplit(marker, 1)
        return model.strip(), provider.strip()
    return value, ""


def model_selection_value(model: str, provider: str) -> str:
    return f"{model.strip()} --provider {provider.strip()}" if provider.strip() else model.strip()


class InsufficientBalanceError(ValueError):
    def __init__(self) -> None:
        super().__init__("模型供应商账户余额不足，请充值或切换到有余额的供应商。")


def is_transient_provider_error(exc: Exception) -> bool:
    return isinstance(exc, (httpx.HTTPError, InsufficientBalanceError)) or (
        isinstance(exc, ValueError) and "暂时不可用" in str(exc)
    )


@dataclass(frozen=True, slots=True)
class ProviderRoute:
    slug: str
    name: str
    models: tuple[str, ...]
    provider: OpenAICompatibleProvider


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        proxy_url: str = "",
        reasoning_effort: str = "medium",
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 150.0,
    ) -> None:
        if not base_url.strip() or not api_key.strip():
            raise ValueError("Independent provider base URL and API key are required")
        client_options: dict[str, Any] = {
            "base_url": base_url.rstrip("/") + "/",
            "timeout": httpx.Timeout(timeout_seconds, connect=15.0),
            "trust_env": False,
        }
        if proxy_url.strip():
            client_options["proxy"] = proxy_url.strip()
        self._client = client or httpx.AsyncClient(**client_options)
        self._headers = {"Authorization": f"Bearer {api_key.strip()}"}
        self._reasoning_effort = reasoning_effort.strip().lower()

    async def list_models(self) -> set[str]:
        response = await self._client.get("models", headers=self._headers)
        response.raise_for_status()
        payload = response.json()
        candidates = payload.get("data", []) if isinstance(payload, dict) else []
        return {
            str(item.get("id") or "").strip()
            for item in candidates
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        }

    async def complete(
        self, *, model: str, messages: list[dict[str, Any]], max_tokens: int
    ) -> str:
        has_image = any(
            isinstance(message.get("content"), list)
            and any(
                isinstance(part, dict) and part.get("type") == "image_url"
                for part in message["content"]
            )
            for message in messages
            if isinstance(message, dict)
        )
        request_body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if (
            (model.lower().startswith("gpt-") or model.lower() == "grok-4.7")
            and self._reasoning_effort in {
            "low",
            "medium",
            "high",
            }
        ):
            request_body["reasoning_effort"] = self._reasoning_effort
        response = await self._client.post(
            "chat/completions",
            headers=self._headers,
            json=request_body,
        )
        if has_image and response.status_code in {400, 404, 415, 422}:
            raise ValueError("当前私密模型暂不支持图片或视频关键帧；本地视觉仍可继续使用")
        if response.status_code in {429, 502, 503, 504}:
            raise ValueError("私密模型服务暂时不可用，请稍后重试")
        if response.status_code == 403:
            try:
                error = response.json()
            except ValueError:
                error = None
            if isinstance(error, dict) and error.get("code") == "INSUFFICIENT_BALANCE":
                raise InsufficientBalanceError()
        response.raise_for_status()
        payload = response.json()
        choices = payload.get("choices", []) if isinstance(payload, dict) else []
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError("Independent provider returned no choices")
        message = choices[0].get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
            )
        text = str(content or "").strip()
        if not text:
            raise RuntimeError("Independent provider returned an empty response")
        return text

    async def close(self) -> None:
        await self._client.aclose()


class FailoverOpenAICompatibleProvider:
    """Use the primary relay first and fall back only on transient outages."""

    def __init__(
        self,
        primary: OpenAICompatibleProvider,
        fallback: OpenAICompatibleProvider,
        fallback_model: str,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._fallback_model = fallback_model

    async def list_models(self) -> set[str]:
        models: set[str] = set()
        for provider in (self._primary, self._fallback):
            try:
                models.update(await provider.list_models())
            except httpx.HTTPError:
                continue
        return models

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        if model.lower().startswith("gpt-"):
            return await self._fallback.complete(
                model=model, messages=messages, max_tokens=max_tokens
            )
        try:
            return await self._primary.complete(
                model=model, messages=messages, max_tokens=max_tokens
            )
        except (httpx.HTTPError, ValueError) as exc:
            if not is_transient_provider_error(exc):
                raise
            try:
                return await self._fallback.complete(
                    model=self._fallback_model, messages=messages, max_tokens=max_tokens
                )
            except (httpx.HTTPError, ValueError) as fallback_error:
                if isinstance(exc, InsufficientBalanceError) and is_transient_provider_error(
                    fallback_error
                ):
                    raise exc from None
                raise

    async def close(self) -> None:
        await self._primary.close()
        await self._fallback.close()


class MultiOpenAICompatibleProvider:
    """Route private requests by explicit provider slug, with transient failover."""

    def __init__(
        self,
        routes: tuple[ProviderRoute, ...],
        *,
        default_provider: str,
        fallback_selection: str,
        secondary_fallback_selection: str = "",
    ) -> None:
        if not routes:
            raise ValueError("At least one private provider route is required")
        self._routes = {route.slug: route for route in routes}
        if len(self._routes) != len(routes):
            raise ValueError("Private provider route slugs must be unique")
        if default_provider not in self._routes:
            raise ValueError("Default private provider must be configured")
        self._default_provider = default_provider
        self._fallback_selections: list[str] = []
        for selection in (fallback_selection, secondary_fallback_selection):
            if not selection.strip():
                continue
            fallback_model, fallback_provider = split_model_selection(selection)
            if not fallback_provider:
                fallback_provider = default_provider
            if fallback_provider not in self._routes:
                raise ValueError("Fallback private provider must be configured")
            if fallback_model not in self._routes[fallback_provider].models:
                raise ValueError("Fallback private model must belong to its provider")
            normalized = model_selection_value(fallback_model, fallback_provider)
            if normalized not in self._fallback_selections:
                self._fallback_selections.append(normalized)

    @property
    def default_provider(self) -> str:
        return self._default_provider

    def provider_options(self) -> list[dict[str, object]]:
        return [
            {
                "slug": route.slug,
                "name": route.name,
                "authenticated": True,
                "models": list(route.models),
            }
            for route in self._routes.values()
        ]

    async def provider_inventory(self) -> list[dict[str, object]]:
        providers: list[dict[str, object]] = []
        for route in self._routes.values():
            try:
                available = await route.provider.list_models()
                source = "provider-models"
                configured_models = route.models or tuple(sorted(available))
                models = [
                    {
                        "id": model,
                        "availability": "available" if model in available else "unavailable",
                    }
                    for model in configured_models
                ]
            except httpx.HTTPError:
                source = "configured-fallback"
                models = [
                    {"id": model, "availability": "unverified"}
                    for model in route.models
                ]
            providers.append(
                {
                    "slug": route.slug,
                    "name": route.name,
                    "authenticated": True,
                    "source": source,
                    "models": models,
                }
            )
        return providers

    async def list_models(self) -> set[str]:
        models: set[str] = set()
        for route in self._routes.values():
            try:
                models.update(await route.provider.list_models())
            except httpx.HTTPError:
                continue
        return models

    def _route_for_selection(self, selection: str) -> tuple[ProviderRoute, str]:
        model, provider = split_model_selection(selection)
        if provider:
            route = self._routes.get(provider)
            if route is None:
                raise ValueError("Private provider is not allowed")
            if route.models and model not in route.models:
                raise ValueError("Private model is not allowed for this provider")
            return route, model
        default = self._routes[self._default_provider]
        if not default.models or model in default.models:
            return default, model
        for route in self._routes.values():
            if model in route.models:
                return route, model
        raise ValueError("Private model is not allowed")

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        attempted: set[tuple[str, str]] = set()
        last_error: Exception | None = None
        for selection in (model, *self._fallback_selections):
            route, model_id = self._route_for_selection(selection)
            key = (route.slug, model_id)
            if key in attempted:
                continue
            attempted.add(key)
            try:
                return await route.provider.complete(
                    model=model_id, messages=messages, max_tokens=max_tokens
                )
            except Exception as exc:
                if not is_transient_provider_error(exc):
                    raise
                if not isinstance(last_error, InsufficientBalanceError):
                    last_error = exc

        if last_error is not None:
            raise last_error
        raise RuntimeError("No private provider fallback route is configured")

    async def close(self) -> None:
        for route in self._routes.values():
            await route.provider.close()
