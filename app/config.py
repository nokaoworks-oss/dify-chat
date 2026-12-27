"""設定の読み込み。環境の値は環境変数（.env）、見た目は branding.toml から読む。

業務ごとの値はコードに書かない。足りない値や誤った値があれば、起動時に止める。
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

ENV_NAMES = [
    "APP_ID",
    "APP_URL",
    "SESSION_SECRET",
    "ENTRA_TENANT_ID",
    "ENTRA_CLIENT_ID",
    "ENTRA_CLIENT_SECRET",
    "DIFY_BASE_URL",
    "DIFY_APP_API_KEY",
]
OPTIONAL_ENV_NAMES = ["DIFY_DATASET_API_KEY"]  # 空なら、引用元は抜粋だけを表示する
TEXT_KEYS = ["title", "welcome", "placeholder", "notice"]
COLOR_KEYS = ["primary", "on_primary", "background", "sidebar", "text", "user_message"]
ICON_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Branding:
    texts: dict[str, str]
    colors: dict[str, str]
    icon: Path

    @property
    def icon_type(self) -> str:
        return ICON_TYPES[self.icon.suffix.lower()]

    @property
    def css(self) -> str:
        lines = [f"  --{name.replace('_', '-')}: {value};" for name, value in self.colors.items()]
        return ":root {\n" + "\n".join(lines) + "\n}\n"


@dataclass(frozen=True)
class Settings:
    app_id: str
    app_url: str
    session_secret: str
    entra_tenant_id: str
    entra_client_id: str
    entra_client_secret: str
    dify_base_url: str
    dify_app_api_key: str
    dify_dataset_api_key: str
    branding: Branding


def load_branding(folder: Path) -> Branding:
    path = folder / "branding.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path} を読めません: {e}") from e

    texts = {k: data.get(k) for k in TEXT_KEYS}
    colors = {k: data.get("colors", {}).get(k) for k in COLOR_KEYS}
    errors = [f"{k} を文字列で指定してください" for k, v in texts.items() if not isinstance(v, str)]
    errors += [
        f"colors.{k} を #RRGGBB で指定してください"
        for k, v in colors.items()
        if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v)
    ]
    icon = folder / Path(str(data.get("icon", ""))).name
    if icon.suffix.lower() not in ICON_TYPES or not icon.is_file():
        errors.append(f"icon の画像がありません（使える形式: {' '.join(ICON_TYPES)}）")
    if errors:
        raise ConfigError(f"{path}: " + " / ".join(errors))
    return Branding(texts=texts, colors=colors, icon=icon)


def load_settings(env: dict[str, str], folder: Path) -> Settings:
    values = {name.lower(): env.get(name, "").strip() for name in ENV_NAMES + OPTIONAL_ENV_NAMES}
    missing = [name for name in ENV_NAMES if not values[name.lower()]]
    if missing:
        raise ConfigError("設定がありません: " + ", ".join(missing))
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", values["app_id"]):
        raise ConfigError("APP_ID は半角の小文字、数字、ハイフンで指定してください")
    if len(values["session_secret"]) < 32:
        raise ConfigError("SESSION_SECRET は 32 文字以上にしてください")
    url = urlsplit(values["app_url"])
    if not url.netloc or url.path or url.query:
        raise ConfigError("APP_URL は https://ホスト名:ポート の形で指定してください（末尾の / は不要）")
    values["dify_base_url"] = values["dify_base_url"].rstrip("/")
    return Settings(**values, branding=load_branding(folder))
