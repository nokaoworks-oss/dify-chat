import asyncio
import io
import json
import logging
import shutil
import time
import zipfile
from base64 import b64encode
from datetime import datetime
from pathlib import Path

from urllib.parse import quote

import httpx
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest
from docx import Document
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from joserfc.jwk import RSAKey
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Border, Font, PatternFill, Side
from pptx import Presentation

from app import auth, documents, sheets
from app.catalog import Catalog
from app.config import ConfigError, load_app, load_settings
from app.dify import DifyError
from app.main import create_app

from .fakes import API_KEY, CLIENT_ID, DATASET_API_KEY, TASK_ID, TENANT, create_fakes
from .files import FILES, SAMPLES

URL = "https://chat.test:8443"
FAKE = "https://fake.test"
SAMPLE = Path(__file__).parent.parent / "apps" / "sample"
ENV = {
    "APP_URL": URL,
    "SESSION_SECRET": "s" * 32,
    "ENTRA_TENANT_ID": TENANT,
    "ENTRA_CLIENT_ID": CLIENT_ID,
    "ENTRA_CLIENT_SECRET": "client-secret",
    "DIFY_BASE_URL": f"{FAKE}/v1",
    "DIFY_APP_API_KEY": API_KEY,
    "DIFY_DATASET_API_KEY": DATASET_API_KEY,
}


@pytest.fixture
def fakes():
    return create_fakes(FAKE)


def add_app(apps, name="sample"):
    """ひな形から業務を作る。手元の .env には実物のキーが入りうるため、写さない。"""
    return Path(shutil.copytree(SAMPLE, apps / name, ignore=shutil.ignore_patterns(".env")))


@pytest.fixture(autouse=True)
def apps(tmp_path, monkeypatch):
    folder = tmp_path / "apps"
    add_app(folder)
    monkeypatch.setitem(globals(), "APPS", folder)
    return folder


def make_client(fakes, env=ENV):
    transport = httpx.ASGITransport(app=fakes)
    app = create_app(load_settings(env), Catalog(APPS, env, transport), authority=FAKE, transport=transport)
    return TestClient(app, base_url=env["APP_URL"], headers={"Origin": env["APP_URL"]}, follow_redirects=False)


@pytest.fixture
def client(fakes):
    return make_client(fakes)


def login(client, fakes, **claims):
    fakes.state.claims.update(claims)
    to_entra = client.get("/auth/login?next=sample")
    assert to_entra.status_code == 302
    with TestClient(fakes, base_url=FAKE, follow_redirects=False) as entra:
        back = entra.get(to_entra.headers["location"])
    return client.get(back.headers["location"])


def ask(client, query, conversation_id=None, files=()):
    r = client.post("/sample/api/chat", json={"query": query, "conversation_id": conversation_id, "files": list(files)})
    assert r.status_code == 200
    return [json.loads(p[6:]) for p in r.text.split("\n\n") if p]


# ---------- ログイン ----------

def test_login_required(client):
    assert client.get("/sample/").headers["location"] == "/auth/login?next=sample"
    assert client.get("/sample/api/config").status_code == 401
    assert client.post("/sample/api/chat", json={"query": "x"}).status_code == 401
    assert client.post(f"/sample/api/chat/{TASK_ID}/stop").status_code == 401
    assert client.post("/sample/api/files", content=b"x").status_code == 401
    assert client.get("/sample/api/conversations").status_code == 401
    assert client.get(f"/sample/api/conversations/{TASK_ID}/messages").status_code == 401
    assert client.delete(f"/sample/api/conversations/{TASK_ID}").status_code == 401


def test_login_and_logout(client, fakes):
    r = login(client, fakes)
    assert (r.status_code, r.headers["location"]) == (303, "/sample/")
    assert fakes.state.token_requests[0]["code_verifier"]
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert client.get("/sample/").status_code == 200
    assert client.get("/sample/api/config").json()["user_name"] == "石川 太郎"
    assert client.post("/auth/logout").status_code == 204
    assert client.get("/sample/api/config").status_code == 401


@pytest.mark.parametrize("claims", [
    {"tid": "99999999-9999-9999-9999-999999999999"},
    {"acct": 1},
    {"acct": None},
    {"oid": None},
])
def test_rejects_other_accounts(client, fakes, claims):
    assert login(client, fakes, **claims).status_code == 403
    assert client.get("/sample/api/config").status_code == 401


@pytest.mark.parametrize("claims", [
    {"aud": "other-app"},
    {"iss": "https://evil.test"},
    {"exp": int(time.time()) - 3600},
    {"nonce": "other"},
])
def test_rejects_invalid_token(client, fakes, claims):
    assert login(client, fakes, **claims).status_code == 400
    assert client.get("/sample/api/config").status_code == 401


def test_rejects_wrong_signature(client, fakes):
    fakes.state.key = RSAKey.generate_key(2048, {"kid": "k1"})
    assert login(client, fakes).status_code == 400


def test_session_ends_after_8_hours_even_if_used(client, fakes, monkeypatch):
    login(client, fakes)
    now = time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + 7 * 3600)
    assert client.get("/sample/api/config").status_code == 200
    monkeypatch.setattr(auth.time, "time", lambda: now + 8 * 3600 + 5)
    assert client.get("/sample/api/config").status_code == 401


def test_other_origin_is_rejected(client, fakes):
    login(client, fakes)
    for origin in ("https://chat.test", "https://chat.test:9443", "null"):
        assert client.post("/sample/api/chat", json={"query": "x"}, headers={"Origin": origin}).status_code == 403
    assert fakes.state.requests == []


def test_cache(client, fakes):
    login(client, fakes)
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert client.get("/sample/api/conversations").headers["cache-control"] == "no-store"


