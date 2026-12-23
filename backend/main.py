import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.config import settings
from routers import auth, search


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Warm the retailers cache from Supabase so the first request doesn't block.
    from services import retailers_service
    retailers_service.preload()

    # Keep catalog prices and stock fresh in the background (needs SerpApi to have
    # filled the catalog, and migration 013). Uses the scraper only: no API calls.
    refresh_task = None
    if (
        settings.catalog_refresh_enabled
        and settings.data_source.strip().lower() != "scraper"
        and settings.serpapi_api_key
    ):
        from services import catalog_pipeline
        refresh_task = asyncio.create_task(catalog_pipeline.refresh_loop())
    try:
        yield
    finally:
        if refresh_task:
            refresh_task.cancel()


app = FastAPI(title="SmartShop Assistant API", lifespan=_lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(search.router)


@app.get("/")
async def health():
    return {"status": "ok"}
