"""偽の Entra ID と偽の Dify。テストと dev_server.py で使う。"""

import asyncio
import json
import time
from email import message_from_bytes
from email.policy import HTTP
from urllib.parse import parse_qs, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from joserfc import jwt
from joserfc.jwk import RSAKey

from .files import FILES

TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT_ID = "client-id"
API_KEY = "app-secret-key"
DATASET_API_KEY = "dataset-secret-key"
DATASET_ID = "55555555-5555-5555-5555-555555555555"
TASK_ID = "22222222-2222-2222-2222-222222222222"
KEY = RSAKey.generate_key(2048, {"kid": "k1"})
ANSWER = "**{q}** への回答です。\n\n1. 1つ目\n2. 2つ目\n\n| 項目 | 内容 |\n|---|---|\n| 回数 | {n}回目 |\n"

ARTIFACTS = """
```html
<!DOCTYPE html><html><head><style>h1 { color: #0b7a55 } td, th { border: 1px solid #999; padding: 4px 12px }</style></head>
<body><h1>貸出のお知らせ</h1><p>備品の貸出は<b>7日以内</b>です。</p><script>document.body.textContent = "動いてしまいました"</script></body></html>
```

```csv
品名,数量,備考
スクリーン,2,"幅が2m,重い"
マイク,4,=1+1
```
"""


def resources() -> list[dict]:
    items = [
        {
            "segment_id": f"66666666-6666-6666-6666-{i:012d}",
            "dataset_id": DATASET_ID,
            "document_id": f"77777777-7777-7777-7777-{i:012d}",
            "document_name": name,
            "content": excerpt,
        }
        for i, (name, (_, excerpt)) in enumerate(FILES.items())
    ]
    external = {"segment_id": None, "dataset_id": None, "document_id": None, "document_name": "外部の文書", "content": "外部の抜粋"}
    return [*items, items[0], external]  # 同じ箇所が重複して届くことがある