def test_old_cookie_is_useless_after_logout(client, fakes):
    login(client, fakes)
    (cookie,) = client.cookies.jar
    client.post("/auth/logout")
    thief = make_client(fakes)
    thief.cookies.set(cookie.name, cookie.value)
    assert thief.get("/sample/api/config").status_code == 401
    assert login(client, fakes).status_code == 303
    assert client.get("/sample/api/config").status_code == 200


@pytest.mark.parametrize("extra,status", [({}, 307), ({"sid": "x"}, 200)])
def test_cookie_from_before_update_requires_login(client, extra, status):
    session = {"user": {"oid": "user-a", "name": "", "exp": time.time() + 60, **extra}}
    value = TimestampSigner(ENV["SESSION_SECRET"]).sign(b64encode(json.dumps(session).encode())).decode()
    assert client.get("/sample/", headers={"Cookie": f"dify_chat_8443={value}"}).status_code == status


def test_nothing_about_apps_is_shown_before_login(client):
    assert client.get("/sample/icon").status_code == 401
    assert client.get("/sample/theme.css").status_code == 401
    assert client.get("/none/").headers["location"] == "/auth/login?next=none"


def test_denied_requests_are_logged(client, caplog):
    client.get("/sample/api/config")
    client.post("/sample/api/chat%0Afake", headers={"Origin": "https://evil.test"})
    lines = [r.getMessage() for r in caplog.records if "denied" in r.getMessage()]
    assert "status=401" in lines[0] and "client=testclient" in lines[0]
    assert "status=403" in lines[1] and not any("\n" in line for line in lines)


# ---------- 制限 ----------

def test_body_is_not_read_before_login_nor_beyond_limit(client, fakes):
    """クライアントが送り続けても、必要な分しか読まない。"""
    def read_until_answer(cookie=""):
        sent = answer = 0

        async def receive():
            nonlocal sent
            if answer:
                return {"type": "http.disconnect"}
            sent += 100_000
            assert sent < 50_000_000
            return {"type": "http.request", "body": b"a" * 100_000, "more_body": True}

        async def send(message):
            nonlocal answer
            answer = answer or message["status"]

        headers = [(b"origin", URL.encode()), (b"content-type", b"application/json"), (b"cookie", cookie.encode())]
        asyncio.run(client.app({
            "type": "http", "method": "POST", "path": "/sample/api/chat", "raw_path": b"/sample/api/chat", "root_path": "",
            "scheme": "https", "query_string": b"", "headers": headers, "client": ("192.0.2.1", 1), "server": ("chat.test", 8443),
        }, receive, send))
        return answer, sent

    assert read_until_answer() == (401, 0)
    login(client, fakes)
    (cookie,) = client.cookies.jar
    assert read_until_answer(f"{cookie.name}={cookie.value}") == (413, 200_000)


def test_query_length(client, fakes, apps):
    edit(apps / "sample" / "branding.toml", "query_chars = 10000", "query_chars = 5")
    login(client, fakes)
    assert client.get("/sample/api/config").json()["query_chars"] == 5
    assert ask(client, "😀" * 5)[-1]["type"] == "end"
    r = client.post("/sample/api/chat", json={"query": "あ" * 6})
    assert r.status_code == 413 and "5文字" in r.json()["detail"]


def test_running_per_user(client, fakes):
    """画面を閉じても、Dify が回答を終えるまでは実行中として数える。"""
    login(client, fakes)
    (cookie,) = client.cookies.jar
    release = None

    async def slow(user, *_):
        await release.wait()
        yield {"type": "end"}

    async def run():
        nonlocal release
        release = asyncio.Event()
        chat = client.app.state.catalog.all()["sample"]
        chat.dify.chat = slow

        async def post(http):
            return await http.post("/sample/api/chat", json={"query": "x"})

        def user():
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=client.app), base_url=URL,
                headers={"Origin": URL, "Cookie": f"{cookie.name}={cookie.value}"},
            )

        async with user() as http:
            tasks = [asyncio.create_task(post(http)) for _ in range(2)]
            await asyncio.sleep(0.2)
            assert (await post(http)).status_code == 429
            tasks[0].cancel()  # 画面を閉じた
            await asyncio.sleep(0.1)
            assert (await post(http)).status_code == 429
            release.set()
            assert (await tasks[1]).status_code == 200
            assert (await post(http)).status_code == 200
            assert chat.running["user-a"] == 0

    asyncio.run(run())


def test_huge_office_file_is_not_converted():
    def docx(size):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/media/a.png", b"\0" * size)
        return buffer.getvalue()

    assert documents._expansion(docx(2 * 1024 * 1024)) > 1024 * 1024
    started = time.time()
    assert documents.preview("a.docx", docx(200 * 1024 * 1024), "", 100) == {"kind": "none"}
    assert time.time() - started < 5


# ---------- 質問と回答 ----------

def test_chat_continues_conversation(client, fakes):
    login(client, fakes)
    first = ask(client, "質問")
    assert first[0]["type"] == "start" and first[0]["task_id"] == TASK_ID
    assert first[-1]["type"] == "end" and first[-1]["citations"] == []
    assert "**質問** への回答です。" in "".join(e.get("text", "") for e in first)
    second = ask(client, "続き", first[0]["conversation_id"])
    assert "2回目" in "".join(e.get("text", "") for e in second)


def test_user_comes_from_login(client, fakes):
    login(client, fakes)
    client.post("/sample/api/chat", json={"query": "x", "user": "user-b"})
    assert fakes.state.requests[0]["user"] == "user-a"


def test_cannot_use_other_users_conversation(client, fakes):
    login(client, fakes)
    cid = ask(client, "秘密")[0]["conversation_id"]
    other = make_client(fakes)
    login(other, fakes, oid="user-b")
    events = ask(other, "続き", cid)
    assert [e["type"] for e in events] == ["error"]


