from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from paimon_gateway.independent.storage import (
    MAX_PRIVATE_EXPORT_PACKAGE_CHARS,
    PrivateConversationExportError,
    PrivateConversationExportTooLargeError,
)
from paimon_gateway.routes.pairing import _require_allowed_origin, _require_device

router = APIRouter(prefix="/api/private-conversations")


class CreateConversationRequest(BaseModel):
    title: str = Field(default="新私密会话", max_length=120)


class RenameConversationRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120)


class ImportConversationRequest(BaseModel):
    version: int = Field(ge=1)
    package: str = Field(min_length=1, max_length=MAX_PRIVATE_EXPORT_PACKAGE_CHARS)


def _service(request: Request):
    service = request.app.state.paimon.independent
    if service is None:
        raise HTTPException(status_code=503, detail="Independent chat is not configured")
    return service


def _conversation_payload(conversation) -> dict[str, Any]:
    return {
        "id": conversation.id,
        "title": conversation.title,
        "model": conversation.model,
        "system_prompt": conversation.system_prompt,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
    }


@router.get("")
async def list_conversations(request: Request) -> list[dict[str, Any]]:
    _require_allowed_origin(request)
    device = _require_device(request)
    return [
        _conversation_payload(item)
        for item in _service(request).list_conversations(device.id)
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: CreateConversationRequest, request: Request
) -> dict[str, Any]:
    _require_allowed_origin(request)
    device = _require_device(request)
    return _conversation_payload(
        _service(request).create_conversation(device_id=device.id, title=body.title)
    )


@router.post("/import", status_code=status.HTTP_201_CREATED)
async def import_conversation(
    body: ImportConversationRequest, request: Request
) -> dict[str, Any]:
    _require_allowed_origin(request)
    device = _require_device(request)
    try:
        conversation = _service(request).import_conversation(
            device_id=device.id,
            version=body.version,
            export_package=body.package,
        )
    except PrivateConversationExportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _conversation_payload(conversation)


@router.patch("/{conversation_id}")
async def rename_conversation(
    conversation_id: str, body: RenameConversationRequest, request: Request
) -> dict[str, Any]:
    _require_allowed_origin(request)
    device = _require_device(request)
    try:
        conversation = _service(request).rename_conversation(
            device.id, conversation_id, body.title
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=404, detail="Private conversation does not exist"
        ) from exc
    return _conversation_payload(conversation)


@router.delete(
    "/{conversation_id}/messages/{message_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_message(
    conversation_id: str, message_id: str, request: Request
) -> Response:
    _require_allowed_origin(request)
    device = _require_device(request)
    if not _service(request).delete_message(device.id, conversation_id, message_id):
        raise HTTPException(status_code=404, detail="Private message does not exist")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{conversation_id}/export")
async def export_conversation(
    conversation_id: str, request: Request
) -> dict[str, object]:
    _require_allowed_origin(request)
    device = _require_device(request)
    try:
        return _service(request).export_conversation(device.id, conversation_id)
    except PrivateConversationExportTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=404, detail="Private conversation does not exist"
        ) from exc


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: str, request: Request
) -> Response:
    _require_allowed_origin(request)
    device = _require_device(request)
    if not _service(request).delete_conversation(device.id, conversation_id):
        raise HTTPException(status_code=404, detail="Private conversation does not exist")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
