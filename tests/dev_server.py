"""偽の Entra ID でログインし、画面を確認する。使い方: python -m tests.dev_server → http://localhost:9101

apps/ の全業務を表示する。apps/<業務名>/.env に DIFY_BASE_URL と DIFY_APP_API_KEY があれば実際の Dify に、無ければ偽の Dify につなぐ。
「プレビューの確認」は、いつも偽の Dify につなぐ。「引用」を含む質問を送ると、tests/samples などのダミーが引用元に出る。
その会話一覧には、tests/samples/answers の見本（1 行目が質問、残りが回答）を最初から入れておく。
"""

import asyncio
import logging
import time
from dataclasses import replace
from pathlib import Path

import uvicorn

from app.catalog import Catalog, Chat
from app.config import load_app, load_settings
from app.dify import Dify
from app.main import create_app

from .fakes import API_KEY, CLIENT_ID, DATASET_API_KEY, TENANT, create_fakes

FAKE = "http://localhost:9100"
APP = "http://localhost:9101"


class DevCatalog(Catalog):
    def __init__(self, folder: Path, env: dict[str, str]):
        super().__init__(folder, env)
        base = load_app(folder / "sample", env).branding
        texts = {"title": "プレビューの確認", "welcome": "「引用して」と送ると、ダミーの元ファイルが引用元に出ます"}
        branding = replace(base, texts=base.texts | texts)
        self._preview = Chat(branding, Dify(env["DIFY_BASE_URL"], env["DIFY_APP_API_KEY"], env["DIFY_DATASET_API_KEY"]))
        self._clients.append(self._preview.dify)

    def all(self) -> dict[str, Chat]:
        return {**super().all(), "preview-test": self._preview}


def add_sample_answers(fakes) -> None:
    files = sorted(Path("tests/samples/answers").glob("*.md"), reverse=True)  # 後に入れたものほど一覧の上に出る
    for i, path in enumerate(files):
        question, answer = path.read_text(encoding="utf-8").split("\n", 1)
        message = {
            "id": f"44444444-4444-4444-{i:04d}-{1:012d}", "query": question, "answer": answer.strip(), "status": "normal",
            "retriever_resources": [], "message_files": [], "created_at": int(time.time()) - 3600,
            "message_tokens": 1020, "answer_tokens": len(answer) // 2, "provider_response_latency": 90,
        }
        fakes.state.conversations[f"33333333-3333-3333-3333-{i:012d}"] = {
            "user": fakes.state.claims["oid"], "count": 1, "name": path.stem.replace("_", " "), "messages": [message], "updated_at": time.time(),
        }


async def main():
    env = {
        "APP_URL": APP,
        "SESSION_SECRET": "development-only-session-secret-0000",
        "ENTRA_TENANT_ID": TENANT,
        "ENTRA_CLIENT_ID": CLIENT_ID,
        "ENTRA_CLIENT_SECRET": "x",
        "DIFY_BASE_URL": f"{FAKE}/v1",
        "DIFY_APP_API_KEY": API_KEY,
        "DIFY_DATASET_API_KEY": DATASET_API_KEY,
    }
    app = create_app(load_settings(env), DevCatalog(Path("apps"), env), authority=FAKE)
    print(f"画面: {APP}", flush=True)
    fakes = create_fakes(FAKE, delay=0.05)
    add_sample_answers(fakes)
    servers = [
        uvicorn.Server(uvicorn.Config(target, host="127.0.0.1", port=port, log_level="warning"))
        for target, port in ((fakes, 9100), (app, 9101))
    ]
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())
