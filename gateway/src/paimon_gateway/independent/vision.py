from __future__ import annotations

from typing import Any, Protocol

import httpx


class PrivateVisionAnalyzer(Protocol):
    async def analyze(self, *, prompt: str, image_data_url: str) -> str: ...

    async def close(self) -> None: ...


class OpenAICompatibleVisionAnalyzer:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 90.0,
        max_output_chars: int = 12_000,
        max_tokens: int = 2_000,
    ) -> None:
        if not base_url.strip() or not api_key.strip() or not model.strip():
            raise ValueError("Private vision base URL, API key, and model are required")
        if timeout_seconds <= 0:
            raise ValueError("Private vision timeout must be positive")
        if max_output_chars < 1 or max_tokens < 1:
            raise ValueError("Private vision output limits must be positive")
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx.Timeout(timeout_seconds, connect=min(15.0, timeout_seconds)),
        )
        self._headers = {"Authorization": f"Bearer {api_key.strip()}"}
        self._model = model.strip()
        self._max_output_chars = max_output_chars
        self._max_tokens = max_tokens

    async def analyze(self, *, prompt: str, image_data_url: str) -> str:
        normalized_prompt = prompt.strip() or "请准确描述这张图片中与当前对话有关的内容。"
        try:
            response = await self._client.post(
                "chat/completions",
                headers=self._headers,
                json={
                    "model": self._model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": normalized_prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": image_data_url},
                                },
                            ],
                        }
                    ],
                    "max_tokens": self._max_tokens,
                    "stream": False,
                },
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ValueError("私密视觉服务暂时不可用，请稍后重试") from exc
        if response.status_code in {400, 404, 415, 422}:
            raise ValueError("当前私密视觉模型不支持图片")
        if response.status_code in {429, 502, 503, 504}:
            raise ValueError("私密视觉服务暂时不可用，请稍后重试")
        if not response.is_success:
            raise ValueError("私密视觉服务请求失败")

        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError("私密视觉服务未返回有效描述") from exc
        choices = payload.get("choices", []) if isinstance(payload, dict) else []
        first = choices[0] if choices and isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first, dict) else None
        content: Any = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
            )
        text = str(content or "").strip()
        if not text:
            raise ValueError("私密视觉服务未返回有效描述")
        if len(text) > self._max_output_chars:
            raise ValueError("私密视觉服务返回内容过长")
        return text

    async def close(self) -> None:
        await self._client.aclose()
