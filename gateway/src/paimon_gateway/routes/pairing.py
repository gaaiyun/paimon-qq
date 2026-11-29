from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from paimon_gateway.auth.device_sessions import (
    client_ip_from_request,
    origin_is_allowed,
)

router = APIRouter(prefix="/api")


class PairRequest(BaseModel):
    code: str = Field(min_length=1, max_length=256)
    device_name: str = Field(default="未命名设备", max_length=80)


def _require_allowed_origin(request: Request) -> None:
    settings = request.app.state.paimon.settings
    if not origin_is_allowed(
        request.headers.get("origin"),
        request.headers.get("host", ""),
        settings.allowed_origins,
    ):
        raise HTTPException(status_code=403, detail="Origin is not allowed")


def _require_device(request: Request):
    state = request.app.state.paimon
    raw_token = request.cookies.get(state.settings.device_cookie_name, "")
    device = state.storage.authenticate_device(raw_token)
    if device is None:
        raise HTTPException(status_code=401, detail="Device is not paired")
    return device


def _cookie_same_site(request: Request) -> str:
    origin = request.headers.get("origin", "").rstrip("/")
    if not origin:
        return "strict"
    try:
        return (
            "strict"
            if urlparse(origin).netloc.lower() == request.headers.get("host", "").lower()
            else "none"
        )
    except ValueError:
        return "strict"


@router.post("/pair")
async def pair_device(body: PairRequest, request: Request, response: Response) -> Any:
    _require_allowed_origin(request)
    state = request.app.state.paimon
    peer_host = request.client.host if request.client is not None else "unknown"
    client_ip = client_ip_from_request(
        peer_host,
        request.headers.get("forwarded", ""),
        request.headers.get("x-forwarded-for", ""),
        state.settings.trusted_proxies,
    )
    retry_after = state.pairing_limiter.retry_after(client_ip)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Pairing attempts are temporarily blocked",
            headers={"Retry-After": str(retry_after)},
        )
    if not state.storage.pairing_code_matches(body.code):
        state.pairing_limiter.record_failure(client_ip)
        raise HTTPException(status_code=401, detail="Pairing code is invalid")
    state.pairing_limiter.reset(client_ip)
    device, raw_token = state.storage.create_device(body.device_name)
    response.set_cookie(
        state.settings.device_cookie_name,
        raw_token,
        httponly=True,
        secure=state.settings.secure_cookies,
        samesite=_cookie_same_site(request),
        max_age=30 * 24 * 60 * 60,
        path="/",
    )
    return {"paired": True, "device_id": device.id, "device_name": device.name}


@router.post("/pairing-code/rotate")
async def rotate_pairing_code(request: Request) -> JSONResponse:
    _require_allowed_origin(request)
    state = request.app.state.paimon
    _require_device(request)
    pairing_code = state.storage.rotate_pairing_code()
    return JSONResponse(
        {"pairing_code": pairing_code},
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.post("/ws-ticket")
async def mint_ws_ticket(request: Request) -> Any:
    _require_allowed_origin(request)
    state = request.app.state.paimon
    device = _require_device(request)
    ticket, expires_at = state.tickets.mint(device.id)
    return {"ticket": ticket, "expires_at": expires_at}


@router.get("/devices")
async def list_devices(request: Request) -> Any:
    _require_allowed_origin(request)
    state = request.app.state.paimon
    current = _require_device(request)
    return [
        {
            "id": device.id,
            "name": device.name,
            "created_at": device.created_at,
            "last_seen_at": device.last_seen_at,
            "is_current": device.id == current.id,
        }
        for device in state.storage.list_devices()
    ]


@router.delete("/devices/{device_id}", status_code=204)
async def revoke_device(
    device_id: int,
    request: Request,
    response: Response,
    delete_private_data: bool = False,
) -> None:
    _require_allowed_origin(request)
    state = request.app.state.paimon
    current = _require_device(request)
    if not state.storage.revoke_device(
        device_id, delete_private_data=delete_private_data
    ):
        raise HTTPException(status_code=404, detail="Paired device does not exist")
    state.tickets.revoke_device(device_id)
    await state.connections.revoke(device_id)
    if current.id == device_id:
        response.delete_cookie(
            state.settings.device_cookie_name,
            path="/",
            secure=state.settings.secure_cookies,
            httponly=True,
            samesite=_cookie_same_site(request),
        )


@router.get("/session")
async def get_session(request: Request) -> Any:
    _require_allowed_origin(request)
    _require_device(request)
    return await request.app.state.paimon.hub.open_session()
