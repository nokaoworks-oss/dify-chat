import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from . import auth, documents, export
from .catalog import Catalog, Chat
from .config import Settings, load_settings
from .dify import DifyError

STATIC = Path(__file__).parent / "static"
ENTRA_AUTHORITY = "https://login.microsoftonline.com"
SECURITY_HEADERS = {
    # 回答の Markdown に外部の画像などが含まれても、読み込みに行かせない
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
log = logging.getLogger("dify_chat")

EXPORT_BYTES = 30 * 1024 * 1024  # Office 形式で保存するときに受け取る大きさの上限（画像を含む）


class AttachedFile(BaseModel):
    id: UUID
    type: Literal["image", "document", "audio", "video", "custom"]


class Question(BaseModel):
    query: str = Field(min_length=1, pattern=r"\S")
    conversation_id: UUID | None = None
    files: list[AttachedFile] = []


class ConversationName(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")


async def read_body(request: Request, max_bytes: int, message: str) -> bytes:
    """上限を超えた時点で読むのをやめる。引数で本文を受け取ると、ログインの確認より先に全体が読み込まれてしまう。"""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > max_bytes:
            raise HTTPException(413, message)
    return bytes(data)


def create_app(settings: Settings, catalog: Catalog, authority: str = ENTRA_AUTHORITY, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """authority と transport は、テストで偽の Entra ID と Dify につなぐための引数。"""
    catalog.all()  # 設定の誤りを、起動した時点でログに出す

    answering: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await catalog.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.catalog = catalog

    @app.middleware("http")
    async def protect(request: Request, call_next):
        # Cookie の SameSite はポートの違いを区別しないため、送信元の URL を確認する
        if request.method not in ("GET", "HEAD") and request.headers.get("origin") != settings.app_url:
            response = JSONResponse({"detail": "許可されていない送信元です"}, 403)
        else:
            response = await call_next(request)
        if response.status_code in (401, 403):
            log.warning("denied: status=%s method=%s path=%r client=%s", response.status_code, request.method, request.url.path, request.client and request.client.host)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        # 画面の部品は毎回更新の有無を確認させ、アプリの更新後に古いものが使われないようにする
        response.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/static/") else "no-store"
        return response

    # Cookie は同じホスト名の別ポート（Dify など）と共有されるため、名前をポートごとに分ける
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=f"dify_chat_{urlsplit(settings.app_url).port or 443}",
        max_age=auth.SESSION_SECONDS,
        same_site="lax",
        https_only=True,
    )
    app.include_router(auth.create_router(settings, authority, transport))
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    async def top():
        for app_id in catalog.all():
            return RedirectResponse(f"/{app_id}/")
        return auth.message_page("利用できる画面がありません", "管理者に連絡してください。", 404)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    router = APIRouter(prefix="/{app_id}")

    def find_chat(app_id: str) -> Chat:
        chat = catalog.all().get(app_id)
        if not chat:
            raise HTTPException(404, "見つかりません")
        return chat

    def use_chat(app_id: str, user: dict = Depends(auth.require_user)) -> Chat:
        return find_chat(app_id)

    @router.get("/")
    async def index(app_id: str, request: Request):
        if not auth.current_user(request):
            return RedirectResponse(f"/auth/login?next={quote(app_id)}")
        chat = catalog.all().get(app_id)
        if not chat:
            return auth.message_page("画面が見つかりません", "URL を確認してください。", 404)
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("{{title}}", escape(chat.branding.texts["title"])))

    @router.get("/theme.css")
    async def theme(chat: Chat = Depends(use_chat)):
        return Response(chat.branding.css, media_type="text/css")

    @router.get("/icon")
    async def icon(chat: Chat = Depends(use_chat)):
        return FileResponse(chat.branding.icon, media_type=chat.branding.icon_type)

    @router.get("/api/config")
    async def config(user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        try:
            attachments = await chat.dify.attachments()
        except DifyError:
            attachments = None  # 添付が使えなくても、画面は表示する
        apps = [{"id": id_, "title": other.branding.texts["title"]} for id_, other in catalog.all().items()]
        return {**chat.branding.texts, "user_name": user["name"], "attachments": attachments, "query_chars": chat.branding.limits["query_chars"], "apps": apps}

    @router.post("/api/files")
    async def upload(request: Request, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        """本文にファイルの中身、X-File-Name に URL エンコードした名前を受け取る。"""
        name = unquote(request.headers.get("x-file-name", "")).replace("\\", "/").rsplit("/", 1)[-1]
        rule = ((await chat.dify.attachments()) or {"extensions": {}})["extensions"].get(name.rsplit(".", 1)[-1].lower())
        if not rule or "." not in name:
            raise HTTPException(415, "この形式のファイルは添付できません")
        data = await read_body(request, rule["max_mb"] * 1024 * 1024, f"{rule['max_mb']}MBを超えるファイルは添付できません")
        if not data:
            raise HTTPException(400, "空のファイルは添付できません")
        file_id = await chat.dify.upload(user["oid"], name, data)
        log.info("upload: oid=%s bytes=%s", user["oid"], len(data))
        return {"id": file_id, "type": rule["type"]}

    @router.post("/api/chat")
    async def ask(request: Request, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        limits, oid = chat.branding.limits, user["oid"]
        too_long = f"質問は{limits['query_chars']}文字以内で入力してください"
        # JSON では 1 文字が最大 12 バイトになる。残りは会話と添付の ID の分
        body = await read_body(request, limits["query_chars"] * 12 + 10_000, too_long)
        try:
            question = Question.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "質問の形式が正しくありません")
        if len(question.query) > limits["query_chars"]:
            raise HTTPException(413, too_long)
        if chat.running[oid] >= limits["running_per_user"]:
            raise HTTPException(429, "前の質問の回答を作成しています。終わってから質問してください")
        chat.running[oid] += 1
        log.info("chat: oid=%s", oid)
        files = [{"id": str(f.id), "type": f.type} for f in question.files]
        queue: asyncio.Queue[dict | None] = asyncio.Queue()

        async def receive():
            # 画面を閉じても Dify は回答を作り続けるため、その間も実行中として数える
            try:
                async for event in chat.dify.chat(oid, question.query, str(question.conversation_id or ""), files):
                    queue.put_nowait(event)
            finally:
                chat.running[oid] -= 1
                queue.put_nowait(None)

        task = asyncio.create_task(receive())
        answering.add(task)
        task.add_done_callback(answering.discard)

        async def events():
            while event := await queue.get():
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @router.post("/api/chat/{task_id}/stop")
    async def stop(task_id: UUID, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        log.info("stop: oid=%s", user["oid"])
        return Response(status_code=204 if await chat.dify.stop(user["oid"], str(task_id)) else 502)

    @app.exception_handler(DifyError)
    async def dify_error(request: Request, error: DifyError):
        if error.status == 404:
            return JSONResponse({"detail": "見つかりません"}, 404)
        if error.status in (413, 415):
            return JSONResponse({"detail": "Dify がこのファイルを受け付けませんでした"}, error.status)
        return JSONResponse({"detail": "Dify から応答を得られません"}, 502)

    @router.get("/api/conversations")
    async def conversations(last_id: UUID | None = None, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        days = chat.branding.limits["history_days"]
        if days and not last_id:
            try:
                if count := await chat.dify.delete_expired(user["oid"], days):
                    log.info("expired: oid=%s count=%s", user["oid"], count)
            except DifyError:
                pass  # 消せなくても一覧は表示し、次に開いたときにまた試す
        return await chat.dify.conversations(user["oid"], str(last_id or ""))

    @router.get("/api/conversations/{conversation_id}/messages")
    async def messages(conversation_id: UUID, first_id: UUID | None = None, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        return await chat.dify.messages(user["oid"], str(conversation_id), str(first_id or ""))

    @router.put("/api/conversations/{conversation_id}/name", status_code=204)
    async def rename_conversation(conversation_id: UUID, body: ConversationName, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        await chat.dify.rename_conversation(user["oid"], str(conversation_id), body.name.strip())
        log.info("rename: oid=%s conversation_id=%s", user["oid"], conversation_id)

    @router.delete("/api/conversations/{conversation_id}", status_code=204)
    async def delete_conversation(conversation_id: UUID, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        await chat.dify.delete_conversation(user["oid"], str(conversation_id))
        log.info("delete: oid=%s conversation_id=%s", user["oid"], conversation_id)

    source_path = "/api/conversations/{conversation_id}/messages/{message_id}/sources/{segment_id}"

    @router.get(source_path)
    async def source(conversation_id: UUID, message_id: UUID, segment_id: UUID, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        name, data, excerpt = await chat.dify.source(user["oid"], str(conversation_id), str(message_id), str(segment_id))
        log.info("source: oid=%s message_id=%s", user["oid"], message_id)
        return await run_in_threadpool(documents.preview, name, data, excerpt, chat.branding.limits["preview_mb"])

    @router.get(source_path + "/find")
    async def find_in_source(
        conversation_id: UUID, message_id: UUID, segment_id: UUID, text: str = Query(max_length=200),
        user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat),
    ):
        """PDF の中を検索する。他の形式は、画面側だけで検索する。"""
        _, data, _ = await chat.dify.source(user["oid"], str(conversation_id), str(message_id), str(segment_id))
        return {"pages": await run_in_threadpool(documents.find_in_pdf, data, text) if documents.is_pdf(data) else []}

    @router.get(source_path + "/file")
    async def source_file(
        conversation_id: UUID, message_id: UUID, segment_id: UUID, download: bool = False,
        find: str = Query("", max_length=200), hit: int = Query(0, ge=0),
        user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat),
    ):
        name, data, excerpt = await chat.dify.source(user["oid"], str(conversation_id), str(message_id), str(segment_id))
        # ブラウザで直接開くのは PDF だけにする。HTML などを開くと、この画面と同じ権限で動いてしまう
        inline = documents.is_pdf(data) and not download
        headers = {"Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name, safe='')}"}
        if inline:
            headers["Content-Security-Policy"] = "frame-ancestors 'self'"
            data, _ = await run_in_threadpool(documents.mark_pdf, data, excerpt)
            if find:
                data = await run_in_threadpool(documents.mark_found, data, find, hit)
        return Response(data, media_type="application/pdf" if documents.is_pdf(data) else "application/octet-stream", headers=headers)

    @router.post("/api/export/{kind}")
    async def export_file(kind: Literal["pptx", "docx", "xlsx"], request: Request, user: dict = Depends(auth.require_user), chat: Chat = Depends(use_chat)):
        """開いている回答を Office のファイルにして返す。サーバーには残さない。"""
        body = await read_body(request, EXPORT_BYTES, "内容が大きすぎるため、保存できません")
        try:
            data = await run_in_threadpool(export.export, kind, body)
        except ValueError as e:
            log.warning("export: 変換できません kind=%s error=%s", kind, type(e).__name__)
            raise HTTPException(422, "この内容は変換できません")
        log.info("export: oid=%s kind=%s bytes=%s", user["oid"], kind, len(data))
        return Response(data, media_type="application/octet-stream")

    app.include_router(router)
    return app


def app_from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    env = dict(os.environ)
    return create_app(load_settings(env), Catalog(Path("/apps"), env))
