import asyncio
import io
import json
import logging
import shutil
import time
import zipfile
from base64 import b64encode
from pathlib import Path

from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from joserfc.jwk import RSAKey

from app import auth, documents
from app.catalog import Catalog
from app.config import ConfigError, load_app, load_settings
from app.dify import DifyError
from app.main import create_app

from .fakes import API_KEY, CLIENT_ID, DATASET_API_KEY, TASK_ID, TENANT, create_fakes
from .files import FILES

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
    assert result["手引.docx"]["kind"] == "html" and "<p>領収書を添付する。</p>" in result["手引.docx"]["html"]
    assert result["旅費.xlsx"]["sheets"] == [
        {"name": "旅費", "rows": [["区分", "上限"], ["宿泊", "9800"]], "truncated": False},
        {"name": "空欄あり", "rows": [["", "値"]], "truncated": False},
    ]
    assert result["一覧.csv"]["sheets"][0]["rows"] == [["品名", "数量"], ["鉛筆", "10"]]
    assert result["メモ.txt"] == {"kind": "text", "text": "申請は<b>5日前</b>まで"}
    assert result["案内.md"]["kind"] == "markdown"
    assert result["古い.doc"] == result["壊れた.docx"] == {"kind": "none"}
    assert all("authorization" not in h for h in fakes.state.file_headers)


def test_source_file(client, fakes):
    login(client, fakes)
    sources = ask_with_sources(client)
    r = client.get(sources["規程.pdf"][1] + "/file")
    assert r.content == FILES["規程.pdf"][0] and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["content-security-policy"] == "frame-ancestors 'self'"
    r = client.get(sources["規程.pdf"][1] + "/file?download=true")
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
    fakes.state.no_file.add("77777777-7777-7777-7777-000000000000")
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
    rows = "\n".join(str(i) for i in range(documents.MAX_ROWS + 1)).encode()
    (sheet,) = documents.preview("a.csv", rows, "", 1)["sheets"]
    assert len(sheet["rows"]) == documents.MAX_ROWS and sheet["truncated"]
    data = FILES["規程.pdf"][0]
    assert documents.preview("a.pdf", data, "どこにも無い文章", 1) == {"kind": "pdf", "page": None}
    assert documents.find_page(data, "XXXXXX Travel expenses YYYYYY") == 2  # 一部だけ一致
    assert documents.preview("a.pdf", b"%PDF-broken", "x", 1) == {"kind": "pdf", "page": None}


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
    edit(path, "#1f5fa8", "#aa3300")
    edit(path, "icon.svg", "logo.png")
    (apps / "sample" / "logo.png").write_bytes(b"png-data")
    client = make_client(fakes)
    login(client, fakes)
    assert "<title>契約 &lt;相談&gt;</title>" in client.get("/sample/").text
    assert "--primary: #aa3300;" in client.get("/sample/theme.css").text
    icon = client.get("/sample/icon")
    assert (icon.content, icon.headers["content-type"]) == (b"png-data", "image/png")


@pytest.mark.parametrize("old,new", [
    ('primary = "#1f5fa8"', 'primary = "red; } body { display: none"'),
    ('title = "AIチャット"', ""),
    ('icon = "icon.svg"', 'icon = "none.png"'),
    ('icon = "icon.svg"', 'icon = ".env"'),
    ("[colors]", "colors = 1\n[other]"),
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
    edit(add_app(apps, "broken") / "branding.toml", "#1f5fa8", "red")
    for name in ("Bad_ID", "auth"):
        add_app(apps, name)
    client = make_client(fakes)
    login(client, fakes)
    assert titles(client) == [("sample", "AIチャット")]
    assert "broken" in caplog.text and "colors.primary" in caplog.text
    # 使用中の業務の設定を誤っても、直すまで前の設定で動く
    path = apps / "sample" / "branding.toml"
    edit(path, "#1f5fa8", "red")
    assert "#1f5fa8" in client.get("/sample/theme.css").text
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