@pytest.mark.parametrize("query,message", [("失敗", "作成できませんでした"), ("切断", "途中で終わりました"), ("混雑", "混み合っています")])
def test_failure_is_shown_without_detail(client, fakes, query, message):
    login(client, fakes)
    events = ask(client, query)
    assert events[-1]["type"] == "error" and message in events[-1]["message"]
    assert "内部の詳しいエラー" not in json.dumps(events, ensure_ascii=False)


def test_replace(client, fakes):
    login(client, fakes)
    assert {"type": "replace", "text": "置き換えた回答"} in ask(client, "置換")


def test_stop(client, fakes):
    login(client, fakes)
    assert client.post(f"/sample/api/chat/{TASK_ID}/stop").status_code == 204
    assert fakes.state.requests == [{"user": "user-a"}]


@pytest.mark.parametrize("body", [{"query": " \n"}, {"query": ""}, {"query": "x", "conversation_id": "../x"}])
def test_invalid_question(client, fakes, body):
    login(client, fakes)
    assert client.post("/sample/api/chat", json=body).status_code == 422


def test_secrets_and_content_do_not_leak(client, fakes, caplog):
    caplog.set_level(logging.INFO, logger="dify_chat")
    login(client, fakes)
    ask(client, "人に見せない質問")
    ask(client, "失敗する人に見せない質問")
    assert "oid=user-a" in caplog.text
    pages = "".join(client.get(p).text for p in ("/sample/", "/sample/theme.css", "/sample/api/config", "/static/app.js"))
    for secret in (API_KEY, DATASET_API_KEY, "client-secret", "s" * 32):
        assert secret not in caplog.text and secret not in pages
    assert "人に見せない" not in caplog.text


# ---------- 会話一覧 ----------

def names(client, query=""):
    return [c["name"] for c in client.get(f"/sample/api/conversations{query}").json()["conversations"]]


def test_history(client, fakes):
    login(client, fakes)
    first = ask(client, "会話A")[0]["conversation_id"]
    ask(client, "会話B")
    assert names(client) == ["会話B", "会話A"]
    ask(client, "失敗", first)
    assert names(client) == ["会話A", "会話B"]
    # アプリを作り直しても（再起動しても）読める
    again = make_client(fakes)
    login(again, fakes)
    page = again.get(f"/sample/api/conversations/{first}/messages").json()
    assert [(m["query"], m["failed"]) for m in page["messages"]] == [("会話A", False), ("失敗", True)]
    assert "1回目" in page["messages"][0]["answer"] and not page["has_more"]


def test_time_and_tokens_are_shown_for_new_and_past_answers(client, fakes):
    login(client, fakes)
    start, *_, end = ask(client, "数えて")
    asked_at = fakes.state.conversations[start["conversation_id"]]["messages"][0]["created_at"]
    assert start["asked_at"] == asked_at and abs(end["answered_at"] - time.time()) < 60
    assert (end["question_tokens"], end["answer_tokens"]) == (1234, 56)
    ask(client, "失敗", start["conversation_id"])
    past, failed = client.get(f"/sample/api/conversations/{start['conversation_id']}/messages").json()["messages"]
    assert (past["asked_at"], past["answered_at"]) == (asked_at, asked_at + 61)
    assert (past["question_tokens"], past["answer_tokens"]) == (1234, 56)
    assert (failed["question_tokens"], failed["answer_tokens"]) == (0, 0)


def test_messages_are_oldest_first_even_if_dify_returns_reverse(client, fakes):
    login(client, fakes)
    cid = ask(client, "1")[0]["conversation_id"]
    ask(client, "2", cid)
    fakes.state.conversations[cid]["messages"].reverse()
    page = client.get(f"/sample/api/conversations/{cid}/messages").json()
    assert [m["query"] for m in page["messages"]] == ["1", "2"]


def test_history_pages(client, fakes, monkeypatch):
    monkeypatch.setattr("app.dify.PAGE_SIZE", 2)
    login(client, fakes)
    ids = [ask(client, f"会話{i}")[0]["conversation_id"] for i in range(3)]
    assert client.get("/sample/api/conversations").json()["has_more"] is True
    assert names(client) == ["会話2", "会話1"]
    assert names(client, f"?last_id={ids[1]}") == ["会話0"]
    for i in range(2):
        ask(client, f"続き{i}", ids[0])
    url = f"/sample/api/conversations/{ids[0]}/messages"
    page = client.get(url).json()
    assert page["has_more"] and [m["query"] for m in page["messages"]] == ["続き0", "続き1"]
    page = client.get(f"{url}?first_id={page['messages'][0]['id']}").json()
    assert not page["has_more"] and [m["query"] for m in page["messages"]] == ["会話0"]


@pytest.mark.parametrize("days,left", [(0, ["新しい", "境目", "古い"]), (10, ["新しい", "境目"])])
def test_history_days(client, fakes, apps, days, left):
    edit(apps / "sample" / "branding.toml", "history_days = 0", f"history_days = {days}")
    login(client, fakes)
    ids = {name: ask(client, name)[0]["conversation_id"] for name in ("古い", "境目", "新しい")}
    other = make_client(fakes)
    login(other, fakes, oid="user-b")
    others = ask(other, "他人の古い会話")[0]["conversation_id"]
    login(client, fakes, oid="user-a")
    day = 24 * 60 * 60
    for cid, age in ((ids["古い"], 10 * day + 60), (others, 99 * day), (ids["境目"], 10 * day - 60)):
        fakes.state.conversations[cid]["updated_at"] -= age
    assert names(client) == left
    assert others in fakes.state.conversations


