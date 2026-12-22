from __future__ import annotations

import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import router
from .config import get_settings
from .render import expire_renders
from .storage import get_store

_stop = threading.Event()


def _janitor() -> None:
    cfg = get_settings()
    store = get_store()
    interval = max(1, cfg.retention_interval_minutes) * 60
    while not _stop.wait(interval):
        try:
            removed = 0
            for d in store.list_documents(1000):
                removed += expire_renders(cfg.doc_dir(d["id"]), cfg.render_cache_ttl_hours)
            if removed:
                store.add_event("system", "retention", f"Expired {removed} rendered page images")
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.docs_dir.mkdir(parents=True, exist_ok=True)
    get_store()
    t = threading.Thread(target=_janitor, name="cz-janitor", daemon=True)
    t.start()
    yield
    _stop.set()


app = FastAPI(title="Contractzee 1308", version=__version__, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=str(DIST), html=True), name="frontend")
else:
    @app.get("/")
    def root() -> JSONResponse:
        return JSONResponse(
            {
                "service": "contractzee1308",
                "version": __version__,
                "api": "/api/health",
                "docs": "/docs",
                "note": "Frontend not built; run npm run build in frontend/",
            }
        )
