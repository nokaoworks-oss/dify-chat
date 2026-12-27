"""Entra ID でのログイン（OpenID Connect の認可コードフロー + PKCE）。"""

import logging
import re
import secrets
import time
from html import escape

import httpx
from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from joserfc.errors import JoseError

from .config import APP_ID, Settings

SESSION_SECONDS = 8 * 60 * 60
log = logging.getLogger("dify_chat")
_logged_out: dict[str, float] = {}  # ログアウトしたログインの ID -> 期限。控えておいた古い Cookie を使えなくする

PAGE = """<!doctype html><html lang="ja"><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="/static/style.css">
<body class="message-page"><main><h1>{title}</h1><p>{text}</p>{button}</main></body></html>"""


def message_page(title: str, text: str, status: int = 200, app_id: str | None = None) -> HTMLResponse:
    """app_id を渡すと、その業務の画面へ戻るログインボタンを付ける。"""
    button = "" if app_id is None else f'<a class="button" href="/auth/login?next={escape(app_id)}">ログイン</a>'
    return HTMLResponse(PAGE.format(title=title, text=text, button=button), status)


def valid_app_id(value: str) -> str:
    """ログイン後の移動先に使うため、業務名の形でなければ空にする。"""
    return value if re.fullmatch(APP_ID, value) else ""


def current_user(request: Request) -> dict | None:
    user = request.session.get("user")
    # Cookie の期限は応答のたびに延びるため、ログインからの経過時間は自分で確認する
    # sid が無いのは、アプリの更新前にログインした Cookie
    return user if user and user["exp"] > time.time() and user.get("sid", "") not in {"", *_logged_out} else None


def require_user(request: Request) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(401, "ログインしてください")
    return user


def rejection(claims: dict, tenant_id: str) -> str | None:
    """利用を認めない理由。認める場合は None。

    メールアドレスや UPN は変わりうるため判定に使わない。県職員かどうかは Entra ID のグループ割り当てで決める。
    """
    if claims.get("tid") != tenant_id:
        return "tenant"
    if str(claims.get("acct")) != "0":  # 0: メンバー、1: ゲスト。クレームが無い場合も拒否する
        return "guest_or_no_acct"
    if not claims.get("oid"):
        return "no_oid"
    return None


def create_router(settings: Settings, authority: str, transport: httpx.AsyncBaseTransport | None) -> APIRouter:
    router = APIRouter(prefix="/auth")
    oauth = OAuth()
    client_kwargs = {"scope": "openid profile", "code_challenge_method": "S256"}
    if transport:
        client_kwargs["transport"] = transport
    oauth.register(
        "entra",
        client_id=settings.entra_client_id,
        client_secret=settings.entra_client_secret,
        server_metadata_url=f"{authority}/{settings.entra_tenant_id}/v2.0/.well-known/openid-configuration",
        client_kwargs=client_kwargs,
    )

    @router.get("/login")
    async def login(request: Request, next: str = ""):
        request.session["next"] = valid_app_id(next)
        try:
            return await oauth.entra.authorize_redirect(request, f"{settings.app_url}/auth/callback")
        except httpx.HTTPError as e:
            log.error("login: Entra ID に接続できません: %s", type(e).__name__)
            return message_page("ログインできません", "Entra ID に接続できません。時間をおいて試してください。", 502, request.session["next"])

    @router.get("/callback")
    async def callback(request: Request):
        app_id = request.session.get("next", "")
        try:
            token = await oauth.entra.authorize_access_token(request)
            claims = token["userinfo"]  # 署名、発行元、宛先、期限、nonce は Authlib が検証済み
        except (OAuthError, JoseError, httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("login: 失敗 %s %s", type(e).__name__, getattr(e, "error", ""))
            request.session.clear()
            return message_page("ログインできません", "もう一度ログインしてください。", 400, app_id)
        request.session.clear()
        reason = rejection(claims, settings.entra_tenant_id)
        if reason:
            log.warning("login: 拒否 oid=%s 理由=%s", claims.get("oid"), reason)
            return message_page("利用できません", "このアカウントでは利用できません。", 403, app_id)
        request.session["user"] = {
            "sid": secrets.token_urlsafe(16),
            "oid": claims["oid"],
            "name": claims.get("name", ""),
            "exp": int(time.time()) + SESSION_SECONDS,
        }
        log.info("login: 成功 oid=%s", claims["oid"])
        return RedirectResponse(f"/{app_id}/" if app_id else "/", 303)

    @router.post("/logout", status_code=204)
    async def logout(request: Request):
        user = current_user(request)
        if user:
            for sid in [s for s, exp in _logged_out.items() if exp < time.time()]:
                del _logged_out[sid]
            _logged_out[user["sid"]] = user["exp"]
        request.session.clear()

    @router.get("/logged-out")
    async def logged_out(next: str = ""):
        return message_page("ログアウトしました", "もう一度使うときはログインしてください。", app_id=valid_app_id(next))

    return router
