"""
Cricket Intelligence Platform — FastAPI Backend
================================================

REST API serving precomputed analytical data from PostgreSQL.

Design principles:
- All heavy computation happens in the Spark pipeline (offline)
- This API simply queries precomputed results
- Lightweight, fast responses
- Proper error handling and validation
"""

from contextlib import asynccontextmanager
from anyio.to_thread import current_default_thread_limiter
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from dotenv import load_dotenv
import os
import logging

# Environment configuration must be loaded before importing database-backed
# routes; those modules construct their engines at import time.
load_dotenv()

from backend.routes import players, teams, venues, matches, matchups, rankings, news, live, competitions, analytics, dashboard
from backend.routes import catalog, scorecard_job, search
from backend.routes import career_job
from backend.utils.cache_control import edge_cache_policy
from backend.utils.database import init_db, close_db, engine
from backend.services.catalog_revision import REQUEST_CATALOG_REVISION
from backend.utils.security_headers import SecurityHeadersMiddleware, response_security_headers

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle — startup and shutdown."""
    if os.getenv("VERCEL"):
        # Sync SQLAlchemy handlers run in AnyIO workers. Bound per-instance
        # concurrency instead of letting the default 40 workers each open a
        # Supabase connection; NullPool still releases idle connections.
        current_default_thread_limiter().total_tokens = 8
    # Local SQLite is self-bootstrapping. Production PostgreSQL schema changes
    # remain an explicit deployment/migration responsibility.
    if engine.dialect.name == "sqlite":
        init_db()
    yield
    # Shutdown
    close_db()


app = FastAPI(
    title="Cricket Intelligence Platform",
    description="REST API for cricket analytics and intelligence",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS configuration
ALLOWED_ORIGINS = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://localhost:5174,http://localhost:5175,http://localhost:5176,http://localhost:3000,http://localhost:8080"
).split(",")
ALLOWED_ORIGINS = [origin.strip().rstrip('/') for origin in ALLOWED_ORIGINS if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["Accept", "Content-Type"],
)

# GZip compression — reduces API egress by ~70-80% for JSON responses
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(SecurityHeadersMiddleware)


@app.middleware("http")
async def add_edge_cache_headers(request: Request, call_next):
    """Cache public read responses at Vercel's edge by data freshness."""
    requested_revision = request.query_params.get("catalog_version")
    token = REQUEST_CATALOG_REVISION.set(requested_revision if requested_revision and len(requested_revision) <= 100 else None)
    try:
        response = await call_next(request)
    finally:
        REQUEST_CATALOG_REVISION.reset(token)

    if request.method != "GET" or response.status_code != 200:
        return response

    existing_cache_control = response.headers.get("Cache-Control", "").casefold()
    if "private" in existing_cache_control or "no-store" in existing_cache_control:
        return response

    policy = edge_cache_policy(request.url.path, request.query_params)
    if policy is None:
        return response

    # Browsers revalidate so a new deployment is visible immediately.  Shared
    # CDNs retain public responses and refresh them in the background.
    response.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
    response.headers["CDN-Cache-Control"] = policy.cdn_cache_control
    response.headers["Vercel-CDN-Cache-Control"] = policy.cdn_cache_control
    return response

# Include routers
app.include_router(players.router, prefix="/api/players", tags=["Players"])
app.include_router(teams.router, prefix="/api/teams", tags=["Teams"])
app.include_router(venues.router, prefix="/api/venues", tags=["Venues"])
app.include_router(matches.router, prefix="/api/matches", tags=["Matches"])
app.include_router(matchups.router, prefix="/api/matchups", tags=["Matchups"])
app.include_router(rankings.router, prefix="/api/rankings", tags=["Rankings"])
app.include_router(news.router, prefix="/api/news", tags=["News"])
app.include_router(live.router, prefix="/api/live", tags=["Live"])
app.include_router(competitions.router, prefix="/api/competitions", tags=["Competitions"])
app.include_router(analytics.router, prefix="/api/analytics", tags=["Analytics"])
app.include_router(dashboard.router, prefix="/api/dashboard", tags=["Dashboard"])
app.include_router(scorecard_job.router, prefix="/api/internal")
app.include_router(career_job.router, prefix="/api/internal")
app.include_router(catalog.router, prefix="/api/catalog", tags=["Catalog"])
app.include_router(search.router, prefix="/api/search", tags=["Search"])


# Global exception handler for unhandled errors
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch-all handler to prevent internal errors from leaking details."""
    logger.error(f"Unhandled error: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers=response_security_headers(request.url.path, authorized_request='authorization' in request.headers),
    )


@app.get("/")
async def root():
    return {
        "name": "Cricket Intelligence Platform",
        "version": "1.0.0",
        "docs": "/docs",
    }


@app.get("/api/health")
def health_check():
    """Health check with lightweight database connectivity test."""
    try:
        with engine.connect() as conn:
            conn.execute(__import__("sqlalchemy").text("SELECT 1"))
        return {"status": "healthy", "database": "connected"}
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "disconnected"},
        )
