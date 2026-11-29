from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from paimon_gateway.model_selection import current_model_selection
from paimon_gateway.protocol import (
    BLOCKED_HERMES_EVENTS,
    SAFE_HERMES_EVENTS,
    event_frame,
)
from paimon_gateway.storage import Storage

logger = logging.getLogger(__name__)

ClientSink = Callable[[dict[str, Any]], Awaitable[None]]


class HermesClient(Protocol):
    @property
    def connected(self) -> bool: ...

    def set_event_handler(
        self, handler: Callable[[dict[str, Any]], Awaitable[None]]
    ) -> None: ...

    async def start(self) -> None: ...

    async def request(self, method: str, params: dict[str, Any]) -> Any: ...

    async def delete_session(self, session_id: str) -> bool: ...

    async def close(self) -> None: ...


@dataclass(slots=True)
class PromptJob:
    text: str
    request_id: str | None
    device_id: int
    accepted: asyncio.Future[dict[str, Any]]
    scope: str
    durable_session_id: str | None
    image_data_url: str | None = None
    image_filename: str | None = None
    file_data_url: str | None = None
    file_name: str | None = None


class SessionHub:
    REQUEST_ID_CACHE_SIZE = 512
    EVENT_REPLAY_CACHE_SIZE = 1024
    REPEATED_LONG_BLOCK_LENGTH = 24
    REPEATED_MEDIUM_BLOCK_LENGTH = 8
    REPEATED_LONG_BLOCK_COUNT = 3
    REPEATED_MEDIUM_BLOCK_COUNT = 5
    REPEATED_SHORT_BLOCK_COUNT = 6
    SCOPE_QUEUE_DRAIN_TIMEOUT_SECONDS = 10
    SCOPE_OPERATION_WAIT_SECONDS = 15
    PROMPT_WORKER_CANCEL_TIMEOUT_SECONDS = 1
    REPLAY_DEDUP_EVENT_TYPES = frozenset(
        {
            "message.complete",
            "error",
            "clarify.request",
            "approval.request",
            *BLOCKED_HERMES_EVENTS,
        }
    )
    SETTING_KEY = "canonical_hermes_session_id"
    PRIVATE_SETTING_KEY = "private_hermes_session_id"
    ACTIVE_SCOPE_SETTING_KEY = "active_session_scope"
    MODEL_SETTING_KEY = "canonical_hermes_model_selection"
    PRIVATE_MODEL_SETTING_KEY = "private_hermes_model_selection"
    CANONICAL_DEFAULT_MODEL_SELECTION = "grok-4.7 --provider grok"
    DEFAULT_MODEL_SELECTION = "gpt-5.6-sol --provider gpt"
    MODEL_PROVIDERS = (
        {
            "slug": "grok",
            "name": "Grok",
            "authenticated": True,
            "models": [
                "grok-4.7",
                "grok-4.5",
                "grok-4.3",
                "grok-build-0.1",
                "grok-composer-2.5-fast",
            ],
        },
        {
            "slug": "gpt",
            "name": "GPT",
            "authenticated": True,
            "models": [
                "gpt-5.5",
                "gpt-5.6",
                "gpt-5.6-sol",
            ],
        },
    )

    def __init__(
        self,
        *,
        client: HermesClient,
        storage: Storage,
        source: str,
        cwd: str,
        max_pending_prompts: int,
        turn_timeout_seconds: int,
    ) -> None:
        self._client = client
        self._storage = storage
        self._source = source
        self._cwd = cwd
        self._live_session_ids: dict[str, str | None] = {
            "canonical": None,
            "private": None,
        }
        self._durable_session_id: str | None = storage.get_setting(self.SETTING_KEY)
        self._private_session_id: str | None = storage.get_setting(
            self.PRIVATE_SETTING_KEY
        )
        stored_scope = storage.get_setting(self.ACTIVE_SCOPE_SETTING_KEY)
        self._active_scope = (
            "private"
            if stored_scope == "private" and self._private_session_id
            else "canonical"
        )
        self._session_lock = asyncio.Lock()
        self._model_lock = asyncio.Lock()
        self._pending_model_restore: dict[str, str] = {}
        self._scope_lock = asyncio.Lock()
        self._scope_operations: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._clients: set[ClientSink] = set()
        self._prompt_queue: asyncio.Queue[PromptJob] = asyncio.Queue(
            maxsize=max_pending_prompts
        )
        self._prompt_worker: asyncio.Task[None] | None = None
        self._active_prompt_job: PromptJob | None = None
        self._turn_done: asyncio.Future[dict[str, Any]] | None = None
        self._active_request_id: str | None = None
        self._request_results: OrderedDict[
            tuple[int, str], asyncio.Future[dict[str, Any]]
        ] = OrderedDict()
        self._recent_upstream_events: OrderedDict[str, None] = OrderedDict()
        self._event_epoch = 0
        self._turn_complete_broadcast = False
        self._last_message_block = ""
        self._repeated_message_blocks = 0
        self._repetition_guard_triggered = False
        self._turn_timeout_seconds = turn_timeout_seconds
        self._closed = False
        client.set_event_handler(self._on_hermes_event)

    @property
    def connected(self) -> bool:
        return self._client.connected

    @property
    def durable_session_id(self) -> str | None:
        return self._durable_session_id

    @property
    def active_scope(self) -> str:
        return self._active_scope

    @property
    def active_session_id(self) -> str | None:
        return self._durable_id_for(self._active_scope)

    async def start(self) -> None:
        self._closed = False
        await self._client.start()
        self._start_prompt_worker()

    async def close(self) -> None:
        self._closed = True
        if self._prompt_worker is not None:
            self._prompt_worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._prompt_worker
            self._prompt_worker = None
        await self._client.close()

    def add_client(self, sink: ClientSink) -> None:
        self._clients.add(sink)

    def remove_client(self, sink: ClientSink) -> None:
        self._clients.discard(sink)

    async def open_session(self) -> dict[str, Any]:
        async with self._scope_lock:
            try:
                history = await self.history()
            except Exception as exc:
                if self._active_scope != "private" or not self._is_missing_session_error(exc):
                    raise
                logger.warning(
                    "Stored private Hermes session no longer exists; returning to canonical"
                )
                self._live_session_ids["private"] = None
                self._private_session_id = None
                self._storage.delete_setting(self.PRIVATE_SETTING_KEY)
                self._storage.delete_setting(self.PRIVATE_MODEL_SETTING_KEY)
                self._set_active_scope("canonical")
                history = await self.history()
                return self._ready_frame(
                    history=history,
                    fresh=False,
                    reason="private.missing",
                )
            return self._ready_frame(history=history, fresh=False)

    async def submit_prompt(
        self,
        *,
        text: str,
        request_id: str | None,
        device_id: int,
        image_data_url: str | None = None,
        image_filename: str | None = None,
        file_data_url: str | None = None,
        file_name: str | None = None,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        duplicate: asyncio.Future[dict[str, Any]] | None = None
        request_key = (device_id, request_id) if request_id else None
        async with self._scope_lock:
            if request_key and request_key in self._request_results:
                duplicate = self._request_results[request_key]
                self._request_results.move_to_end(request_key)
            else:
                accepted: asyncio.Future[dict[str, Any]] = loop.create_future()
                if request_key:
                    self._request_results[request_key] = accepted
                    self._trim_request_results()
                job = PromptJob(
                    text=text,
                    request_id=request_id,
                    device_id=device_id,
                    accepted=accepted,
                    scope=self._active_scope,
                    durable_session_id=self.active_session_id,
                    image_data_url=image_data_url,
                    image_filename=image_filename,
                    file_data_url=file_data_url,
                    file_name=file_name,
                )
                try:
                    self._prompt_queue.put_nowait(job)
                except asyncio.QueueFull:
                    if request_key:
                        self._request_results.pop(request_key, None)
                    accepted.cancel()
                    raise
        if duplicate is not None:
            return await asyncio.shield(duplicate)
        await self._broadcast(
            event_frame(
                "prompt.queued",
                session_id=job.durable_session_id,
                request_id=request_id,
                payload={"position": self._prompt_queue.qsize()},
            )
        )
        return await asyncio.shield(accepted)

    async def interrupt(self) -> Any:
        result = await self._request_in_session("session.interrupt")
        if self._turn_done is not None and not self._turn_done.done():
            self._turn_done.set_result({"status": "interrupted"})
        return result

    async def respond_clarify(self, request_id: str, answer: str) -> Any:
        return await self._request_in_session(
            "clarify.respond",
            {"request_id": request_id, "answer": answer},
        )

    async def respond_approval(self, request_id: str, choice: str) -> Any:
        if choice not in {"once", "session", "always", "deny"}:
            raise ValueError("Unsupported approval choice")
        return await self._request_in_session(
            "approval.respond",
            {
                "request_id": request_id,
                "choice": choice,
            },
        )

    async def history(self) -> Any:
        history = await self._request_in_session("session.history")
        if not isinstance(history, dict) or not isinstance(history.get("messages"), list):
            return history
        session_id = self.active_session_id or "unknown-session"
        messages: list[Any] = []
        for index, candidate in enumerate(history["messages"]):
            if not isinstance(candidate, dict) or candidate.get("id"):
                messages.append(candidate)
                continue
            serialized = json.dumps(candidate, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256(
                f"{session_id}\0{index}\0{serialized}".encode()
            ).hexdigest()
            messages.append({**candidate, "id": f"hm_{digest}"})
        return {**history, "messages": messages}

    async def history_snapshot(self) -> tuple[str | None, Any]:
        async with self._scope_lock:
            return self.active_session_id, await self.history()

    async def model_options(self) -> Any:
        selection = current_model_selection(
            self._storage.get_setting(self._model_setting_key())
            or (
                self.CANONICAL_DEFAULT_MODEL_SELECTION if self._active_scope == "canonical"
                else self.DEFAULT_MODEL_SELECTION
            )
        )
        model, provider = self._parse_model_selection(selection)
        return {
            "providers": list(self.MODEL_PROVIDERS),
            "model": model,
            "provider": provider,
            "selection": selection,
            "source": "gateway-cache",
        }

    async def set_model(self, value: str, *, confirm_expensive: bool = False) -> Any:
        if not value.strip() or len(value) > 200:
            raise ValueError("A valid model selection is required")
        async with self._scope_lock, self._model_lock:
            selection = current_model_selection(value)
            session_selection = (
                selection
                if "--session" in selection.split()
                else f"{selection} --session"
            )
            result = await self._request_in_session(
                "config.set",
                {
                    "key": "model",
                    "value": session_selection,
                    "confirm_expensive_model": confirm_expensive,
                },
            )
            if (
                not isinstance(result, dict)
                or result.get("confirm_required") is not True
            ):
                self._storage.set_setting(self._model_setting_key(), selection)
                self._pending_model_restore.pop(self._active_scope, None)
                if isinstance(result, dict):
                    result = {**result, "value": selection}
            return result

    async def open_private_session(
        self, *, fresh: bool = True, request_id: str | None = None
    ) -> dict[str, Any]:
        operation = "private.create" if fresh else "private.open"
        return await self._run_scope_operation(
            operation,
            lambda: self._open_private_session(fresh=fresh, request_id=request_id),
            request_id=request_id,
        )

    async def _open_private_session(
        self, *, fresh: bool, request_id: str | None
    ) -> dict[str, Any]:
        async with self._scope_lock:
            await self._prepare_scope_change()
            if not fresh:
                if self._private_session_id is None:
                    raise ValueError("No current private session exists")
                await self._ensure_session("private")
                self._set_active_scope("private")
                frame = self._ready_frame(
                    history=await self.history(), fresh=False, request_id=request_id
                )
                await self._broadcast(frame)
                return frame

            previous_private_live = self._live_session_ids["private"]
            previous_private_durable = self._private_session_id
            if previous_private_live is None and self._private_session_id is not None:
                with contextlib.suppress(Exception):
                    previous_private_live = await self._ensure_session("private")
            if previous_private_live is not None:
                with contextlib.suppress(Exception):
                    await self._client.request(
                        "session.close", {"session_id": previous_private_live}
                    )
            if previous_private_durable is not None:
                with contextlib.suppress(Exception):
                    await self._client.delete_session(previous_private_durable)
            selection = current_model_selection(
                self._storage.get_setting(self.PRIVATE_MODEL_SETTING_KEY)
                or self.DEFAULT_MODEL_SELECTION
            )
            model, provider = self._parse_model_selection(selection)
            created = await self._client.request(
                "session.create",
                {
                    "title": f"派蒙私密会话-{secrets.token_hex(4)}",
                    "cwd": self._cwd,
                    "source": self._source,
                    "close_on_disconnect": False,
                    "model": model,
                    "provider": provider,
                },
            )
            live = str(created["session_id"])
            durable = str(created.get("stored_session_id") or live)

            self._live_session_ids["private"] = live
            self._private_session_id = durable
            self._storage.set_setting(self.PRIVATE_SETTING_KEY, durable)
            self._storage.set_setting(self.PRIVATE_MODEL_SETTING_KEY, selection)
            self._set_active_scope("private")
            frame = self._ready_frame(
                history={"count": 0, "messages": []},
                fresh=True,
                reason="private.created",
                model=selection,
                request_id=request_id,
            )
            await self._broadcast(frame)
            return frame

    async def open_canonical_session(
        self, *, request_id: str | None = None
    ) -> dict[str, Any]:
        return await self._run_scope_operation(
            "canonical.open",
            lambda: self._open_canonical_session(request_id=request_id),
            request_id=request_id,
        )

    async def _open_canonical_session(
        self, *, request_id: str | None
    ) -> dict[str, Any]:
        async with self._scope_lock:
            await self._prepare_scope_change()
            await self._ensure_session("canonical")
            self._set_active_scope("canonical")
            frame = self._ready_frame(
                history=await self.history(),
                fresh=False,
                reason="canonical.selected",
                request_id=request_id,
            )
            await self._broadcast(frame)
            return frame

    async def delete_private_session(
        self, *, request_id: str | None = None
    ) -> dict[str, Any]:
        return await self._run_scope_operation(
            "private.delete",
            lambda: self._delete_private_session(request_id=request_id),
            request_id=request_id,
        )

    async def _delete_private_session(
        self, *, request_id: str | None
    ) -> dict[str, Any]:
        async with self._scope_lock:
            await self._prepare_scope_change()
            if self._active_scope != "private" or self._private_session_id is None:
                raise ValueError("Only the current private session can be deleted")

            private_live = self._live_session_ids["private"]
            private_durable = self._private_session_id
            if private_live is not None:
                with contextlib.suppress(Exception):
                    await self._client.request(
                        "session.close", {"session_id": private_live}
                    )
            deleted_remotely = False
            try:
                deleted_remotely = await self._client.delete_session(private_durable)
            except Exception as exc:
                logger.warning(
                    "Could not delete isolated private Hermes session: %s",
                    type(exc).__name__,
                )

            self._live_session_ids["private"] = None
            self._private_session_id = None
            self._storage.delete_setting(self.PRIVATE_SETTING_KEY)
            self._storage.delete_setting(self.PRIVATE_MODEL_SETTING_KEY)
            self._set_active_scope("canonical")
            await self._ensure_session("canonical")
            frame = self._ready_frame(
                history=await self.history(),
                fresh=False,
                reason="private.deleted",
                deleted_remotely=deleted_remotely,
                request_id=request_id,
            )
            await self._broadcast(frame)
            return frame

    async def _run_scope_operation(
        self,
        operation: str,
        action: Callable[[], Awaitable[dict[str, Any]]],
        *,
        request_id: str | None,
    ) -> dict[str, Any]:
        task = self._scope_operations.get(operation)
        coalesced = task is not None and not task.done()
        if task is None or task.done():
            task = asyncio.create_task(action(), name=f"paimon-scope-{operation}")
            self._scope_operations[operation] = task

            def clear_finished(finished: asyncio.Task[dict[str, Any]]) -> None:
                if self._scope_operations.get(operation) is finished:
                    self._scope_operations.pop(operation, None)

            task.add_done_callback(clear_finished)
        result = await asyncio.wait_for(
            asyncio.shield(task), timeout=self.SCOPE_OPERATION_WAIT_SECONDS
        )
        if coalesced and request_id and result.get("request_id") != request_id:
            await self._broadcast({**result, "request_id": request_id})
        return result

    async def _prepare_scope_change(self) -> None:
        """Stop active work before changing the shared session scope."""
        while True:
            try:
                queued = self._prompt_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if not queued.accepted.done():
                queued.accepted.set_exception(
                    RuntimeError("Request cancelled because the conversation changed")
                )
            await self._broadcast(
                event_frame(
                    "error",
                    session_id=queued.durable_session_id,
                    request_id=queued.request_id,
                    payload={"message": "本轮已中断，会话正在切换。"},
                )
            )
            self._prompt_queue.task_done()

        turn_done = self._turn_done
        if turn_done is not None and not turn_done.done():
            active_live = self._live_session_ids[self._active_scope]
            if active_live:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(
                        self._client.request(
                            "session.interrupt", {"session_id": active_live}
                        ),
                        timeout=5,
                    )
            if not turn_done.done():
                turn_done.set_result({"status": "interrupted-for-scope-change"})

        # message.complete is broadcast before the queue worker clears its turn
        # bookkeeping. Waiting here removes that one-event-loop race as well as
        # making an explicit user switch recover a genuinely stuck turn.
        try:
            await asyncio.wait_for(
                self._prompt_queue.join(),
                timeout=self.SCOPE_QUEUE_DRAIN_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            logger.error("Prompt queue did not stop before a session scope change")
            await self._recover_stuck_prompt_worker()

    async def _recover_stuck_prompt_worker(self) -> None:
        active_job = self._active_prompt_job
        active_request_id = self._active_request_id
        active_session_id = (
            active_job.durable_session_id if active_job is not None else self.active_session_id
        )
        cancellation_error = RuntimeError(
            "Request cancelled because the conversation changed"
        )
        if active_job is not None and not active_job.accepted.done():
            active_job.accepted.set_exception(cancellation_error)
        await self._broadcast(
            event_frame(
                "error",
                session_id=active_session_id,
                request_id=active_request_id,
                payload={"message": "本轮已中断，会话正在切换。"},
            )
        )
        await self._finish_client_turn(
            session_id=active_session_id,
            request_id=active_request_id,
            status="scope_changed",
        )

        worker = self._prompt_worker
        if worker is not None:
            worker.cancel()
            await asyncio.wait(
                {worker}, timeout=self.PROMPT_WORKER_CANCEL_TIMEOUT_SECONDS
            )
            if not worker.done():
                self._prompt_queue = asyncio.Queue(
                    maxsize=self._prompt_queue.maxsize
                )
        self._prompt_worker = None
        self._turn_done = None
        self._active_request_id = None
        self._active_prompt_job = None

        while True:
            try:
                queued = self._prompt_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if not queued.accepted.done():
                queued.accepted.set_exception(cancellation_error)
            self._prompt_queue.task_done()
        self._start_prompt_worker()

    def _start_prompt_worker(self) -> None:
        if self._closed:
            return
        if self._prompt_worker is not None and not self._prompt_worker.done():
            return
        self._prompt_worker = asyncio.create_task(
            self._run_prompt_queue(), name="paimon-prompt-queue"
        )

    def _set_active_scope(self, scope: str) -> None:
        self._active_scope = scope
        self._storage.set_setting(self.ACTIVE_SCOPE_SETTING_KEY, scope)

    def _durable_id_for(self, scope: str) -> str | None:
        return (
            self._private_session_id
            if scope == "private"
            else self._durable_session_id
        )

    def _model_setting_key(self, scope: str | None = None) -> str:
        return (
            self.PRIVATE_MODEL_SETTING_KEY
            if (scope or self._active_scope) == "private"
            else self.MODEL_SETTING_KEY
        )

    def _ready_frame(
        self,
        *,
        history: Any,
        fresh: bool,
        request_id: str | None = None,
        **payload: Any,
    ) -> dict[str, Any]:
        return event_frame(
            "session.ready",
            session_id=self.active_session_id,
            request_id=request_id,
            payload={
                "hermes_session_id": self.active_session_id,
                "session_scope": self._active_scope,
                "fresh": fresh,
                "history": history,
                "connected": self.connected,
                **payload,
            },
        )

    @staticmethod
    def _parse_model_selection(selection: str) -> tuple[str, str]:
        selection = selection.removesuffix(" --session").strip()
        marker = " --provider "
        if marker in selection:
            model, provider = selection.rsplit(marker, 1)
            return model.strip(), provider.strip()
        parts = selection.split(":")
        if len(parts) >= 3 and parts[0] == "custom":
            return ":".join(parts[2:]).strip(), ":".join(parts[:2]).strip()
        return selection.strip(), ""

    async def _ensure_session(self, scope: str | None = None) -> str:
        resolved_scope = scope or self._active_scope
        live = self._live_session_ids[resolved_scope]
        if live:
            return live
        async with self._session_lock:
            live = self._live_session_ids[resolved_scope]
            if live:
                return live
            durable = self._durable_id_for(resolved_scope)
            model_key = self._model_setting_key(resolved_scope)
            stored_selection = self._storage.get_setting(model_key) or ""
            selection = current_model_selection(
                stored_selection
                or (self.CANONICAL_DEFAULT_MODEL_SELECTION if resolved_scope == "canonical" else "")
            )
            model, provider = self._parse_model_selection(selection)
            if durable:
                try:
                    resumed = await self._client.request(
                        "session.resume",
                        {
                            "session_id": durable,
                            "source": self._source,
                            "close_on_disconnect": False,
                        },
                    )
                except Exception as exc:
                    if resolved_scope == "private":
                        logger.warning(
                            "Could not resume isolated private Hermes session: %s",
                            type(exc).__name__,
                        )
                        raise
                    logger.warning(
                        "Could not resume canonical Hermes session; creating a new one: %s",
                        type(exc).__name__,
                    )
                else:
                    live = str(resumed["session_id"])
                    if selection:
                        self._pending_model_restore[resolved_scope] = live
                    self._live_session_ids[resolved_scope] = live
                    resumed_durable = str(
                        resumed.get("stored_session_id") or resumed.get("resumed") or durable
                    )
                    if resolved_scope == "canonical":
                        self._set_durable_session(resumed_durable)
                    else:
                        self._private_session_id = resumed_durable
                        self._storage.set_setting(self.PRIVATE_SETTING_KEY, resumed_durable)
                    return live
            if resolved_scope == "private":
                raise RuntimeError("No current private session exists")
            created = await self._client.request(
                "session.create",
                {
                    "title": "派蒙共享会话",
                    "cwd": self._cwd,
                    "source": self._source,
                    "close_on_disconnect": False,
                    "model": model,
                    "provider": provider,
                },
            )
            live = str(created["session_id"])
            self._live_session_ids["canonical"] = live
            created_durable = str(created.get("stored_session_id") or live)
            self._set_durable_session(created_durable)
            if stored_selection != selection:
                self._storage.set_setting(model_key, selection)
            return live

    def _set_durable_session(self, session_id: str) -> None:
        self._durable_session_id = session_id
        self._storage.set_setting(self.SETTING_KEY, session_id)

    @staticmethod
    def _is_missing_session_error(exc: Exception) -> bool:
        return getattr(exc, "code", None) in {4001, 4007} or "session not found" in str(
            exc
        ).lower()

    async def _forget_live_session(self, scope: str, expected: str) -> None:
        async with self._session_lock:
            if self._live_session_ids[scope] == expected:
                self._live_session_ids[scope] = None

    async def _request_in_session(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Retry one session-scoped control call after a stale live id."""
        scope = self._active_scope
        for attempt in range(2):
            live = await self._ensure_session(scope)
            try:
                return await self._client.request(
                    method,
                    {"session_id": live, **(params or {})},
                )
            except Exception as exc:
                if attempt == 0 and self._is_missing_session_error(exc):
                    await self._forget_live_session(scope, live)
                    continue
                raise
        raise RuntimeError("unreachable session retry state")

    async def _detach_image(self, live: str, path: str | None) -> None:
        if not path:
            return
        with contextlib.suppress(Exception):
            await self._client.request(
                "image.detach", {"session_id": live, "path": path}
            )

    async def _restore_resumed_model(self, scope: str, live: str) -> None:
        # Hermes resumes history without accepting a session-level model override.
        async with self._model_lock:
            if self._pending_model_restore.get(scope) != live:
                return
            key = self._model_setting_key(scope)
            stored = self._storage.get_setting(key) or self.CANONICAL_DEFAULT_MODEL_SELECTION
            selection = current_model_selection(stored)
            value = selection if "--session" in selection.split() else f"{selection} --session"
            result = await self._client.request(
                "config.set", {"session_id": live, "key": "model", "value": value}
            )
            if isinstance(result, dict) and result.get("confirm_required"):
                raise ValueError(result.get("confirm_message") or "Model confirmation required")
            if selection != stored:
                self._storage.set_setting(key, selection)
            self._pending_model_restore.pop(scope)

    async def _submit_job(self, job: PromptJob) -> tuple[Any, str, str | None]:
        """Attach and submit atomically, retrying only a proven stale session."""
        for attempt in range(2):
            live = await self._ensure_session(job.scope)
            attached_path: str | None = None
            try:
                await self._restore_resumed_model(job.scope, live)
                if job.image_data_url:
                    attached = await self._client.request(
                        "image.attach_bytes",
                        {
                            "session_id": live,
                            "content_base64": job.image_data_url,
                            "filename": job.image_filename or "paimon-camera.jpg",
                        },
                    )
                    if isinstance(attached, dict):
                        attached_path = str(attached.get("path") or "") or None
                prompt_text = job.text
                if job.file_data_url:
                    attached_file = await self._client.request(
                        "file.attach",
                        {
                            "session_id": live,
                            "data_url": job.file_data_url,
                            "name": job.file_name or "attachment",
                        },
                    )
                    if isinstance(attached_file, dict):
                        file_ref = str(attached_file.get("ref_text") or "").strip()
                        if file_ref:
                            prompt_text = f"{prompt_text}\n\n[用户附件]\n{file_ref}"
                result = await self._client.request(
                    "prompt.submit", {"session_id": live, "text": prompt_text}
                )
                return result, live, attached_path
            except Exception as exc:
                await self._detach_image(live, attached_path)
                if attempt == 0 and self._is_missing_session_error(exc):
                    await self._forget_live_session(job.scope, live)
                    continue
                raise
        raise RuntimeError("unreachable prompt retry state")

    async def _run_prompt_queue(self) -> None:
        worker = asyncio.current_task()
        prompt_queue = self._prompt_queue
        while True:
            if self._prompt_worker is not worker:
                return
            job = await prompt_queue.get()
            self._active_prompt_job = job
            attached_live: str | None = None
            attached_path: str | None = None
            try:
                self._event_epoch += 1
                self._turn_complete_broadcast = False
                self._last_message_block = ""
                self._repeated_message_blocks = 0
                self._repetition_guard_triggered = False
                self._turn_done = asyncio.get_running_loop().create_future()
                self._active_request_id = job.request_id
                result, attached_live, attached_path = await self._submit_job(job)
                if self._prompt_worker is not worker:
                    raise asyncio.CancelledError
                accepted_frame = event_frame(
                    "prompt.accepted",
                    session_id=job.durable_session_id,
                    request_id=job.request_id,
                    payload={"status": (result or {}).get("status", "streaming")},
                )
                if not job.accepted.done():
                    job.accepted.set_result(accepted_frame)
                await self._broadcast(accepted_frame)
                turn_timeout = (
                    min(self._turn_timeout_seconds, 120)
                    if job.image_data_url
                    else self._turn_timeout_seconds
                )
                await asyncio.wait_for(self._turn_done, timeout=turn_timeout)
            except TimeoutError:
                if attached_live:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(
                            self._client.request(
                                "session.interrupt", {"session_id": attached_live}
                            ),
                            timeout=5,
                        )
                error = (
                    "视觉请求超时，请重试或改用文字描述。"
                    if job.image_data_url
                    else "请求超时，请重试。"
                )
                if not job.accepted.done():
                    job.accepted.set_exception(TimeoutError(error))
                await self._broadcast(
                    event_frame(
                        "error",
                        session_id=job.durable_session_id,
                        request_id=job.request_id,
                        payload={"message": error},
                    )
                )
                await self._finish_client_turn(
                    session_id=job.durable_session_id,
                    request_id=job.request_id,
                    status="timeout",
                )
            except Exception as exc:
                if not job.accepted.done():
                    job.accepted.set_exception(exc)
                await self._broadcast(
                    event_frame(
                        "error",
                        session_id=job.durable_session_id,
                        request_id=job.request_id,
                        payload={"message": f"Prompt failed: {type(exc).__name__}"},
                    )
                )
                await self._finish_client_turn(
                    session_id=job.durable_session_id,
                    request_id=job.request_id,
                    status="error",
                )
            finally:
                if attached_live and attached_path:
                    await self._detach_image(attached_live, attached_path)
                if self._active_prompt_job is job:
                    self._turn_done = None
                    self._active_request_id = None
                    self._active_prompt_job = None
                self._trim_request_results()
                prompt_queue.task_done()

    async def _on_hermes_event(self, frame: dict[str, Any]) -> None:
        params = frame.get("params") or {}
        if not isinstance(params, dict):
            return
        event_type = str(params.get("type") or "")
        event_session_id = str(params.get("session_id") or "")
        active_live = self._live_session_ids[self._active_scope]
        if event_session_id and event_session_id != active_live:
            return
        payload = params.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        if event_type not in SAFE_HERMES_EVENTS and event_type not in BLOCKED_HERMES_EVENTS:
            return
        if self._is_upstream_replay(frame, params, event_type, event_session_id, payload):
            logger.warning("Dropped replayed Hermes event: type=%s", event_type)
            return

        if event_type in BLOCKED_HERMES_EVENTS:
            request_id = str(payload.get("request_id") or "")
            if request_id:
                method = "secret.respond" if event_type == "secret.request" else "sudo.respond"
                key = "value" if event_type == "secret.request" else "password"
                asyncio.create_task(
                    self._deny_sensitive_request(method, key, request_id),
                    name=f"deny-{event_type}",
                )
            await self._broadcast(
                event_frame(
                    "security.blocked",
                    session_id=self.active_session_id,
                    payload={"request_type": event_type},
                )
            )
            return

        if event_type == "message.delta" and self._is_repeated_message_block(payload):
            await self._stop_repeating_turn()
            return

        outgoing = event_frame(
            event_type,
            session_id=self.active_session_id,
            request_id=self._active_request_id,
            payload=payload,
        )
        if event_type == "message.complete":
            self._turn_complete_broadcast = True
        await self._broadcast(outgoing)
        turn_done = self._turn_done
        if event_type == "error" and turn_done is not None and not turn_done.done():
            await self._finish_client_turn(
                session_id=self.active_session_id,
                request_id=self._active_request_id,
                status="error",
            )
        if (
            event_type in {"message.complete", "error"}
            and turn_done is not None
            and not turn_done.done()
        ):
            turn_done.set_result(payload)

    def _trim_request_results(self) -> None:
        while len(self._request_results) > self.REQUEST_ID_CACHE_SIZE:
            completed_key = next(
                (
                    request_key
                    for request_key, result in self._request_results.items()
                    if result.done()
                ),
                None,
            )
            if completed_key is None:
                return
            self._request_results.pop(completed_key, None)

    def _is_upstream_replay(
        self,
        frame: dict[str, Any],
        params: dict[str, Any],
        event_type: str,
        event_session_id: str,
        payload: dict[str, Any],
    ) -> bool:
        event_marker: tuple[str, Any] | None = None
        for marker_name in ("event_id", "sequence", "seq"):
            params_marker = params.get(marker_name)
            if params_marker is not None and params_marker != "":
                event_marker = (marker_name, params_marker)
                break
            frame_marker = frame.get(marker_name)
            if frame_marker is not None and frame_marker != "":
                event_marker = (marker_name, frame_marker)
                break

        if event_marker is not None:
            fingerprint_source: Any = (
                "upstream-id",
                event_session_id,
                event_type,
                event_marker,
            )
        elif event_type in self.REPLAY_DEDUP_EVENT_TYPES:
            fingerprint_source = (
                "turn-payload",
                self._event_epoch,
                event_session_id,
                event_type,
                payload,
            )
        else:
            return False

        try:
            serialized = json.dumps(
                fingerprint_source,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
        except (TypeError, ValueError):
            return False
        fingerprint = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

        if fingerprint in self._recent_upstream_events:
            self._recent_upstream_events.move_to_end(fingerprint)
            return True
        self._recent_upstream_events[fingerprint] = None
        if len(self._recent_upstream_events) > self.EVENT_REPLAY_CACHE_SIZE:
            self._recent_upstream_events.popitem(last=False)
        return False

    def _is_repeated_message_block(self, payload: dict[str, Any]) -> bool:
        turn_done = self._turn_done
        if (
            turn_done is None
            or turn_done.done()
            or self._repetition_guard_triggered
        ):
            return False
        text = str(payload.get("text") or "")
        normalized = " ".join(text.split())
        if not normalized or not any(character.isalnum() for character in normalized):
            self._last_message_block = ""
            self._repeated_message_blocks = 0
            return False
        if len(normalized) >= self.REPEATED_LONG_BLOCK_LENGTH:
            trigger_count = self.REPEATED_LONG_BLOCK_COUNT
        elif len(normalized) >= self.REPEATED_MEDIUM_BLOCK_LENGTH:
            trigger_count = self.REPEATED_MEDIUM_BLOCK_COUNT
        else:
            trigger_count = self.REPEATED_SHORT_BLOCK_COUNT
        if normalized == self._last_message_block:
            self._repeated_message_blocks += 1
        else:
            self._last_message_block = normalized
            self._repeated_message_blocks = 1
        if self._repeated_message_blocks < trigger_count:
            return False
        self._repetition_guard_triggered = True
        return True

    async def _stop_repeating_turn(self) -> None:
        logger.error("Interrupting Hermes turn after repeated identical message blocks")
        await self._broadcast(
            event_frame(
                "error",
                session_id=self.active_session_id,
                request_id=self._active_request_id,
                payload={"message": "检测到模型连续复读，本轮已自动中断。"},
            )
        )
        active_live = self._live_session_ids[self._active_scope]
        if active_live:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    self._client.request(
                        "session.interrupt", {"session_id": active_live}
                    ),
                    timeout=5,
                )
        turn_done = self._turn_done
        if turn_done is not None and not turn_done.done():
            await self._finish_client_turn(
                session_id=self.active_session_id,
                request_id=self._active_request_id,
                status="repetition_guard",
            )
            if not turn_done.done():
                turn_done.set_result({"status": "repetition_guard"})

    async def _finish_client_turn(
        self,
        *,
        session_id: str | None,
        request_id: str | None,
        status: str,
    ) -> None:
        if self._turn_complete_broadcast:
            return
        self._turn_complete_broadcast = True
        await self._broadcast(
            event_frame(
                "message.complete",
                session_id=session_id,
                request_id=request_id,
                payload={"text": "", "status": status},
            )
        )

    async def _deny_sensitive_request(
        self, method: str, key: str, request_id: str
    ) -> None:
        active_live = self._live_session_ids[self._active_scope]
        if not active_live:
            return
        with contextlib.suppress(Exception):
            await self._client.request(
                method,
                {
                    "session_id": active_live,
                    "request_id": request_id,
                    key: "",
                },
            )

    async def _broadcast(self, frame: dict[str, Any]) -> None:
        if not self._clients:
            return
        clients = list(self._clients)
        results = await asyncio.gather(
            *(client(frame) for client in clients), return_exceptions=True
        )
        for client, result in zip(clients, results, strict=True):
            if isinstance(result, Exception):
                self._clients.discard(client)