def test_history_is_shown_even_if_expired_ones_cannot_be_deleted(client, fakes, apps, monkeypatch):
    edit(apps / "sample" / "branding.toml", "history_days = 0", "history_days = 10")
    login(client, fakes)
    ask(client, "質問")

    async def fail(*_):
        raise DifyError()

    monkeypatch.setattr("app.dify.Dify.delete_expired", fail)
    assert names(client) == ["質問"]


def test_rename(client, fakes):
    login(client, fakes)
    cid = ask(client, "元の名前")[0]["conversation_id"]
    url = f"/sample/api/conversations/{cid}/name"
    assert client.put(url, json={"name": " 新しい名前 "}).status_code == 204
    assert names(client) == ["新しい名前"]
    for wrong in ("", "  ", "あ" * 101):
        assert client.put(url, json={"name": wrong}).status_code == 422
    assert client.put(url, json={"name": "x"}, headers={"Origin": "https://chat.test"}).status_code == 403
    other = make_client(fakes)
    login(other, fakes, oid="user-b")
    assert other.put(url, json={"name": "他人が変更"}).status_code == 404
    assert names(client) == ["新しい名前"]


def test_delete(client, fakes):
    login(client, fakes)
    cid = ask(client, "消す会話")[0]["conversation_id"]
    assert client.delete(f"/sample/api/conversations/{cid}", headers={"Origin": "https://chat.test"}).status_code == 403
    assert names(client) == ["消す会話"]
    assert client.delete(f"/sample/api/conversations/{cid}").status_code == 204
    assert names(client) == []
    assert client.get(f"/sample/api/conversations/{cid}/messages").status_code == 404
    assert client.delete(f"/sample/api/conversations/{cid}").status_code == 404


def test_history_is_separate_for_each_user(client, fakes):
    login(client, fakes)
    cid = ask(client, "秘密")[0]["conversation_id"]
    other = make_client(fakes)
    login(other, fakes, oid="user-b")
    assert names(other) == [] and names(other, "?user=user-a") == []
    assert other.get(f"/sample/api/conversations/{cid}/messages").status_code == 404
    assert other.get(f"/sample/api/conversations/{cid}/messages?user=user-a").status_code == 404
    assert other.request("DELETE", f"/sample/api/conversations/{cid}", json={"user": "user-a"}).status_code == 404
    assert names(client) == ["秘密"]


def test_dify_error_in_history(fakes):
    client = make_client(fakes, {**ENV, "DIFY_APP_API_KEY": "wrong"})
    login(client, fakes)
    assert client.get("/sample/api/conversations").status_code == 502


# ---------- 引用元 ----------

def ask_with_sources(client, query="引用して"):
    """回答の引用元を、文書名 -> (引用元, 取得用の URL) で返す。"""
    events = ask(client, query)
    base = f"/sample/api/conversations/{events[0]['conversation_id']}/messages/{events[-1]['message_id']}/sources"
    return {c["name"]: (c, f"{base}/{c['id']}") for c in events[-1]["citations"]}


def test_citations(client, fakes):
    login(client, fakes)
    sources = ask_with_sources(client)
    assert list(sources) == [*FILES, "外部の文書"]  # 重複は 1 つにまとめる
    assert sources["規程.pdf"][0]["excerpt"] == FILES["規程.pdf"][1] and sources["規程.pdf"][0]["openable"]
    assert not sources["外部の文書"][0]["openable"]
    cid = client.get("/sample/api/conversations").json()["conversations"][0]["id"]
    history = client.get(f"/sample/api/conversations/{cid}/messages").json()["messages"][0]["citations"]
    assert history == [c for c, _ in sources.values()]


@pytest.mark.parametrize("files_url", ["", FAKE])
def test_source_preview(client, fakes, files_url):
    fakes.state.files_url = files_url
    login(client, fakes)
    sources = ask_with_sources(client)
    result = {name: client.get(url).json() for name, (c, url) in sources.items() if c["openable"]}
    assert result["規程.pdf"] == {"kind": "pdf", "page": 2}
    assert result["手引.docx"] == {"kind": "docx"}
    assert [(s["name"], texts(s), marked(s)) for s in result["旅費.xlsx"]["sheets"]] == [
        ("旅費", [["区分", "上限"], ["宿泊", "9800"]], [2]),
        ("空欄あり", [["", "値"]], []),
    ]
    (sheet,) = result["一覧.csv"]["sheets"]
    assert texts(sheet) == [["品名", "数量"], ["鉛筆", "10"]] and marked(sheet) == [2]
    assert result["メモ.txt"] == {"kind": "text", "text": "申請は<b>5日前</b>まで"}
    assert result["案内.md"]["kind"] == "markdown"
    assert result["古い.doc"] == result["壊れた.docx"] == {"kind": "none"}
    assert all("authorization" not in h for h in fakes.state.file_headers)


def test_sample_previews(client, fakes):
    """tests/samples のダミーを、すべての形式で表示できる。"""
    login(client, fakes)
    sources = ask_with_sources(client)
    result = {name.rsplit(".", 1)[1]: client.get(sources[name][1]).json() for name in SAMPLES}
    assert {ext: r["kind"] for ext, r in result.items()} == {
        "csv": "table", "html": "html", "xlsx": "table", "pdf": "pdf", "pptx": "slides", "docx": "docx",
    }
    assert result["pdf"]["page"] == 2 and marked(result["csv"]["sheets"][0]) == [3] and marked(result["xlsx"]["sheets"][0]) == [4]
    deck = result["pptx"]
    assert (deck["width"], deck["height"], len(deck["slides"]), deck["truncated"]) == (1280, 720, 4, False)
    body = deck["slides"][1]["shapes"][1]["text"]["paragraphs"]
    assert ["".join(run["t"] for run in p["runs"]) for p in body][1] == "延長は1回だけできます"
    assert body[0]["bullet"] and body[2]["left"] > body[0]["left"] and body[3]["runs"][0]["color"] == "#c0392b"
    flow = deck["slides"][2]["shapes"]
    assert {"roundRect", "rightArrow", "ellipse", "diamond", "line"} <= {s.get("shape") for s in flow}
    (picture,) = [s for s in flow if "image" in s]
    assert deck["images"][picture["image"]].startswith("data:image/png;base64,")
    (table,) = [s["table"] for s in deck["slides"][3]["shapes"] if "table" in s]
    assert len(table["cols"]) == 3 and table["rows"][1]["cells"][0]["text"]["paragraphs"][0]["runs"][0]["t"] == "ノートパソコン"


