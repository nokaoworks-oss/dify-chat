"""偽の Entra ID でログインし、画面を確認する。使い方: python -m tests.dev_server [業務名] → http://localhost:9101

apps/<業務名>/.env に DIFY_APP_API_KEY があれば、.env に書かれた実際の Dify につなぐ。無ければ偽の Dify を使う。
"""

import asyncio
import sys
from pathlib import Path

import uvicorn

from app.config import load_settings
from app.main import create_app

from .fakes import API_KEY, CLIENT_ID, DATASET_API_KEY, TENANT, create_fakes

FAKE = "http://localhost:9100"
APP = "http://localhost:9101"


def read_dify_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    lines = [line.partition("=") for line in path.read_text(encoding="utf-8-sig").splitlines()]
    values = {key.strip(): value.strip() for key, _, value in lines if key.strip().startswith("DIFY_")}
    return values if values.get("DIFY_APP_API_KEY") else {}


async def main(name: str):
    real = read_dify_env(Path("apps") / name / ".env")
    print(f"Dify: {real.get('DIFY_BASE_URL', '偽物')}  画面: {APP}", flush=True)
    env = {
        "APP_ID": name,
        "APP_URL": APP,
        "SESSION_SECRET": "development-only-session-secret-0000",
        "ENTRA_TENANT_ID": TENANT,
        "ENTRA_CLIENT_ID": CLIENT_ID,
        "ENTRA_CLIENT_SECRET": "x",
        "DIFY_BASE_URL": f"{FAKE}/v1",
        "DIFY_APP_API_KEY": API_KEY,
        "DIFY_DATASET_API_KEY": DATASET_API_KEY,
        **real,
    }
    app = create_app(load_settings(env, Path("apps") / name), authority=FAKE)
    servers = [
        uvicorn.Server(uvicorn.Config(target, host="127.0.0.1", port=port, log_level="warning"))
        for target, port in ((create_fakes(FAKE, delay=0.05), 9100), (app, 9101))
    ]
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "sample"))
