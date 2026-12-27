"""偽の Entra ID でログインし、画面を確認する。使い方: python -m tests.dev_server → http://localhost:9101

apps/ の全業務を表示する。apps/<業務名>/.env に DIFY_BASE_URL と DIFY_APP_API_KEY があれば実際の Dify に、無ければ偽の Dify につなぐ。
"""

import asyncio
import logging
from pathlib import Path

import uvicorn

from app.catalog import Catalog
from app.config import load_settings
from app.main import create_app

from .fakes import API_KEY, CLIENT_ID, DATASET_API_KEY, TENANT, create_fakes

FAKE = "http://localhost:9100"
APP = "http://localhost:9101"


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
    app = create_app(load_settings(env), Catalog(Path("apps"), env), authority=FAKE)
    print(f"画面: {APP}", flush=True)
    servers = [
        uvicorn.Server(uvicorn.Config(target, host="127.0.0.1", port=port, log_level="warning"))
        for target, port in ((create_fakes(FAKE, delay=0.05), 9100), (app, 9101))
    ]
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())