def create_fakes(base: str, delay: float = 0) -> FastAPI:
    app = FastAPI()
    key = KEY
    app.state.key = key
    app.state.claims = {"tid": TENANT, "oid": "user-a", "acct": 0, "name": "石川 太郎"}
    app.state.requests = []  # Dify が受け取った質問
    app.state.token_requests = []
    app.state.conversations = {}  # conversation_id -> {"user", "count", "name", "messages"}
    app.state.stopped = set()
    app.state.no_file = set()  # 元ファイルが無い文書の ID
    app.state.files_url = ""  # Dify の FILES_URL。空ならホスト名の無い URL を返す
    app.state.file_headers = []
    app.state.uploads = {}  # upload_file_id -> {"user", "name", "data", "mime"}
    app.state.parameters = {
        "file_upload": {
            "enabled": True,
            "allowed_file_types": ["document", "image"],
            "allowed_file_extensions": [],
            "allowed_file_upload_methods": ["local_file"],
            "number_limits": 3,
        },
        "system_parameters": {
            "file_size_limit": 1, "image_file_size_limit": 2, "audio_file_size_limit": 50,
            "video_file_size_limit": 100, "workflow_file_upload_limit": 10,
        },
    }
    pending = {}
    issuer = f"{base}/{TENANT}/v2.0"

    @app.get(f"/{TENANT}/v2.0/.well-known/openid-configuration")
    async def metadata():
        return {
            "issuer": issuer,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "jwks_uri": f"{base}/keys",
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    @app.get("/keys")
    async def keys():
        return {"keys": [{**key.as_dict(private=False), "use": "sig", "alg": "RS256"}]}

    @app.get("/authorize")
    async def authorize(request: Request):
        q = request.query_params
        assert q["code_challenge_method"] == "S256" and q["code_challenge"]
        pending["nonce"] = q["nonce"]
        return RedirectResponse(q["redirect_uri"] + "?" + urlencode({"code": "code", "state": q["state"]}))

    @app.post("/token")
    async def token(request: Request):
        app.state.token_requests.append(parse_qs((await request.body()).decode()))
        now = int(time.time())
        claims = {"iss": issuer, "aud": CLIENT_ID, "sub": "s", "iat": now, "exp": now + 600, "nonce": pending["nonce"], **app.state.claims}
        id_token = jwt.encode({"alg": "RS256", "kid": "k1"}, claims, app.state.key)
        return {"access_token": "at", "token_type": "Bearer", "expires_in": 600, "id_token": id_token}

    def authorized(request: Request) -> bool:
        return request.headers.get("authorization") == f"Bearer {API_KEY}"

    @app.post("/v1/chat-messages")
    async def chat(request: Request):
        body = await request.json()
        app.state.requests.append(body)
        if not authorized(request):
            return JSONResponse({"code": "unauthorized"}, 401)
        if "混雑" in body["query"]:
            return JSONResponse({"code": "invalid_param", "message": "Too many requests. Please try again later."}, 400)
        cid = body["conversation_id"]
        if cid and app.state.conversations.get(cid, {}).get("user") != body["user"]:
            return JSONResponse({"code": "not_found"}, 404)
        if not cid:
            cid = f"33333333-3333-3333-3333-{max((int(c[-12:]) for c in app.state.conversations), default=-1) + 1:012d}"
            app.state.conversations[cid] = {"user": body["user"], "count": 0, "name": body["query"], "messages": [], "updated_at": 0}
        conv = app.state.conversations[cid]
        conv["updated_at"] = time.time()
        conv["count"] += 1
        record = {
            "id": f"44444444-4444-4444-{int(cid[-4:]):04d}-{conv['count']:012d}",
            "query": body["query"],
            "answer": "",
            "status": "normal",
            "retriever_resources": [],
            "message_files": [
                {"filename": app.state.uploads[f["upload_file_id"]]["name"], "belongs_to": "user"} for f in body["files"]
            ],
            "created_at": 1700000000 + len(app.state.requests),
            "message_tokens": 0,
            "answer_tokens": 0,
            "provider_response_latency": 0,
        }
        conv["messages"].append(record)
        app.state.conversations[cid] = app.state.conversations.pop(cid)  # 最近使った順にするため末尾へ移す
        app.state.stopped.discard(TASK_ID)

        async def events():
            def sse(kind, **extra):
                return "data: " + json.dumps({"event": kind, "task_id": TASK_ID, "conversation_id": cid, "created_at": record["created_at"], **extra}) + "\n\n"

            yield "event: ping\n\n"
            yield sse("workflow_started", workflow_run_id="run", data={})
            if "切断" in body["query"]:
                yield sse("message", answer="途中まで")
                return
            if "失敗" in body["query"]:
                record.update(answer="途中まで", status="error")
                yield sse("message", answer="途中まで")
                yield sse("workflow_finished", data={"status": "failed", "error": "内部の詳しいエラー"})
                return
            text = ANSWER.format(q=body["query"], n=conv["count"])
            if "作って" in body["query"]:
                text += ARTIFACTS
            if "長い" in body["query"]:
                text += "長い回答の続き。" * 200
            if "置換" in body["query"]:
                yield sse("message_replace", answer="置き換えた回答")
                text = ""
            for i in range(0, len(text), 8):
                if TASK_ID in app.state.stopped:
                    yield sse("workflow_finished", data={"status": "stopped"})
                    return
                record["answer"] += text[i : i + 8]
                yield sse("message", answer=text[i : i + 8])
                await asyncio.sleep(delay)
            yield sse("workflow_finished", data={"status": "succeeded"})
            if "引用" in body["query"]:
                record["retriever_resources"] = resources()
            record.update(message_tokens=1234, answer_tokens=56, provider_response_latency=61.5)
            usage = {"prompt_tokens": 1234, "completion_tokens": 56, "total_tokens": 1290}
            yield sse("message_end", message_id=record["id"], metadata={"retriever_resources": record["retriever_resources"], "usage": usage})

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/v1/chat-messages/{task_id}/stop")
    async def stop(task_id: str, request: Request):
        app.state.stopped.add(task_id)
        app.state.requests.append(await request.json())
        return {"result": "success"}

    @app.get("/v1/parameters")
    async def parameters(request: Request):
        return app.state.parameters if authorized(request) else JSONResponse({"code": "unauthorized"}, 401)

    @app.post("/v1/files/upload")
    async def upload(request: Request):
        # ライブラリを増やさずに multipart を読む
        header = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
        parts = {p.get_param("name", header="content-disposition"): p for p in message_from_bytes(header + await request.body(), policy=HTTP).iter_parts()}
        name = parts["file"].get_filename()
        if "拒否" in name:
            return JSONResponse({"code": "unsupported_file_type"}, 415)
        file_id = f"88888888-8888-8888-8888-{len(app.state.uploads):012d}"
        app.state.uploads[file_id] = {
            "user": parts["user"].get_payload(decode=True).decode(),
            "name": name,
            "data": parts["file"].get_payload(decode=True),
            "mime": parts["file"].get_content_type(),
        }
        return JSONResponse({"id": file_id}, 201)

    def own(cid: str, user: str) -> dict | None:
        conv = app.state.conversations.get(cid)
        return conv if conv and conv["user"] == user else None

    @app.get("/v1/conversations")
    async def conversations(request: Request, user: str, last_id: str = "", limit: int = 20, sort_by: str = "-updated_at"):
        if not authorized(request):
            return JSONResponse({"code": "unauthorized"}, 401)
        ids = [cid for cid in app.state.conversations if own(cid, user)]
        ids = ids if sort_by == "updated_at" else ids[::-1]
        rest = ids[ids.index(last_id) + 1 :] if last_id else ids
        data = [{"id": cid, "name": app.state.conversations[cid]["name"], "updated_at": int(app.state.conversations[cid]["updated_at"])} for cid in rest[:limit]]
        return {"limit": limit, "has_more": len(rest) > limit, "data": data}

    @app.get("/v1/messages")
    async def messages(user: str, conversation_id: str, first_id: str = "", limit: int = 20):
        conv = own(conversation_id, user)
        if not conv:
            return JSONResponse({"code": "conversation_not_found"}, 404)
        records = conv["messages"]
        if first_id:
            records = records[: [m["id"] for m in records].index(first_id)]
        return {"limit": limit, "has_more": len(records) > limit, "data": records[-limit:]}

    @app.post("/v1/conversations/{cid}/name")
    async def rename(cid: str, request: Request):
        body = await request.json()
        if not own(cid, body["user"]):
            return JSONResponse({"code": "conversation_not_found"}, 404)
        app.state.conversations[cid]["name"] = body["name"]
        return {"id": cid, "name": body["name"]}

    @app.delete("/v1/conversations/{cid}")
    async def delete(cid: str, request: Request):
        if not own(cid, (await request.json())["user"]):
            return JSONResponse({"code": "conversation_not_found"}, 404)
        del app.state.conversations[cid]
        return Response(status_code=204)

    @app.get("/v1/datasets/{dataset_id}/documents/{document_id}/download")
    async def download(dataset_id: str, document_id: str, request: Request):
        if request.headers.get("authorization") != f"Bearer {DATASET_API_KEY}":
            return JSONResponse({"code": "unauthorized"}, 401)
        number = int(document_id[-4:])
        if dataset_id != DATASET_ID or document_id in app.state.no_file:
            return JSONResponse({"code": "not_found"}, 404)
        return {"url": f"{app.state.files_url}/files/{number}?sign=signature"}

    @app.get("/files/{number}")
    async def file(number: int, sign: str, request: Request):
        app.state.file_headers.append(dict(request.headers))
        return Response(list(FILES.values())[number][0]) if sign == "signature" else Response(status_code=403)

    return app