def test_find_in_pdf(client, fakes):
    login(client, fakes)
    sources = ask_with_sources(client)
    _, url = sources["ダミー_貸出要領.pdf"]
    find = lambda text: client.get(url + "/find", params={"text": text}).json()["pages"]
    assert find("３日 前") == [2] and find("第3条") == [2]  # 全角と半角、空白の違いは無視する
    assert find("ありません") == find(" ") == find("") == []
    pages = find("備品")
    assert pages == sorted(pages) and set(pages) == {1, 3}
    r = client.get(url + "/file", params={"find": "備品", "hit": 1})
    assert r.headers["content-type"] == "application/pdf" and set(highlights(r.content)) == {1, 2, 3}  # 2 ページ目は引用箇所
    assert client.get(url + "/file?find=備品&download=true").content == FILES["ダミー_貸出要領.pdf"][0]  # 元ファイルには印を付けない
    assert client.get(sources["メモ.txt"][1] + "/find?text=申請").json() == {"pages": []}  # 他の形式は画面側で探す
    assert client.get(url + "/find", params={"text": "あ" * 201}).status_code == 422
    client.cookies.clear()
    assert client.get(url + "/find?text=備品").status_code == 401


def test_find_ignores_split_letters():
    assert documents._search_key("ﾌﾟﾛｼﾞｪｸﾀｰ") == documents._search_key("プロジェクター")


def texts(sheet):
    rows = [{c["c"]: c.get("v", "") for c in row["cells"]} for row in sheet["rows"]]
    return [[row.get(i, "") for i in range(len(sheet["cols"]))] for row in rows]


def marked(sheet):
    return [row["n"] for row in sheet["rows"] if row["marked"]]


def highlights(data):
    """マーカーの付いたページと、その範囲の文字。"""
    found = {}
    with pdfium.PdfDocument(data) as pdf:
        for number in range(len(pdf)):
            page = pdf[number]
            for i in range(pdfium_c.FPDFPage_GetAnnotCount(page)):
                note = pdfium_c.FPDFPage_GetAnnot(page, i)
                box = pdfium_c.FS_RECTF()
                pdfium_c.FPDFAnnot_GetRect(note, box)
                pdfium_c.FPDFPage_CloseAnnot(note)
                found[number + 1] = page.get_textpage().get_text_bounded(box.left, box.bottom, box.right, box.top).strip()
    return found


def test_source_file(client, fakes):
    login(client, fakes)
    sources = ask_with_sources(client)
    r = client.get(sources["規程.pdf"][1] + "/file")
    assert highlights(r.content) == {2: "Chapter 2 Travel expenses"} and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["content-security-policy"] == "frame-ancestors 'self'"
    r = client.get(sources["規程.pdf"][1] + "/file?download=true")
    assert r.content == FILES["規程.pdf"][0]
    assert r.headers["content-disposition"] == "attachment; filename*=UTF-8''%E8%A6%8F%E7%A8%8B.pdf"
    r = client.get(sources["案内.md"][1] + "/file")
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["content-type"] == "application/octet-stream"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_source_is_limited_to_own_citations(client, fakes):
    login(client, fakes)
    _, url = ask_with_sources(client)["規程.pdf"]
    events = ask(client, "根拠なし")
    message = f"/sample/api/conversations/{events[0]['conversation_id']}/messages/{events[-1]['message_id']}"
    segment = url.rsplit("/", 1)[1]
    other = make_client(fakes)
    assert other.get(url).status_code == other.get(url + "/file").status_code == 401
    login(other, fakes, oid="user-b")
    # 他人の会話、その回答で引用されていない箇所、文書 ID の直接指定では開けない
    for c, u in [(other, url), (client, f"{message}/sources/{segment}"), (client, url.replace("66666666-6666", "77777777-7777"))]:
        assert c.get(u).status_code == c.get(u + "/file").status_code == 404
    assert fakes.state.file_headers == []


def test_source_in_older_message(client, fakes, monkeypatch):
    monkeypatch.setattr("app.dify.PAGE_SIZE", 2)
    login(client, fakes)
    _, url = ask_with_sources(client)["規程.pdf"]
    for i in range(4):
        ask(client, f"続き{i}", url.split("/")[4])
    assert client.get(url).json()["kind"] == "pdf"


def test_source_without_file(client, fakes, caplog):
    login(client, fakes)
    _, url = ask_with_sources(client)["規程.pdf"]
    fakes.state.no_file.add(f"77777777-7777-7777-7777-{url[-12:]}")
    assert client.get(url).status_code == 404
    fakes.state.no_file.clear()
    fakes.state.files_url = f"{FAKE}/missing"
    assert client.get(url).status_code == 502
    assert "signature" not in caplog.text


def test_without_dataset_key_only_excerpt(fakes):
    client = make_client(fakes, {**ENV, "DIFY_DATASET_API_KEY": ""})
    login(client, fakes)
    citation, url = ask_with_sources(client)["規程.pdf"]
    assert citation["excerpt"] and not citation["openable"]
    assert client.get(url).status_code == 404


