from __future__ import annotations

import base64
from pathlib import Path

import pytest

from paimon_gateway.config import Settings
from paimon_gateway.independent import service as independent_service
from paimon_gateway.independent.service import IndependentChatService
from paimon_gateway.independent.storage import PrivateConversationStore


def encryption_key() -> str:
    return base64.urlsafe_b64encode(b"c" * 32).decode("ascii")


class SequencedProvider:
    def __init__(self, *responses: str | BaseException) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def list_models(self) -> set[str]:
        return {"grok-4.5"}

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls.append(
            {"model": model, "messages": messages, "max_tokens": max_tokens}
        )
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def make_service(
    database: Path,
    provider: SequencedProvider,
    *,
    budget: int = 400,
    threshold: float = 0.8,
    recent_turns: int = 1,
) -> tuple[PrivateConversationStore, IndependentChatService]:
    store = PrivateConversationStore(database, encryption_key())
    estimator = independent_service.ConservativeTokenEstimator(
        chars_per_token=1.0,
        per_message_overhead=0,
        request_overhead=0,
    )
    service = IndependentChatService(
        store=store,
        provider=provider,
        allowed_models=("grok-4.5",),
        default_model="grok-4.5",
        output_token_limit=8_000,
        context_token_budget=budget,
        context_summary_threshold=threshold,
        context_recent_turns=recent_turns,
        token_estimator=estimator,
    )
    return store, service


def seed_turns(
    store: PrivateConversationStore,
    *,
    device_id: int,
    conversation_id: str,
    turns: int,
    text_chars: int,
) -> list[str]:
    texts: list[str] = []
    for index in range(turns):
        for role in ("user", "assistant"):
            text = f"{role}-{index}-" + (str(index % 10) * text_chars)
            store.append_message(
                device_id=device_id,
                conversation_id=conversation_id,
                role=role,
                text=text,
            )
            texts.append(text)
    return texts


@pytest.mark.asyncio
async def test_over_threshold_summarizes_old_messages_and_sends_summary(
    tmp_path: Path,
) -> None:
    provider = SequencedProvider("压缩后的摘要", "当前问题的回复")
    database = tmp_path / "state.sqlite"
    store, service = make_service(database, provider)
    try:
        conversation = service.create_conversation(device_id=1)
        seeded = seed_turns(
            store,
            device_id=1,
            conversation_id=conversation.id,
            turns=2,
            text_chars=70,
        )

        result = await service.submit_prompt(
            device_id=1,
            conversation_id=conversation.id,
            text="本轮问题",
            request_id="summary-success",
            persona_id="setsuna",
        )

        assert result.text == "当前问题的回复"
        assert len(provider.calls) == 2
        summary_call, answer_call = provider.calls
        assert summary_call["model"] == answer_call["model"] == "grok-4.5"
        assert summary_call["max_tokens"] == answer_call["max_tokens"] == 8_000
        assert seeded[0] in summary_call["messages"][-1]["content"]
        assert seeded[1] in summary_call["messages"][-1]["content"]
        assert "小木曾雪菜" not in str(summary_call["messages"])
        assert answer_call["messages"][0]["content"].startswith(conversation.system_prompt)
        assert "本轮以小木曾雪菜的身份回应" in answer_call["messages"][0]["content"]
        saved = store.get_conversation(1, conversation.id)
        assert saved.system_prompt == conversation.system_prompt
        assert [message["role"] for message in answer_call["messages"]] == [
            "system",
            "system",
            "user",
            "assistant",
            "user",
        ]
        assert "压缩后的摘要" in answer_call["messages"][1]["content"]
        assert [message.text for message in service.list_messages(1, conversation.id)] == [
            seeded[2],
            seeded[3],
            "本轮问题",
            "当前问题的回复",
        ]
        assert store.get_context_summary(1, conversation.id).text == "压缩后的摘要"
        replay = await service.submit_prompt(
            device_id=1, conversation_id=conversation.id, text="本轮问题",
            request_id="summary-success", persona_id="chiaki",
        )
        assert replay == result
        assert len(provider.calls) == 2
        assert "压缩后的摘要".encode() not in database.read_bytes()
    finally:
        store.close()


