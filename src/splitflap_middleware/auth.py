from __future__ import annotations

import hmac
from fastapi import Depends, HTTPException, Request, status

from splitflap_middleware.config import Settings

HA_INGRESS_IP = "172.30.32.2"


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        return None
    scheme, _, token = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _verify_firebase_jwt(token: str) -> bool:
    try:
        import firebase_admin
        from firebase_admin import auth as firebase_auth
    except ImportError:
        return False

    try:
        if not firebase_admin._apps:  # pragma: no cover - requires live GCP/Firebase init
            firebase_admin.initialize_app()
        firebase_auth.verify_id_token(token)
        return True
    except Exception:
        return False


def _is_trusted_ha_ingress(request: Request, settings: Settings) -> bool:
    if settings.deploy_mode != "local" or not settings.trust_ha_ingress:
        return False
    if request.client is None or request.client.host != HA_INGRESS_IP:
        return False
    return bool(request.headers.get("X-Ingress-Path", "").strip())


async def verify_api_auth(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> None:
    """Enforce optional Bearer auth in local mode and token/Firebase JWT in cloud mode."""
    token = _extract_bearer_token(request)

    if settings.deploy_mode == "local":
        if not settings.api_token:
            return
        if _is_trusted_ha_ingress(request, settings):
            return
        if token and hmac.compare_digest(token, settings.api_token):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if settings.api_token and token and hmac.compare_digest(token, settings.api_token):
        return
    if token and _verify_firebase_jwt(token):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def verify_tick_auth(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> None:
    """Protect /internal/tick using CLOUD_TICK_SECRET (X-Tick-Secret or Bearer)."""
    provided = request.headers.get("X-Tick-Secret", "").strip() or (
        _extract_bearer_token(request) or ""
    )

    if settings.cloud_tick_secret:
        if provided and hmac.compare_digest(provided, settings.cloud_tick_secret):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tick secret",
        )

    if settings.deploy_mode == "cloud":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="CLOUD_TICK_SECRET must be configured in cloud mode",
        )

    if settings.api_token:
        if provided and hmac.compare_digest(provided, settings.api_token):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tick token",
        )
