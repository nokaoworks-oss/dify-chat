"""Dify の Service API（チャット系アプリ）の呼び出し。"""

import json
import logging
import mimetypes
import time
from collections.abc import AsyncIterator

import httpx

log = logging.getLogger("dify_chat")
FAILED = "回答を作成できませんでした。時間をおいて試してください。"
FAILED_WITH_FILES = "回答を作成できませんでした。添付ファイルを読み取れなかった可能性があります。ファイルを確認するか、添付を外して試してください。"
BUSY = "ただいま混み合っています。時間をおいて試してください。"
PAGE_SIZE = 50


# 添付の種類ごとの拡張子（Dify 1.20 の constants と同じ）。どの種類を受け付けるかと上限は、Dify の設定から取る
FILE_TYPES = {
    "image": ["jpg", "jpeg", "png", "webp", "gif", "svg"],
    "document": ["txt", "markdown", "md", "mdx", "pdf", "html", "htm", "xlsx", "xls", "docx", "csv", "vtt", "properties", "odt"],
    "audio": ["mp3", "m4a", "wav", "amr", "mpga"],
    "video": ["mp4", "mov", "mpeg", "webm"],
}
SIZE_LIMITS = {
    "image": "image_file_size_limit",
    "document": "file_size_limit",
    "audio": "audio_file_size_limit",
    "video": "video_file_size_limit",
}


class DifyError(Exception):
    def __init__(self, status: int | None = None):
        self.status = status  # Dify が返した状態コード。通信できなかった場合は None


