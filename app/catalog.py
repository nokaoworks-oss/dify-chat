"""業務の一覧。apps/<業務名>/ を見て、追加や変更があれば読み直す（再起動は不要）。"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .config import Branding, ConfigError, load_app
from .dify import Dify

log = logging.getLogger("dify_chat")


@dataclass(frozen=True)
class Chat:
    branding: Branding
    dify: Dify
    running: Counter = field(default_factory=Counter)  # 利用者ごとの、回答を作成中の質問の数


class Catalog:
    def __init__(self, folder: Path, shared_env: dict[str, str], transport: httpx.AsyncBaseTransport | None = None):
        self._folder = folder
        self._shared_env = shared_env
        self._transport = transport
        self._loaded: dict[str, tuple[list, Chat | None]] = {}
        self._clients: list[Dify] = []

    def all(self) -> dict[str, Chat]:
        """業務名（フォルダー名）の順に返す。設定に誤りがある業務は、理由をログに出して除く。"""
        loaded = {}
        for folder in sorted(p for p in self._folder.iterdir() if p.is_dir()):
            try:
                state = sorted((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in folder.iterdir())
            except OSError as e:  # 読む権限が無いなど。1 つの業務のために全体を止めない
                state = [str(e)]
            before, chat = self._loaded.get(folder.name, (None, None))
            if state != before:
                try:
                    app = load_app(folder, self._shared_env)
                    chat = Chat(app.branding, Dify(app.dify_base_url, app.dify_app_api_key, app.dify_dataset_api_key, self._transport))
                    self._clients.append(chat.dify)  # 回答中の質問があるため、古いものもすぐには閉じない
                    log.info("apps: %s を読み込みました", folder.name)
                except ConfigError as e:
                    # 書きかけや誤りで使用中の画面を止めないよう、読み込み済みなら前の設定で続ける
                    log.error("apps: %s を読み込めません（%s）: %s", folder.name, "前の設定で継続" if chat else "一覧に出しません", e)
            loaded[folder.name] = (state, chat)
        self._loaded = loaded
        return {name: chat for name, (_, chat) in loaded.items() if chat}

    async def aclose(self):
        for dify in self._clients:
            await dify.aclose()