@pytest.mark.asyncio
async def test_summary_failure_keeps_every_original_message_and_returns_clear_error(
    tmp_path: Path,
) -> None:
    assert issubclass(independent_service.ContextSummarizationError, ValueError)
    provider = SequencedProvider(RuntimeError("summary provider unavailable"))
    store, service = make_service(tmp_path / "state.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=2)
        seeded = seed_turns(
            store,
            device_id=2,
            conversation_id=conversation.id,
            turns=2,
            text_chars=70,
        )

        with pytest.raises(
            independent_service.ContextSummarizationError,
            match="summarization failed.*no existing messages were changed",
        ):
            await service.submit_prompt(
                device_id=2,
                conversation_id=conversation.id,
                text="失败时也要留下的问题",
                request_id="summary-failure",
            )

        assert [message.text for message in service.list_messages(2, conversation.id)] == [
            *seeded,
            "失败时也要留下的问题",
        ]
        assert store.get_context_summary(2, conversation.id) is None
        assert len(provider.calls) == 1
    finally:
        store.close()


@pytest.mark.asyncio
async def test_encrypted_summary_survives_gateway_restart(tmp_path: Path) -> None:
    database = tmp_path / "state.sqlite"
    first_provider = SequencedProvider("可恢复摘要", "第一次回复")
    store, service = make_service(database, first_provider)
    conversation = service.create_conversation(device_id=3)
    seeded = seed_turns(
        store,
        device_id=3,
        conversation_id=conversation.id,
        turns=2,
        text_chars=70,
    )
    await service.submit_prompt(
        device_id=3,
        conversation_id=conversation.id,
        text="第一次问题",
        request_id="before-restart",
    )
    store.close()

    second_provider = SequencedProvider("重启后的回复")
    reopened, reopened_service = make_service(database, second_provider, budget=1_000)
    try:
        await reopened_service.submit_prompt(
            device_id=3,
            conversation_id=conversation.id,
            text="重启后的问题",
            request_id="after-restart",
        )

        assert len(second_provider.calls) == 1
        messages = second_provider.calls[0]["messages"]
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "system"
        assert "可恢复摘要" in messages[1]["content"]
        assert seeded[0] not in str(messages)
        assert messages[-1] == {"role": "user", "content": "重启后的问题"}
        assert "可恢复摘要".encode() not in database.read_bytes()
    finally:
        reopened.close()


@pytest.mark.asyncio
async def test_extracted_document_text_counts_toward_context_threshold(
    tmp_path: Path,
) -> None:
    provider = SequencedProvider("文档触发的摘要", "文档回复")
    store, service = make_service(tmp_path / "state.sqlite", provider, budget=600)
    try:
        conversation = service.create_conversation(device_id=4)
        seed_turns(
            store,
            device_id=4,
            conversation_id=conversation.id,
            turns=2,
            text_chars=45,
        )
        document = "文档正文" * 65

        await service.submit_prompt(
            device_id=4,
            conversation_id=conversation.id,
            text="请分析附件",
            request_id="document-budget",
            document_text=document,
            attachment_name="budget.txt",
        )

        assert len(provider.calls) == 2
        assert document in provider.calls[1]["messages"][-1]["content"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_summary_retains_exactly_the_most_recent_24_turns(tmp_path: Path) -> None:
    provider = SequencedProvider("24轮之前的摘要", "窗口回复")
    store, service = make_service(
        tmp_path / "state.sqlite",
        provider,
        budget=2_000,
        recent_turns=24,
    )
    try:
        conversation = service.create_conversation(device_id=5)
        seeded = seed_turns(
            store,
            device_id=5,
            conversation_id=conversation.id,
            turns=30,
            text_chars=35,
        )

        await service.submit_prompt(
            device_id=5,
            conversation_id=conversation.id,
            text="第31轮问题",
            request_id="retain-24-turns",
        )

        answer_history = provider.calls[1]["messages"][2:-1]
        assert [message["content"] for message in answer_history] == seeded[-48:]
        assert len(answer_history) == 48
        persisted = service.list_messages(5, conversation.id)
        assert [message.text for message in persisted[:48]] == seeded[-48:]
        assert [message.text for message in persisted[-2:]] == ["第31轮问题", "窗口回复"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_duplicate_summary_request_id_never_repeats_summary_or_upstream(
    tmp_path: Path,
) -> None:
    provider = SequencedProvider("幂等摘要", "幂等回复")
    store, service = make_service(tmp_path / "state.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=6)
        seed_turns(
            store,
            device_id=6,
            conversation_id=conversation.id,
            turns=2,
            text_chars=70,
        )
        arguments = {
            "device_id": 6,
            "conversation_id": conversation.id,
            "text": "只摘要和提交一次",
            "request_id": "same-summary-request",
        }

        first = await service.submit_prompt(**arguments)
        duplicate = await service.submit_prompt(**arguments)

        assert duplicate == first
        assert len(provider.calls) == 2
        assert len(service.list_messages(6, conversation.id)) == 4
    finally:
        store.close()


def test_conservative_token_estimator_has_explainable_configurable_formula() -> None:
    estimator = independent_service.ConservativeTokenEstimator(
        chars_per_token=3.0,
        per_message_overhead=7,
        request_overhead=5,
    )

    assert estimator.estimate_text("abcd") == 2
    assert estimator.estimate_text("汉字") == 2
    assert estimator.estimate_messages(
        [
            {"role": "system", "content": "abcd"},
            {"role": "user", "content": "汉字"},
        ]
    ) == 5 + (7 + 2) + (7 + 2)


def test_private_context_budget_configuration_defaults_and_ranges(monkeypatch) -> None:
    monkeypatch.delenv("PAIMON_PRIVATE_CONTEXT_TOKEN_BUDGET", raising=False)
    monkeypatch.delenv("PAIMON_PRIVATE_CONTEXT_SUMMARY_THRESHOLD", raising=False)
    monkeypatch.delenv("PAIMON_PRIVATE_CONTEXT_RECENT_TURNS", raising=False)
    settings = Settings.from_env()

    assert settings.private_context_token_budget == 120_000
    assert settings.private_context_summary_threshold == 0.8
    assert settings.private_context_recent_turns == 24
    assert settings.private_output_token_limit == 8_000

    for invalid in (
        Settings(testing=True, private_context_token_budget=0),
        Settings(testing=True, private_context_summary_threshold=0),
        Settings(testing=True, private_context_summary_threshold=1.01),
        Settings(testing=True, private_context_recent_turns=0),
    ):
        with pytest.raises(ValueError, match="PAIMON_PRIVATE_CONTEXT"):
            invalid.validate()