def test_long_table_and_unknown_page():
    rows = "\n".join(str(i) for i in range(sheets.MAX_ROWS + 1)).encode()
    (sheet,) = documents.preview("a.csv", rows, "", 1)["sheets"]
    assert len(sheet["rows"]) == sheets.MAX_ROWS and sheet["truncated"]
    data = FILES["規程.pdf"][0]
    assert documents.preview("a.pdf", data, "どこにも無い文章", 1) == {"kind": "pdf", "page": None}
    marked, page = documents.mark_pdf(data, "XXXXXX Travel expenses YYYYYY")  # 一部だけ一致
    assert page == 2 and highlights(marked) == {2: "Travel expenses"}
    marked, page = documents.mark_pdf(data, "Travel expenses\nChapter 3")  # ページをまたぐ
    assert page == 2 and highlights(marked) == {2: "Travel expenses", 3: "Chapter 3"}
    marked, page = documents.mark_pdf(data, "Chapter")  # 同じ文が複数ある
    assert page == 1 and highlights(marked) == {1: "Chapter", 2: "Chapter", 3: "Chapter"}
    assert documents.mark_pdf(data, "・、\n") == (data, None)
    assert documents.preview("a.pdf", b"%PDF-broken", "x", 1) == {"kind": "pdf", "page": None}


def workbook(fill):
    book = Workbook()
    fill(book.active)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_sheet_looks_like_excel():
    def fill(s):
        s.append(["様式", None, None])
        s.append(["希望会場", None, "金沢"])
        s.append(["希望会場\n（第2希望）", None, "小松"])
        s.append([datetime(2026, 6, 3), None, 1500])
        s.append(["希望会場", None, "小松"])  # 3 行目とよく似た、隠した行
        s.merge_cells("A1:B1")
        s["A1"].font = Font(bold=True, color="FF0000")
        s["A1"].fill = PatternFill("solid", fgColor="FFFF00")
        s["B1"].border = Border(right=Side(style="medium"))
        s["A4"].number_format = '[$-411]ggge"年"m"月"d"日"'
        s["C4"].number_format = "#,##0"
        s.column_dimensions["A"].width = 2
        s["A900"].font = Font(bold=True)  # 書式だけの空の行は出さない
        s.column_dimensions["B"].hidden = True
        s.column_dimensions["C"].width = 20
        s.row_dimensions[5].hidden = True

    (sheet,) = sheets.read_xlsx(workbook(fill), '"希望会場":"希望会場\n（第2希望）";"金沢":"小松"')
    assert marked(sheet) == [3]  # よく似た行ではなく、一致する行だけ
    assert [c["n"] for c in sheet["cols"]] == ["A", "C"] and sheet["cols"][1]["w"] == 145
    assert [row["n"] for row in sheet["rows"]] == [1, 2, 3, 4]
    assert sheet["cols"][0]["w"] >= 80  # 狭い列でも、日付が切れない
    title = sheet["rows"][0]["cells"][0]
    assert (title["rs"], title["cs"]) == (1, 1)
    assert title["s"].items() >= {"fontWeight": "bold", "color": "#ff0000", "backgroundColor": "#ffff00", "borderRight": "2px solid #000000"}.items()
    assert texts(sheet)[3] == ["令和8年6月3日", "1,500"] and sheet["rows"][3]["cells"][1]["s"]["textAlign"] == "right"


@pytest.mark.parametrize("value,pattern,shown", [
    (datetime(2026, 6, 3, 14, 5), "mm-dd-yy", "2026/6/3"),
    (datetime(2026, 6, 3, 14, 5), "m/d(aaa) h:mm", "6/3(水) 14:05"),
    (-1500, '"¥"#,##0;"▲"#,##0', "▲1,500"),
    (0.256, "0.0%", "25.6%"),
    (7, "000", "007"),
    (0, '#,##0;-#,##0;"-"', "-"),
    (5, '"第"0"回"', "第5回"),
    (1.5, "?/?", "1.5"),
])
def test_number_formats(value, pattern, shown):
    assert sheets.display(value, pattern) == shown


# ---------- 添付 ----------

def upload(client, name, data=b"data"):
    return client.post("/sample/api/files", content=data, headers={"X-File-Name": quote(name)})


def test_attachment_rules_come_from_dify(client, fakes):
    login(client, fakes)
    rules = client.get("/sample/api/config").json()["attachments"]
    assert rules["max_files"] == 3
    assert rules["extensions"]["pdf"] == {"type": "document", "max_mb": 1}
    assert rules["extensions"]["png"] == {"type": "image", "max_mb": 2}
    assert "mp3" not in rules["extensions"]
    config = fakes.state.parameters["file_upload"]
    config.update(allowed_file_types=["custom"], allowed_file_extensions=[".PPTX", "jpg"], number_limits=20)
    assert client.get("/sample/api/config").json()["attachments"] == {
        "extensions": {"pptx": {"type": "custom", "max_mb": 1}, "jpg": {"type": "custom", "max_mb": 2}},
        "max_files": 10,
    }


@pytest.mark.parametrize("change", [{"enabled": False}, {"allowed_file_upload_methods": ["remote_url"]}])
def test_attachments_disabled_in_dify(client, fakes, change):
    fakes.state.parameters["file_upload"].update(change)
    login(client, fakes)
    assert client.get("/sample/api/config").json()["attachments"] is None
    assert upload(client, "a.pdf").status_code == 415
    assert ask(client, "質問")[-1]["type"] == "end"


def test_attach_and_ask(client, fakes):
    login(client, fakes)
    first = upload(client, "資料 (1).PDF", b"%PDF-1").json()
    second = upload(client, "写真.png", b"png").json()
    saved = fakes.state.uploads[first["id"]]
    assert saved == {"user": "user-a", "name": "資料 (1).PDF", "data": b"%PDF-1", "mime": "application/pdf"}
    events = ask(client, "添付について", files=[first, second])
    assert fakes.state.requests[-1]["files"] == [
        {"type": "document", "transfer_method": "local_file", "upload_file_id": first["id"]},
        {"type": "image", "transfer_method": "local_file", "upload_file_id": second["id"]},
    ]
    page = client.get(f"/sample/api/conversations/{events[0]['conversation_id']}/messages").json()
    assert page["messages"][0]["files"] == ["資料 (1).PDF", "写真.png"]


