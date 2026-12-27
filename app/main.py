import json
import logging
import os
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from . import auth, documents
from .config import Settings, load_settings
from .dify import Dify, DifyError

STATIC = Path(__file__).parent / "static"
ENTRA_AUTHORITY = "https://login.microsoftonline.com"
SECURITY_HEADERS = {
    # 回答の Markdown に外部の画像などが含まれても、読み込みに行かせない
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
log = logging.getLogger("dify_chat")


class AttachedFile(BaseModel):
    id: UUID
    type: Literal["image", "document", "audio", "video", "custom"]


class Question(BaseModel):
    query: str = Field(min_length=1, pattern=r"\S")
    conversation_id: UUID | None = None
    files: list[AttachedFile] = []


def create_app(settings: Settings, authority: str = ENTRA_AUTHORITY, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """authority と transport は、テストで偽の Entra ID と Dify につなぐための引数。"""
    dify = Dify(settings.dify_base_url, settings.dify_app_api_key, settings.dify_dataset_api_key, transport)
    branding = settings.branding

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await dify.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        # Cookie の SameSite はポートの違いを区別しないため、送信元の URL を確認する
        if request.method not in ("GET", "HEAD") and request.headers.get("origin") != settings.app_url:
            response = JSONResponse({"detail": "許可されていない送信元です"}, 403)
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        # 画面の部品は毎回更新の有無を確認させ、アプリの更新後に古いものが使われないようにする
        response.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/static/") else "no-store"
        return response

    # Cookie は同じホスト名の別ポート（Dify や他の業務の画面）と共有されるため、名前と署名の鍵を業務ごとに分ける
    app.add_middleware(
        SessionMiddleware,
        secret_key=f"{settings.session_secret}:{settings.app_id}",
        session_cookie=f"dify_chat_{settings.app_id}",
        max_age=auth.SESSION_SECONDS,
        same_site="lax",
        https_only=True,
    )
    app.include_router(auth.create_router(settings, authority, transport))
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    async def index(request: Request):
        if not auth.current_user(request):
            return RedirectResponse("/auth/login")
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("{{title}}", escape(branding.texts["title"])))

    @app.get("/theme.css")
    async def theme():
        return Response(branding.css, media_type="text/css")

    @app.get("/icon")
    async def icon():
        return FileResponse(branding.icon, media_type=branding.icon_type)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/api/config")
    async def config(user: dict = Depends(auth.require_user)):
        try:
            attachments = await dify.attachments()
        except DifyError:
            attachments = None  # 添付が使えなくても、画面は表示する
        return {**branding.texts, "user_name": user["name"], "attachments": attachments}

    @app.post("/api/files")
    async def upload(request: Request, user: dict = Depends(auth.require_user)):
        """本文にファイルの中身、X-File-Name に URL エンコードした名前を受け取る。"""
        name = unquote(request.headers.get("x-file-name", "")).replace("\\", "/").rsplit("/", 1)[-1]
        rule = ((await dify.attachments()) or {"extensions": {}})["extensions"].get(name.rsplit(".", 1)[-1].lower())
        if not rule or "." not in name:
            raise HTTPException(415, "この形式のファイルは添付できません")
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > rule["max_mb"] * 1024 * 1024:
                raise HTTPException(413, f"{rule['max_mb']}MBを超えるファイルは添付できません")
        if not data:
            raise HTTPException(400, "空のファイルは添付できません")
        file_id = await dify.upload(user["oid"], name, bytes(data))
        log.info("upload: oid=%s bytes=%s", user["oid"], len(data))
        return {"id": file_id, "type": rule["type"]}

    @app.post("/api/chat")
    async def chat(question: Question, user: dict = Depends(auth.require_user)):
        log.info("chat: oid=%s", user["oid"])

        files = [{"id": str(f.id), "type": f.type} for f in question.files]

        async def events():
            async for event in dify.chat(user["oid"], question.query, str(question.conversation_id or ""), files):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/api/chat/{task_id}/stop")
    async def stop(task_id: UUID, user: dict = Depends(auth.require_user)):
        log.info("stop: oid=%s", user["oid"])
        return Response(status_code=204 if await dify.stop(user["oid"], str(task_id)) else 502)

    @app.exception_handler(DifyError)
    async def dify_error(request: Request, error: DifyError):
        if error.status == 404:
            return JSONResponse({"detail": "見つかりません"}, 404)
        if error.status in (413, 415):
            return JSONResponse({"detail": "Dify がこのファイルを受け付けませんでした"}, error.status)
        return JSONResponse({"detail": "Dify から応答を得られません"}, 502)

    @app.get("/api/conversations")
    async def conversations(last_id: UUID | None = None, user: dict = Depends(auth.require_user)):
        return await dify.conversations(user["oid"], str(last_id or ""))

    @app.get("/api/conversations/{conversation_id}/messages")
    async def messages(conversation_id: UUID, first_id: UUID | None = None, user: dict = Depends(auth.require_user)):
        return await dify.messages(user["oid"], str(conversation_id), str(first_id or ""))

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    async def delete_conversation(conversation_id: UUID, user: dict = Depends(auth.require_user)):
        await dify.delete_conversation(user["oid"], str(conversation_id))
        log.info("delete: oid=%s conversation_id=%s", user["oid"], conversation_id)

    source_path = "/api/conversations/{conversation_id}/messages/{message_id}/sources/{segment_id}"

    @app.get(source_path)
    async def source(conversation_id: UUID, message_id: UUID, segment_id: UUID, user: dict = Depends(auth.require_user)):
        name, data, excerpt = await dify.source(user["oid"], str(conversation_id), str(message_id), str(segment_id))
        log.info("source: oid=%s message_id=%s", user["oid"], message_id)
        return await run_in_threadpool(documents.preview, name, data, excerpt)

    @app.get(source_path + "/file")
    async def source_file(
        conversation_id: UUID, message_id: UUID, segment_id: UUID, download: bool = False, user: dict = Depends(auth.require_user)
    ):
        name, data, _ = await dify.source(user["oid"], str(conversation_id), str(message_id), str(segment_id))
        # ブラウザで直接開くのは PDF だけにする。HTML などを開くと、この画面と同じ権限で動いてしまう
        inline = documents.is_pdf(data) and not download
        headers = {"Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name, safe='')}"}
        if inline:
            headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        return Response(data, media_type="application/pdf" if documents.is_pdf(data) else "application/octet-stream", headers=headers)

    return app


def app_from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return create_app(load_settings(dict(os.environ), Path(os.environ.get("CUSTOM_DIR", "/custom"))))
