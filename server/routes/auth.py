"""Auth routes — the CAS login handshake.

``POST /api/v1/auth/cas/validate`` is the **only** auth-free route in the
app (it's the thing that establishes auth). The browser-facing Chainlit
client drives the CAS redirect, receives the service ticket, and hands it
here; the server validates it back-channel, resolves/creates the user, and
returns a short-lived session JWT that the client then carries as
``Authorization: Bearer`` on every subsequent request.

CAS validation + store access are synchronous, so the handler offloads them
to a worker thread (mirrors the ``asyncio.to_thread`` pattern in
``server/routes/student.py``).
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Request

from agentic_system import SystemConfig
from aied_db import Role
from server.system_store import system_store_for
from server.auth import (
    mint_session_jwt,
    resolve_or_create_user,
    validate_cas_ticket,
    validate_ms_code,
)
from server.schemas import CasValidateRequest, CasValidateResponse, MsValidateRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/cas/validate", response_model=CasValidateResponse)
async def validate_cas(body: CasValidateRequest, request: Request):
    cfg: SystemConfig = request.app.state.config
    store = system_store_for(request, Role.AUTH, actor_id="sso_auth",)

    def _do() -> str:
        identity = validate_cas_ticket(body.ticket, cfg)
        user = resolve_or_create_user(
            store,
            sso_subject=identity["netid"],
            email=identity["email"],
            name=identity["name"],
            admin_email=cfg.admin_email,
        )
        return mint_session_jwt(user, cfg)

    token = await asyncio.to_thread(_do)
    return CasValidateResponse(token=token, expires_in=cfg.session_jwt_ttl)


@router.post("/ms/validate", response_model=CasValidateResponse)
async def validate_ms(body: MsValidateRequest, request: Request):
    """Exchange a Microsoft OAuth2 auth code for a session JWT.

    The server does the back-channel token exchange with Microsoft so the
    client_secret never leaves the server. Resolution and minting follow
    the same path as CAS — the sso_subject is the Cal Poly netid extracted
    from the user's UPN, so CAS and MS users with the same netid are the
    same DB row.
    """
    cfg: SystemConfig = request.app.state.config
    store = system_store_for(request, Role.AUTH, actor_id="sso_auth")

    def _do() -> str:
        identity = validate_ms_code(body.code, cfg)
        user = resolve_or_create_user(
            store,
            sso_subject=identity["netid"],
            email=identity["email"],
            name=identity["name"],
            admin_email=cfg.admin_email,
        )
        return mint_session_jwt(user, cfg)

    token = await asyncio.to_thread(_do)
    return CasValidateResponse(token=token, expires_in=cfg.session_jwt_ttl)