def test_failure_with_files_mentions_them(client, fakes):
    login(client, fakes)
    file = upload(client, "a.pdf").json()
    assert "添付ファイル" in ask(client, "失敗", files=[file])[-1]["message"]
    assert "添付ファイル" not in ask(client, "失敗")[-1]["message"]


def test_rejects_files(client, fakes):
    login(client, fakes)
    mb = 1024 * 1024
    assert upload(client, "a.pdf", b"x" * mb).status_code == 200
    large = upload(client, "a.pdf", b"x" * (mb + 1))
    assert large.status_code == 413 and "1MB" in large.json()["detail"]
    for name in ("a.exe", "pdf", "", "拒否.pdf"):
        assert upload(client, name).status_code == 415
    assert upload(client, "a.pdf", b"").status_code == 400
    assert upload(client, "../dir\\\\a.pdf").status_code == 200
    assert list(fakes.state.uploads.values())[-1]["name"] == "a.pdf"
    assert client.post("/sample/api/chat", json={"query": "x", "files": [{"id": "../x", "type": "image"}]}).status_code == 422


# ---------- 業務ごとのカスタム ----------

def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_branding_is_applied(fakes, apps):
    path = apps / "sample" / "branding.toml"
    edit(path, 'title = "AIチャット"', 'title = "契約 <相談>"')
    edit(path, "#2458e6", "#aa3300")
    edit(path, "icon.svg", "logo.png")
    (apps / "sample" / "logo.png").write_bytes(b"png-data")
    client = make_client(fakes)
    login(client, fakes)
    assert "<title>契約 &lt;相談&gt;</title>" in client.get("/sample/").text
    assert "--primary: #aa3300;" in client.get("/sample/theme.css").text
    icon = client.get("/sample/icon")
    assert (icon.content, icon.headers["content-type"]) == (b"png-data", "image/png")


@pytest.mark.parametrize("old,new", [
    ('primary = "#2458e6"', 'primary = "red; } body { display: none"'),
    ('title = "AIチャット"', ""),
    ('icon = "icon.svg"', 'icon = "none.png"'),
    ('icon = "icon.svg"', 'icon = ".env"'),
    ("[colors]", "colors = 1\n[other]"),
    ("reference_pattern = ''", "reference_pattern = '第(条'"),
    ("running_per_user = 2", "running_per_user = 0"),
    ("history_days = 0", "history_days = -1"),
    ("query_chars = 10000", 'query_chars = "10000"'),
])
def test_wrong_branding_is_rejected(apps, old, new):
    edit(apps / "sample" / "branding.toml", old, new)
    with pytest.raises(ConfigError):
        load_app(apps / "sample", ENV)


@pytest.mark.parametrize("change", [{"ENTRA_CLIENT_ID": ""}, {"SESSION_SECRET": "short"}, {"APP_URL": URL + "/"}])
def test_wrong_env_stops_startup(change):
    with pytest.raises(ConfigError):
        load_settings({**ENV, **change})


# ---------- 業務の追加と切り替え ----------

def titles(client):
    return [(a["id"], a["title"]) for a in client.get("/sample/api/config").json()["apps"]]


def test_app_is_added_without_restart(client, fakes, apps):
    login(client, fakes)
    assert titles(client) == [("sample", "AIチャット")]
    assert client.get("/keiyaku/").status_code == 404
    edit(add_app(apps, "keiyaku") / "branding.toml", "AIチャット", "契約相談")
    assert titles(client) == [("keiyaku", "契約相談"), ("sample", "AIチャット")]
    # ログインは全業務で共通
    assert "<title>契約相談</title>" in client.get("/keiyaku/").text
    assert client.get("/").headers["location"] == "/keiyaku/"
    shutil.rmtree(apps / "keiyaku")
    assert client.get("/keiyaku/api/config").status_code == 404


def test_each_app_uses_its_own_key(fakes, apps):
    (add_app(apps, "other") / ".env").write_text('# メモ\nDIFY_APP_API_KEY="wrong"\nDIFY_BASE_URL=\n', encoding="utf-8-sig")
    client = make_client(fakes)
    login(client, fakes)
    assert client.get("/sample/api/conversations").status_code == 200
    assert client.get("/other/api/conversations").status_code == 502


def test_wrong_app_does_not_stop_others(fakes, apps, caplog):
    edit(add_app(apps, "broken") / "branding.toml", "#2458e6", "red")
    for name in ("Bad_ID", "auth"):
        add_app(apps, name)
    client = make_client(fakes)
    login(client, fakes)
    assert titles(client) == [("sample", "AIチャット")]
    assert "broken" in caplog.text and "colors.primary" in caplog.text
    # 使用中の業務の設定を誤っても、直すまで前の設定で動く
    path = apps / "sample" / "branding.toml"
    edit(path, "#2458e6", "red")
    assert "#2458e6" in client.get("/sample/theme.css").text
    edit(path, '"red"', '"#00aa00"')
    assert "#00aa00" in client.get("/sample/theme.css").text


def test_unreadable_app_does_not_stop_others(fakes, apps, caplog, monkeypatch):
    (add_app(apps, "file") / ".env").mkdir()  # ファイルとして読めない .env
    closed = add_app(apps, "closed")
    iterdir = Path.iterdir

    def deny(path):
        if path == closed:
            raise PermissionError("権限がありません")
        return iterdir(path)

    monkeypatch.setattr(Path, "iterdir", deny)
    client = make_client(fakes)
    login(client, fakes)
    assert ("sample", "AIチャット") in titles(client)
    assert client.get("/file/").status_code == 404
    assert "file を読み込めません" in caplog.text