class Dify:
    def __init__(self, base_url: str, api_key: str, dataset_api_key: str, transport: httpx.AsyncBaseTransport | None = None):
        self.client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(300, connect=10),
            transport=transport,
        )
        self.dataset_api_key = dataset_api_key
        # 元ファイルの URL は Dify の設定によって別のサーバーを指すため、API キーを付けない接続で取りに行く
        self.files = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), transport=transport)

    async def aclose(self) -> None:
        await self.client.aclose()
        await self.files.aclose()

    async def chat(self, user: str, query: str, conversation_id: str, files: list[dict]) -> AsyncIterator[dict]:
        """質問を送り、画面に必要なイベントだけを返す。

        start（task_id, conversation_id, asked_at）/ delta（text）/ replace（text）/ error（message）/
        end（message_id, citations, answered_at, question_tokens, answer_tokens）
        """
        payload = {
            "inputs": {},
            "query": query,
            "response_mode": "streaming",
            "conversation_id": conversation_id,
            "user": user,
            "files": [{"type": f["type"], "transfer_method": "local_file", "upload_file_id": f["id"]} for f in files],
        }
        started = False
        try:
            async with self.client.stream("POST", "/chat-messages", json=payload) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    log.error("chat: Dify API エラー status=%s code=%s", resp.status_code, _error_code(body))
                    if resp.status_code == 404 and conversation_id:
                        yield {"type": "error", "message": "この会話は見つかりません。新しい会話を始めてください。"}
                    elif resp.status_code == 429 or b"Too many requests" in body:
                        # Dify で設定した同時実行数の上限。1.20 は 429 ではなく 400 invalid_param で返す
                        yield {"type": "error", "message": BUSY}
                    else:
                        yield {"type": "error", "message": FAILED}
                    return
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:])
                    kind = event.get("event")
                    data = event.get("data") or {}
                    if not started and event.get("task_id") and event.get("conversation_id"):
                        started = True
                        yield {"type": "start", "task_id": event["task_id"], "conversation_id": event["conversation_id"], "asked_at": event.get("created_at") or int(time.time())}
                    if kind in ("message", "agent_message"):
                        yield {"type": "delta", "text": event.get("answer", "")}
                    elif kind == "message_replace":
                        yield {"type": "replace", "text": event.get("answer", "")}
                    elif kind == "message_end":
                        metadata = event.get("metadata") or {}
                        usage = metadata.get("usage") or {}
                        yield {
                            "type": "end",
                            "message_id": event.get("message_id"),
                            "citations": self._citations(metadata.get("retriever_resources")),
                            "answered_at": int(time.time()),
                            "question_tokens": usage.get("prompt_tokens") or 0,
                            "answer_tokens": usage.get("completion_tokens") or 0,
                        }
                        return
                    elif kind == "error" or (kind == "workflow_finished" and data.get("status") == "failed"):
                        # 失敗を出さないと、途中までの文が正しい回答に見える。詳しい内容は Dify のログで確認する
                        log.error(
                            "chat: フロー失敗 code=%s conversation_id=%s run_id=%s",
                            event.get("code"), event.get("conversation_id"), event.get("workflow_run_id"),
                        )
                        yield {"type": "error", "message": FAILED_WITH_FILES if files else FAILED}
                        return
                    elif kind == "workflow_finished" and data.get("status") == "stopped":
                        yield {"type": "end", "answered_at": int(time.time())}
                        return
                    elif kind == "workflow_paused":
                        log.error("chat: 途中で人の入力を待つフローには対応していません")
                        yield {"type": "error", "message": FAILED}
                        return
            log.error("chat: 回答の途中で Dify の応答が終わりました")
            yield {"type": "error", "message": "回答が途中で終わりました。もう一度試してください。"}
        except (httpx.HTTPError, ValueError) as e:
            log.error("chat: Dify との通信に失敗 %s", type(e).__name__)
            yield {"type": "error", "message": FAILED}

    async def stop(self, user: str, task_id: str) -> bool:
        try:
            resp = await self.client.post(f"/chat-messages/{task_id}/stop", json={"user": user})
        except httpx.HTTPError as e:
            log.error("stop: Dify との通信に失敗 %s", type(e).__name__)
            return False
        return resp.is_success

    async def conversations(self, user: str, last_id: str) -> dict:
        """会話の一覧（最近使った順）。続きは最後の会話の ID を last_id に渡して取る。"""
        page = await self._call("GET", "/conversations", params={"user": user, "last_id": last_id, "limit": PAGE_SIZE})
        return {
            "has_more": page["has_more"],
            "conversations": [{"id": c["id"], "name": c["name"]} for c in page["data"]],
        }

    async def messages(self, user: str, conversation_id: str, first_id: str) -> dict:
        """会話のやり取り（古い順）。それより前は先頭の質問の ID を first_id に渡して取る。"""
        params = {"user": user, "conversation_id": conversation_id, "first_id": first_id, "limit": PAGE_SIZE}
        page = await self._call("GET", "/messages", params=params)
        return {
            "has_more": page["has_more"],
            "messages": [
                {
                    "id": m["id"],
                    "query": m["query"],
                    "answer": m["answer"],
                    "failed": m["status"] == "error",
                    "citations": self._citations(m.get("retriever_resources")),
                    "files": [f["filename"] for f in m.get("message_files") or [] if f.get("belongs_to") == "user"],
                    "asked_at": m["created_at"],
                    "answered_at": int(m["created_at"] + (m.get("provider_response_latency") or 0)),
                    "question_tokens": m.get("message_tokens") or 0,
                    "answer_tokens": m.get("answer_tokens") or 0,
                }
                for m in sorted(page["data"], key=lambda m: m["created_at"])
            ],
        }

    async def rename_conversation(self, user: str, conversation_id: str, name: str) -> None:
        await self._call("POST", f"/conversations/{conversation_id}/name", json={"user": user, "name": name})

    async def delete_conversation(self, user: str, conversation_id: str) -> None:
        await self._call("DELETE", f"/conversations/{conversation_id}", json={"user": user})

    async def delete_expired(self, user: str, days: float) -> int:
        """最後に使ってから days 日を過ぎた本人の会話を、古いものから 1 ページ分まで消し、消した数を返す。"""
        page = await self._call("GET", "/conversations", params={"user": user, "sort_by": "updated_at", "limit": PAGE_SIZE})
        expired = [c["id"] for c in page["data"] if c["updated_at"] < time.time() - days * 24 * 60 * 60]
        for conversation_id in expired:
            await self.delete_conversation(user, conversation_id)
        return len(expired)

    async def attachments(self) -> dict | None:
        """添付の条件。extensions は 拡張子 -> {type, max_mb}。Dify で添付が無効なら None。"""
        params = await self._call("GET", "/parameters")
        config = params.get("file_upload") or {}
        if not config.get("enabled") or "local_file" not in config.get("allowed_file_upload_methods", []):
            return None
        limits = params["system_parameters"]
        allowed = config.get("allowed_file_types") or []
        extensions = {}
        for type_, names in FILE_TYPES.items():
            for name in names:
                if type_ in allowed:
                    extensions[name] = {"type": type_, "max_mb": limits[SIZE_LIMITS[type_]]}
        if "custom" in allowed:
            for name in config.get("allowed_file_extensions") or []:
                name = name.lower().lstrip(".")
                known = next((t for t, names in FILE_TYPES.items() if name in names), "document")
                extensions.setdefault(name, {"type": "custom", "max_mb": limits[SIZE_LIMITS[known]]})
        return {"extensions": extensions, "max_files": min(config["number_limits"], limits["workflow_file_upload_limit"])}

    async def upload(self, user: str, name: str, data: bytes) -> str:
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return (await self._call("POST", "/files/upload", data={"user": user}, files={"file": (name, data, mime)}))["id"]

    def _citations(self, resources: list | None) -> list[dict]:
        """画面に出す引用元。元ファイルを開くときは id だけを受け取り、文書はサーバー側で調べ直す。"""
        citations = {}
        for r in resources or []:
            key = r.get("segment_id") or f"{r.get('document_name')}:{r.get('content')}"
            citations.setdefault(key, {
                "id": r.get("segment_id"),
                "name": r.get("document_name") or "ナレッジ",
                "excerpt": r.get("content") or "",
                "openable": bool(self.dataset_api_key and r.get("segment_id") and r.get("dataset_id") and r.get("document_id")),
            })
        return list(citations.values())

    async def source(self, user: str, conversation_id: str, message_id: str, segment_id: str) -> tuple[str, bytes, str]:
        """引用元の（文書名, 元ファイル, 抜粋）。本人の会話の、その回答で引用された文書だけを返す。"""
        resource = await self._find_resource(user, conversation_id, message_id, segment_id)
        if not self.dataset_api_key or not resource or not resource.get("dataset_id") or not resource.get("document_id"):
            raise DifyError(404)
        path = f"/datasets/{resource['dataset_id']}/documents/{resource['document_id']}/download"
        link = await self._call("GET", path, headers={"Authorization": f"Bearer {self.dataset_api_key}"})
        url = self.client.base_url.join(link["url"])  # Dify の設定によって、ホスト名の無い URL が返る
        try:
            resp = await self.files.get(url)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            # 例外の文には署名付きの URL が入るため、ログに出さない
            log.error("source: 元ファイルを取得できません %s host=%s", type(e).__name__, url.host)
            raise DifyError() from e
        return resource.get("document_name") or "document", resp.content, resource.get("content") or ""

    async def _find_resource(self, user: str, conversation_id: str, message_id: str, segment_id: str) -> dict | None:
        first_id = ""
        while True:
            params = {"user": user, "conversation_id": conversation_id, "first_id": first_id, "limit": PAGE_SIZE}
            page = await self._call("GET", "/messages", params=params)
            for message in page["data"]:
                if message["id"] == message_id:
                    return next((r for r in message.get("retriever_resources") or [] if r.get("segment_id") == segment_id), None)
            if not page["has_more"] or not page["data"]:
                return None
            first_id = min(page["data"], key=lambda m: m["created_at"])["id"]

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            resp = await self.client.request(method, path, **kwargs)
            if resp.is_success:
                return resp.json() if resp.content else {}
        except (httpx.HTTPError, ValueError) as e:
            log.error("api: Dify との通信に失敗 %s", type(e).__name__)
            raise DifyError() from e
        log.error("api: Dify API エラー status=%s code=%s", resp.status_code, _error_code(resp.content))
        raise DifyError(resp.status_code)


def _error_code(body: bytes) -> str:
    try:
        return str(json.loads(body).get("code"))
    except (ValueError, AttributeError):
        return "不明"
