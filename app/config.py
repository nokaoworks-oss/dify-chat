"""設定の読み込み。共通の値は環境変数（.env）、業務ごとの値は apps/<業務名>/ の .env と branding.toml から読む。

業務ごとの値はコードに書かない。
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

ENV_NAMES = [
    "APP_URL",
    "SESSION_SECRET",
    "ENTRA_TENANT_ID",
    "ENTRA_CLIENT_ID",
    "ENTRA_CLIENT_SECRET",
]
DIFY_ENV_NAMES = ["DIFY_BASE_URL", "DIFY_APP_API_KEY", "DIFY_DATASET_API_KEY"]  # 最後のものが空なら、引用元は抜粋だけを表示する
APP_ID = r"[a-z0-9][a-z0-9-]*"  # 業務名。URL に使う
RESERVED_IDS = ["auth", "static", "healthz"]  # 共通の URL と重なる名前
TEXT_KEYS = ["title", "welcome", "placeholder", "notice", "reference_pattern"]
COLOR_KEYS = ["primary", "on_primary", "accent", "background", "sidebar", "sidebar_text", "text", "user_message"]
LIMIT_KEYS = {"query_chars": 1, "running_per_user": 1, "preview_mb": 1, "history_days": 0}  # 名前 -> 最小値
ICON_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Branding:
    texts: dict[str, str]
    colors: dict[str, str]
    limits: dict[str, int]
    icon: Path

    @property
    def icon_type(self) -> str:
        return ICON_TYPES[self.icon.suffix.lower()]

    @property
    def css(self) -> str:
        lines = [f"  --{name.replace('_', '-')}: {value};" for name, value in self.colors.items()]
        return ":root {\n" + "\n".join(lines) + "\n}\n"


@dataclass(frozen=True)
class AppSettings:
    dify_base_url: str
    dify_app_api_key: str
    dify_dataset_api_key: str
    branding: Branding


@dataclass(frozen=True)
class Settings:
    app_url: str
    session_secret: str
    entra_tenant_id: str
    entra_client_id: str
    entra_client_secret: str


def load_branding(folder: Path) -> Branding:
    path = folder / "branding.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path} を読めません: {e}") from e

    texts = {k: data.get(k) for k in TEXT_KEYS}
    tables = {name: data[name] if isinstance(data.get(name), dict) else {} for name in ("colors", "limits")}
    colors = {k: tables["colors"].get(k) for k in COLOR_KEYS}
    limits = {k: tables["limits"].get(k) for k in LIMIT_KEYS}
    errors = [f"{k} を文字列で指定してください" for k, v in texts.items() if not isinstance(v, str)]
    errors += [
        f"colors.{k} を #RRGGBB で指定してください"
        for k, v in colors.items()
        if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v)
    ]
    errors += [f"limits.{k} を {LIMIT_KEYS[k]} 以上の整数で指定してください" for k, v in limits.items() if type(v) is not int or v < LIMIT_KEYS[k]]
    try:
        re.compile(str(texts["reference_pattern"]))
    except re.error as e:
        errors.append(f"reference_pattern の書き方が正しくありません（{e}）")
    icon = folder / Path(str(data.get("icon", ""))).name
    if icon.suffix.lower() not in ICON_TYPES or not icon.is_file():
        errors.append(f"icon の画像がありません（使える形式: {' '.join(ICON_TYPES)}）")
    if errors:
        raise ConfigError(f"{path}: " + " / ".join(errors))
    return Branding(texts=texts, colors=colors, limits=limits, icon=icon)


def read_env(path: Path) -> dict[str, str]:
    """「名前=値」を 1 行ずつ書いたファイルを読む。# で始まる行は無視する。"""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} を読めません: {e}") from e
    pairs = [line.partition("=") for line in lines if "=" in line and not line.lstrip().startswith("#")]
    return {name.strip(): value.strip().strip("\"'") for name, _, value in pairs}


def load_app(folder: Path, shared_env: dict[str, str]) -> AppSettings:
    """業務の設定。Dify の値は業務の .env を優先し、空なら共通の .env の値を使う。"""
    if not re.fullmatch(APP_ID, folder.name) or folder.name in RESERVED_IDS:
        raise ConfigError(f"フォルダー名は半角の小文字、数字、ハイフンにしてください（{'、'.join(RESERVED_IDS)} は使えません）")
    env = read_env(folder / ".env")
    values = {name.lower(): env.get(name) or shared_env.get(name, "").strip() for name in DIFY_ENV_NAMES}
    missing = [name for name in DIFY_ENV_NAMES if not values[name.lower()] and name != "DIFY_DATASET_API_KEY"]
    if missing:
        raise ConfigError("設定がありません: " + ", ".join(missing))
    values["dify_base_url"] = values["dify_base_url"].rstrip("/")
    return AppSettings(**values, branding=load_branding(folder))


def load_settings(env: dict[str, str]) -> Settings:
    values = {name.lower(): env.get(name, "").strip() for name in ENV_NAMES}
    missing = [name for name in ENV_NAMES if not values[name.lower()]]
    if missing:
        raise ConfigError("設定がありません: " + ", ".join(missing))
    if len(values["session_secret"]) < 32:
        raise ConfigError("SESSION_SECRET は 32 文字以上にしてください")
    url = urlsplit(values["app_url"])
    if not url.netloc or url.path or url.query:
        raise ConfigError("APP_URL は https://ホスト名:ポート の形で指定してください（末尾の / は不要）")
    return Settings(**values)
