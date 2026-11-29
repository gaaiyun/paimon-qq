from __future__ import annotations

import json

import httpx
import pytest

from paimon_gateway.config import Settings
from paimon_gateway.independent.vision import OpenAICompatibleVisionAnalyzer


@pytest.mark.asyncio
async def test_private_vision_adapter_sends_image_and_returns_text() -> None:
    observed: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "画面里有一只白猫"}}]},
        )

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://vision.test/v1/",
    )
    analyzer = OpenAICompatibleVisionAnalyzer(
        base_url="https://vision.test/v1",
        api_key="secret",
        model="vision-model",
        client=client,
        max_tokens=512,
        max_output_chars=2_000,
    )
    try:
        assert await analyzer.analyze(
            prompt="描述画面",
            image_data_url="data:image/png;base64,AA==",
        ) == "画面里有一只白猫"
        assert len(observed) == 1
        request = observed[0]
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer secret"
        payload = json.loads(request.content)
        assert payload["model"] == "vision-model"
        assert payload["max_tokens"] == 512
        content = payload["messages"][0]["content"]
        assert content == [
            {"type": "text", "text": "描述画面"},
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64,AA=="},
            },
        ]
    finally:
        await analyzer.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "message"),
    [
        (400, "当前私密视觉模型不支持图片"),
        (503, "私密视觉服务暂时不可用，请稍后重试"),
    ],
)
async def test_private_vision_adapter_redacts_upstream_errors(
    status: int,
    message: str,
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={"error": {"message": "SECRET_UPSTREAM_BODY"}},
        )

    analyzer = OpenAICompatibleVisionAnalyzer(
        base_url="https://vision.test/v1",
        api_key="secret",
        model="vision-model",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://vision.test/v1/",
        ),
    )
    try:
        with pytest.raises(ValueError, match=message) as error:
            await analyzer.analyze(
                prompt="描述画面",
                image_data_url="data:image/png;base64,AA==",
            )
        assert "SECRET_UPSTREAM_BODY" not in str(error.value)
    finally:
        await analyzer.close()


@pytest.mark.asyncio
async def test_private_vision_adapter_rejects_empty_and_oversized_output() -> None:
    responses = iter(
        [
            httpx.Response(200, json={"choices": [{"message": {"content": ""}}]}),
            httpx.Response(
                200,
                json={"choices": [{"message": {"content": "过长描述"}}]},
            ),
        ]
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        return next(responses)

    analyzer = OpenAICompatibleVisionAnalyzer(
        base_url="https://vision.test/v1",
        api_key="secret",
        model="vision-model",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://vision.test/v1/",
        ),
        max_output_chars=3,
    )
    try:
        with pytest.raises(ValueError, match="未返回有效描述"):
            await analyzer.analyze(
                prompt="描述画面",
                image_data_url="data:image/png;base64,AA==",
            )
        with pytest.raises(ValueError, match="返回内容过长"):
            await analyzer.analyze(
                prompt="描述画面",
                image_data_url="data:image/png;base64,AA==",
            )
    finally:
        await analyzer.close()


@pytest.mark.parametrize(
    "settings",
    [
        Settings(testing=True, private_vision_base_url="https://vision.test/v1"),
        Settings(testing=True, private_vision_timeout_seconds=0),
        Settings(testing=True, private_vision_timeout_seconds=181),
        Settings(testing=True, private_vision_max_output_chars=0),
        Settings(testing=True, private_vision_max_tokens=8_001),
    ],
)
def test_private_vision_settings_reject_partial_or_invalid_values(settings: Settings) -> None:
    with pytest.raises(ValueError, match="PAIMON_PRIVATE_VISION"):
        settings.validate()