def test_app_key_is_required(fakes):
    client = make_client(fakes, {**ENV, "DIFY_APP_API_KEY": ""})
    assert client.get("/").status_code == 404
    assert client.get("/healthz").status_code == 200


@pytest.mark.parametrize("next_", ["//evil.test", "https://evil.test", "../x", ""])
def test_login_returns_only_to_app(client, fakes, next_):
    to_entra = client.get("/auth/login", params={"next": next_})
    with TestClient(fakes, base_url=FAKE, follow_redirects=False) as entra:
        back = entra.get(to_entra.headers["location"])
    assert client.get(back.headers["location"]).headers["location"] == "/"
    assert "evil" not in client.get("/auth/logged-out", params={"next": next_}).text


def test_cookie_name_differs_by_port(client, fakes):
    login(client, fakes)
    assert [c.name for c in client.cookies.jar] == ["dify_chat_8443"]


# ---------- Office 形式で保存 ----------

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
TABLE = {"cols": [100, 200], "rows": [
    {"h": 40, "cells": [{"runs": [{"t": "見出し"}], "head": True, "cs": 2}]},
    {"h": 40, "cells": [{"runs": [{"t": "左"}]}, {"runs": [{"t": "右\n2行目"}], "col": 1}]},
]}


def export(client, kind, body):
    return client.post(f"/sample/api/export/{kind}", json=body)


def test_export_pptx(client, fakes):
    login(client, fakes)
    place = {"x": 96, "y": 48, "w": 192, "h": 96}
    shapes = [
        {**place, "fill": {"angle": 90, "stops": [[0, "112233"], [100, "44556680"]]}, "radius": 10},
        {**place, "runs": [{"t": "直せる文字", "size": 40, "bold": True, "color": "ff0000"}]},
        {**place, "image": PNG, "alt": "図の説明"},
        {**place, "table": TABLE},
    ]
    r = export(client, "pptx", {"width": 1280, "height": 720, "slides": [{"shapes": shapes}, {"shapes": []}]})
    assert r.status_code == 200
    deck = Presentation(io.BytesIO(r.content))
    assert (deck.slide_width.inches, deck.slide_height.inches, len(deck.slides)) == (pytest.approx(13.333, abs=0.01), 7.5, 2)
    box, text, picture, table = deck.slides[0].shapes
    assert (box.left.inches, box.top.inches, box.width.inches) == (1, 0.5, 2)
    run = text.text_frame.paragraphs[0].runs[0]
    assert (run.text, run.font.size.pt, run.font.bold, str(run.font.color.rgb)) == ("直せる文字", 30, True, "FF0000")
    assert picture.image.content_type == "image/png"
    assert table.table.cell(0, 0).is_merge_origin and table.table.cell(1, 1).text == "右\v2行目"


def test_export_docx(client, fakes):
    login(client, fakes)
    blocks = [
        {"kind": "heading", "level": 2, "runs": [{"t": "題"}]},
        {"kind": "text", "runs": [{"t": "本文\u0001"}, {"t": "太字", "bold": True}]},
        {"kind": "list", "number": 1, "runs": [{"t": "一つ目"}]},
        {"kind": "table", "table": TABLE},
        {"kind": "image", "image": PNG, "w": 100},
    ]
    r = export(client, "docx", {"blocks": blocks})
    assert r.status_code == 200
    document = Document(io.BytesIO(r.content))
    found = [(p.style.name, p.text) for p in document.paragraphs if p.text]
    assert found == [("Heading 2", "題"), ("Normal", "本文太字"), ("List Number", "一つ目")]  # 制御文字は除く
    assert document.tables[0].cell(1, 1).text == "右\n2行目" and len(document.inline_shapes) == 1


def test_export_xlsx(client, fakes):
    login(client, fakes)
    r = export(client, "xlsx", {"sheets": [{"rows": [["番号", "金額"], ["007", "3,000"], ["=1+1", "-5.5"]]}]})
    assert r.status_code == 200
    rows = [[(c.value, c.data_type) for c in row] for row in load_workbook(io.BytesIO(r.content)).active]
    assert rows[1:] == [[("007", "s"), (3000, "n")], [("=1+1", "s"), (-5.5, "n")]]  # 式として動かさず、番号の 0 も消さない


@pytest.mark.parametrize("kind,body,status", [
    ("pptx", {"width": 1280, "height": 720, "slides": [{"shapes": [{"x": 0, "y": 0, "w": 9, "h": 9, "image": "PHN2Zz4="}]}]}, 422),
    ("pptx", {"width": 1280, "height": 720, "slides": [{"shapes": [{"x": 0, "y": 0, "w": 9, "h": 9, "image": PNG[:24]}]}]}, 422),
    ("pptx", {"width": 1280, "height": 720, "slides": []}, 422),
    ("docx", {"blocks": [{"kind": "text", "runs": [{"t": "x", "color": "red"}]}]}, 422),
    ("docx", {"blocks": [{"kind": "image", "image": PNG[:24]}]}, 422),
    ("exe", {}, 422),
])
def test_export_rejects_wrong_content(client, fakes, kind, body, status):
    login(client, fakes)
    assert export(client, kind, body).status_code == status


def test_export_needs_login_and_has_size_limit(client, fakes, monkeypatch):
    assert export(client, "xlsx", {"sheets": [{"rows": [["a"]]}]}).status_code == 401
    login(client, fakes)
    monkeypatch.setattr("app.main.EXPORT_BYTES", 10)
    assert export(client, "xlsx", {"sheets": [{"rows": [["a"]]}]}).status_code == 413
