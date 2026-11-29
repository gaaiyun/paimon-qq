from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from paimon_gateway.auth.device_sessions import origin_is_allowed
from paimon_gateway.independent.attachments import extract_document_text
from paimon_gateway.protocol import CLIENT_METHODS, ClientFrame, event_frame

router = APIRouter()


def _ticket_from_auth_frame(body: Any) -> str:
    if not isinstance(body, dict) or set(body) != {"type", "payload"}:
        return ""
    if body.get("type") != "auth.ticket":
        return ""
    payload = body.get("payload")
    if not isinstance(payload, dict) or set(payload) != {"ticket"}:
        return ""
    ticket = payload.get("ticket")
    return ticket if isinstance(ticket, str) else ""


async def _send_error(
    websocket: WebSocket, message: str, request_id: str | None = None
) -> None:
    await websocket.send_json(
        event_frame("error", request_id=request_id, payload={"message": message})
    )


@router.websocket("/api/ws")
async def client_websocket(websocket: WebSocket) -> None:
    state = websocket.app.state.paimon
    if not origin_is_allowed(
        websocket.headers.get("origin"),
        websocket.headers.get("host", ""),
        state.settings.allowed_origins,
    ):
        await websocket.close(code=4403)
        return
    if websocket.query_params.get("ticket"):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    try:
        auth_body = await asyncio.wait_for(
            websocket.receive_json(),
            timeout=state.settings.ws_auth_timeout_seconds,
        )
    except (TimeoutError, ValueError, WebSocketDisconnect):
        await websocket.close(code=4401)
        return
    ticket = state.tickets.consume(_ticket_from_auth_frame(auth_body))
    if ticket is None:
        await websocket.close(code=4401)
        return

    send_lock = asyncio.Lock()
    independent_tasks: dict[asyncio.Task[None], tuple[str, str]] = {}

    async def sink(frame: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(frame)

    async def dispatch_and_send(frame: ClientFrame) -> None:
        try:
            dispatch = _dispatch_client_frame(
                state, frame, device_id=ticket.device_id, sink=sink
            )
            if frame.type in {
                "independent.prompt.submit",
                "independent.vision.submit",
                "independent.file.submit",
            }:
                result = await asyncio.wait_for(
                    dispatch,
                    timeout=state.settings.turn_timeout_seconds,
                )
            else:
                result = await dispatch
            if result is not None:
                await sink(result)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            payload = {"message": "私密会话请求超时，本回合已取消"}
            if state.independent is not None and frame.request_id:
                user_id = state.independent.get_request_user_message_id(
                    ticket.device_id, frame.request_id
                )
                if user_id:
                    payload["user_id"] = user_id
            await sink(
                event_frame(
                    "error",
                    request_id=frame.request_id,
                    payload=payload,
                )
            )
        except asyncio.QueueFull:
            payload = {"message": "Prompt queue is full"}
            if (
                state.independent is not None
                and frame.type.startswith("independent.")
                and frame.request_id
            ):
                user_id = state.independent.get_request_user_message_id(
                    ticket.device_id, frame.request_id
                )
                if user_id:
                    payload["user_id"] = user_id
            await sink(
                event_frame(
                    "error",
                    request_id=frame.request_id,
                    payload=payload,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            payload = {"message": str(exc)}
            if (
                state.independent is not None
                and frame.type.startswith("independent.")
                and frame.request_id
            ):
                user_id = state.independent.get_request_user_message_id(
                    ticket.device_id, frame.request_id
                )
                if user_id:
                    payload["user_id"] = user_id
            await sink(
                event_frame(
                    "error",
                    request_id=frame.request_id,
                    payload=payload,
                )
            )
        except Exception as exc:
            payload = {"message": f"Request failed: {type(exc).__name__}"}
            if (
                state.independent is not None
                and frame.type.startswith("independent.")
                and frame.request_id
            ):
                user_id = state.independent.get_request_user_message_id(
                    ticket.device_id, frame.request_id
                )
                if user_id:
                    payload["user_id"] = user_id
            await sink(
                event_frame(
                    "error",
                    request_id=frame.request_id,
                    payload=payload,
                )
            )

    def forget_independent_task(task: asyncio.Task[None]) -> None:
        independent_tasks.pop(task, None)

    state.hub.add_client(sink)
    await state.connections.register(
        ticket.device_id,
        websocket,
        lambda: state.hub.remove_client(sink),
    )
    if not state.storage.is_device_active(ticket.device_id):
        await state.connections.revoke(ticket.device_id)
        return
    try:
        await sink(await state.hub.open_session())
        while True:
            try:
                body = await websocket.receive_json()
                if not state.storage.is_device_active(ticket.device_id):
                    await websocket.close(code=4401)
                    return
                frame = ClientFrame.model_validate(body)
            except ValidationError:
                await sink(event_frame("error", payload={"message": "Invalid client frame"}))
                continue
            if frame.type not in CLIENT_METHODS:
                await sink(
                    event_frame(
                        "error",
                        request_id=frame.request_id,
                        payload={"message": "Method is not allowed"},
                    )
                )
                continue
            if frame.type in {
                "independent.prompt.submit",
                "independent.vision.submit",
                "independent.file.submit",
            }:
                conversation_id = str(frame.payload.get("conversation_id") or "")
                task = asyncio.create_task(
                    dispatch_and_send(frame),
                    name=f"independent-turn-{frame.request_id or 'missing'}",
                )
                independent_tasks[task] = (frame.request_id or "", conversation_id)
                task.add_done_callback(forget_independent_task)
                continue
            if frame.type == "independent.turn.interrupt":
                conversation_id = str(frame.payload.get("conversation_id") or "")
                if not conversation_id:
                    await sink(
                        event_frame(
                            "error",
                            request_id=frame.request_id,
                            payload={"message": "conversation_id is required"},
                        )
                    )
                    continue
                target_request_id = str(
                    frame.payload.get("target_request_id") or ""
                )
                matching = [
                    task
                    for task, (request_id, active_conversation_id) in independent_tasks.items()
                    if active_conversation_id == conversation_id
                    and (not target_request_id or request_id == target_request_id)
                ]
                target_ids = [independent_tasks[task][0] for task in matching]
                user_message_ids = {}
                if state.independent is not None:
                    user_message_ids = {
                        request_id: user_id
                        for request_id in target_ids
                        if request_id
                        and (user_id := state.independent.get_request_user_message_id(
                            ticket.device_id, request_id
                        ))
                    }
                for task in matching:
                    task.cancel()
                if matching:
                    await asyncio.gather(*matching, return_exceptions=True)
                await sink(
                    event_frame(
                        "independent.turn.aborted",
                        request_id=frame.request_id,
                        session_id=conversation_id,
                        payload={
                            "aborted": len(matching),
                            "target_request_ids": target_ids,
                            "user_message_ids": user_message_ids,
                        },
                    )
                )
                continue
            await dispatch_and_send(frame)
    except WebSocketDisconnect:
        pass
    finally:
        remaining = list(independent_tasks)
        for task in remaining:
            task.cancel()
        if remaining:
            await asyncio.gather(*remaining, return_exceptions=True)
        await state.connections.unregister(ticket.device_id, websocket)
        state.hub.remove_client(sink)


async def _dispatch_client_frame(
    state: Any, frame: ClientFrame, device_id: int, sink=None
):
    if frame.type == "session.open":
        return await state.hub.open_session()
    if frame.type == "session.history":
        session_id, history = await state.hub.history_snapshot()
        return event_frame(
            "session.history",
            request_id=frame.request_id,
            session_id=session_id,
            payload=history,
        )
    if frame.type == "session.private.open":
        fresh = frame.payload.get("fresh", True)
        if not isinstance(fresh, bool):
            raise ValueError("fresh must be a boolean")
        await state.hub.open_private_session(fresh=fresh, request_id=frame.request_id)
        return None
    if frame.type == "session.canonical.open":
        await state.hub.open_canonical_session(request_id=frame.request_id)
        return None
    if frame.type == "session.private.delete":
        await state.hub.delete_private_session(request_id=frame.request_id)
        return None
    if frame.type in {"prompt.submit", "vision.submit", "file.submit"}:
        text = str(frame.payload.get("text") or "").strip()
        if not text:
            raise ValueError("Text is required")
        if len(text) > state.settings.max_message_chars:
            raise ValueError("Message is too long")
        image_data_url = None
        image_filename = None
        file_data_url = None
        file_name = None
        if frame.type == "vision.submit":
            image_data_url = str(frame.payload.get("image_data_url") or "").strip()
            image_filename = str(frame.payload.get("filename") or "paimon-camera.jpg")
            if (
                not image_data_url.startswith("data:image/")
                or ";base64," not in image_data_url[:128]
            ):
                raise ValueError("A base64 image data URL is required")
            # Keep websocket frames well below Hermes' own 8 MiB cap.
            if len(image_data_url) > 5 * 1024 * 1024:
                raise ValueError("Image is too large")
        if frame.type == "file.submit":
            file_data_url = str(frame.payload.get("file_data_url") or "").strip()
            file_name = str(frame.payload.get("filename") or "attachment").strip()
            if not file_data_url.startswith("data:") or ";base64," not in file_data_url[:256]:
                raise ValueError("A base64 file data URL is required")
            if len(file_data_url) > 8 * 1024 * 1024:
                raise ValueError("File is too large")
            if not file_name or len(file_name) > 180 or any(char in file_name for char in "/\\\0"):
                raise ValueError("Invalid filename")
        await state.hub.submit_prompt(
            text=text,
            request_id=frame.request_id,
            device_id=device_id,
            image_data_url=image_data_url,
            image_filename=image_filename,
            file_data_url=file_data_url,
            file_name=file_name,
        )
        # prompt.accepted is broadcast by the hub so every connected device
        # observes the same queue/turn state. Do not echo it a second time here.
        return None
    if frame.type == "session.interrupt":
        return event_frame(
            "session.interrupted",
            request_id=frame.request_id,
            session_id=state.hub.active_session_id,
            payload=await state.hub.interrupt(),
        )
    if frame.type == "model.options":
        return event_frame(
            "model.options",
            request_id=frame.request_id,
            session_id=state.hub.active_session_id,
            payload=await state.hub.model_options(),
        )
    if frame.type == "model.set":
        return event_frame(
            "model.changed",
            request_id=frame.request_id,
            session_id=state.hub.active_session_id,
            payload=await state.hub.set_model(
                str(frame.payload.get("value") or ""),
                confirm_expensive=bool(frame.payload.get("confirm_expensive", False)),
            ),
        )
    if frame.type == "independent.session.open":
        if state.independent is None:
            raise ValueError("Independent chat is not configured")
        conversation_id = str(frame.payload.get("conversation_id") or "")
        conversation = state.independent.get_conversation(device_id, conversation_id)
        if conversation is None:
            raise ValueError("Private conversation does not exist")
        history = [
            {
                "id": message.id,
                "role": message.role,
                "text": message.text,
                "created_at": message.created_at,
            }
            for message in state.independent.list_messages(device_id, conversation_id)
        ]
        return event_frame(
            "independent.session.ready",
            request_id=frame.request_id,
            session_id=conversation_id,
            payload={
                "conversation_id": conversation_id,
                "title": conversation.title,
                "model": conversation.model,
                "history": {"count": len(history), "messages": history},
            },
        )
    if frame.type in {
        "independent.prompt.submit",
        "independent.vision.submit",
        "independent.file.submit",
    } and not str(frame.request_id or "").strip():
        raise ValueError(
            "A non-empty request_id is required for independent submissions"
        )
    if frame.type == "independent.prompt.submit":
        if state.independent is None or sink is None:
            raise ValueError("Independent chat is not configured")
        conversation_id = str(frame.payload.get("conversation_id") or "")
        text = str(frame.payload.get("text") or "").strip()
        if not text:
            raise ValueError("Text is required")
        if len(text) > state.settings.max_message_chars:
            raise ValueError("Message is too long")

        async def on_started(user_id: str) -> None:
            await sink(
                event_frame(
                    "independent.message.start",
                    request_id=frame.request_id,
                    session_id=conversation_id,
                    payload={"user_id": user_id},
                )
            )

        reply = await state.independent.submit_prompt(
            device_id=device_id,
            conversation_id=conversation_id,
            text=text,
            request_id=frame.request_id or "",
            on_started=on_started,
            persona_id=frame.payload.get("persona_id"),
        )
        await sink(
            event_frame(
                "independent.message.complete",
                request_id=frame.request_id,
                session_id=conversation_id,
                payload={
                    "id": reply.message_id,
                    "user_id": reply.user_message_id,
                    "text": reply.text,
                },
            )
        )
        return None
    if frame.type in {"independent.vision.submit", "independent.file.submit"}:
        if state.independent is None or sink is None:
            raise ValueError("Independent chat is not configured")
        conversation_id = str(frame.payload.get("conversation_id") or "")
        text = str(frame.payload.get("text") or "").strip()
        if not text:
            raise ValueError("Text is required")
        if len(text) > state.settings.max_message_chars:
            raise ValueError("Message is too long")
        image_data_url = None
        document_text = None
        attachment_name = None
        if frame.type == "independent.vision.submit":
            image_data_url = str(frame.payload.get("image_data_url") or "")
            if (
                not image_data_url.startswith("data:image/")
                or ";base64," not in image_data_url[:128]
                or len(image_data_url) > 5 * 1024 * 1024
            ):
                raise ValueError("A valid image data URL is required")
        else:
            attachment_name = str(frame.payload.get("filename") or "attachment")
            document_text = extract_document_text(
                str(frame.payload.get("file_data_url") or ""),
                attachment_name,
            )
        async def on_started(user_id: str) -> None:
            await sink(
                event_frame(
                    "independent.message.start",
                    request_id=frame.request_id,
                    session_id=conversation_id,
                    payload={"user_id": user_id},
                )
            )

        reply = await state.independent.submit_prompt(
            device_id=device_id,
            conversation_id=conversation_id,
            text=text,
            request_id=frame.request_id or "",
            image_data_url=image_data_url,
            document_text=document_text,
            attachment_name=attachment_name,
            on_started=on_started,
            persona_id=frame.payload.get("persona_id"),
        )
        await sink(
            event_frame(
                "independent.message.complete",
                request_id=frame.request_id,
                session_id=conversation_id,
                payload={
                    "id": reply.message_id,
                    "user_id": reply.user_message_id,
                    "text": reply.text,
                },
            )
        )
        return None
    if frame.type == "independent.model.options":
        if state.independent is None:
            raise ValueError("Independent chat is not configured")
        conversation_id = str(frame.payload.get("conversation_id") or "")
        return event_frame(
            "independent.model.options",
            request_id=frame.request_id,
            session_id=conversation_id,
            payload=await state.independent.model_options(device_id, conversation_id),
        )
    if frame.type == "independent.model.set":
        if state.independent is None:
            raise ValueError("Independent chat is not configured")
        conversation_id = str(frame.payload.get("conversation_id") or "")
        model = str(frame.payload.get("model") or "").strip()
        conversation = await state.independent.set_model(
            device_id, conversation_id, model
        )
        return event_frame(
            "independent.model.changed",
            request_id=frame.request_id,
            session_id=conversation_id,
            payload={"model": conversation.model},
        )
    if frame.type == "clarify.respond":
        return event_frame(
            "clarify.resolved",
            request_id=frame.request_id,
            session_id=state.hub.active_session_id,
            payload=await state.hub.respond_clarify(
                str(frame.payload["request_id"]),
                str(frame.payload.get("answer") or ""),
            ),
        )
    if frame.type == "approval.respond":
        return event_frame(
            "approval.resolved",
            request_id=frame.request_id,
            session_id=state.hub.active_session_id,
            payload=await state.hub.respond_approval(
                str(frame.payload["request_id"]),
                str(frame.payload.get("choice") or "deny"),
            ),
        )
    raise ValueError("Method is not allowed")
