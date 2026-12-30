"""
NESTORA - Phase 1 Mumbai Pilot Backend
FastAPI Modular Monolith wiring 14 task models, Judge, and Orchestrator.
Day-1 Security: CORS protection, Pydantic validation, safe error masking.
"""
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import os
import logging

from backend.app.services import pack
from backend.app.services.repository import RevisionConflict
from backend.app.api import house, swipe, design, family

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("nestora_api")

# In production (Render or AWS Lambda) never fall back to local JSON files: they vanish on every restart.
def config_error(env) -> "str | None":
    """In production a complete AWS store (NESTORA_TABLE + NESTORA_BODIES) or a complete Supabase one, never a partial
    AWS config (it would silently write somewhere else)."""
    if not (env.get("RENDER") or env.get("AWS_LAMBDA_FUNCTION_NAME")):
        return None
    aws = [k for k in ("NESTORA_TABLE", "NESTORA_BODIES") if env.get(k)]
    if aws:
        return None if len(aws) == 2 else "NESTORA_TABLE and NESTORA_BODIES must both be set."
    if env.get("SUPABASE_URL") and env.get("SUPABASE_SERVICE_ROLE_KEY"):
        return None
    return "Set NESTORA_TABLE + NESTORA_BODIES (AWS) or SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY in production."


PROD = bool(os.environ.get("RENDER") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
if config_error(os.environ):
    raise RuntimeError(config_error(os.environ))

if os.environ.get("SENTRY_DSN"):  # crash reports (free plan); off when unset
    import sentry_sdk

    def _scrub(event, _hint):
        h = (event.get("request") or {}).get("headers") or {}
        for k in list(h):
            if k.lower() in ("x-edit-token", "authorization", "cookie"):
                h[k] = "[removed]"
        req = event.get("request") or {}
        for k in ("data", "query_string", "cookies"):  # bodies hold briefs/emails; queries may hold tokens
            req.pop(k, None)
        if req.get("url"):
            req["url"] = req["url"].split("?")[0]
        return event
    sentry_sdk.init(dsn=os.environ["SENTRY_DSN"], send_default_pii=False, include_local_variables=False, traces_sample_rate=0, before_send=_scrub,
                    environment="production" if PROD else "development")

app = FastAPI(
    title="NESTORA API - Architectural Intelligence Platform",
    description="Backend API for Nestora Phase 1 (Mumbai Pilot) - From Plot to Keys.",
    version="1.0.0"
)

# Day-1 Security: CORS Middleware
app.add_middleware(
    CORSMiddleware,
    # Comma-separated in prod, e.g. "https://nestora.vercel.app,https://www.nestora.in"
    allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(","),
    # Optional, for per-branch preview URLs, e.g. ^https://frontend(-[a-z0-9-]+)?-bnbidipta\.vercel\.app$
    allow_origin_regex=os.environ.get("CORS_ORIGIN_REGEX") or None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(RevisionConflict)
async def revision_conflict(request: Request, exc: RevisionConflict):
    """Someone (or a background job) changed the house after this request read it: nothing was saved."""
    return JSONResponse(status_code=409, content={"detail": {"message": "This house changed while you were working. Reload and try again.",
                                                             "scope": "revision_conflict", "revision": exc.current}})


@app.exception_handler(pack.UnsupportedCity)
async def unsupported_city(request: Request, exc: pack.UnsupportedCity):
    """A brief for a city without a rule pack is kept (waitlist) but never designed with another city's rules."""
    return JSONResponse(status_code=422, content={"detail": exc.detail()})


# Global Exception Handler (No raw stack trace leakage to client)
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled error on {request.method} {request.url.path}: {str(exc)}", exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "data": None,
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": "An internal server error occurred. Our engineering team has been notified."
            }
        }
    )


# System Health Check
@app.get("/health", tags=["System"])
def root_health_check():
    return {
        "status": "healthy",
        "service": "nestora_backend",
        "pilot": "Mumbai",
        "version": "1.0.0"
    }


# Mount all public and internal task routers
app.include_router(house.router)
app.include_router(swipe.router)
app.include_router(design.router)
app.include_router(family.router)

if os.environ.get("NESTORA_WORKER") == "1":  # the Lambda job worker only (no public URL): the adapter posts each async invoke here
    from backend.app.services import jobs

    @app.post("/events", include_in_schema=False)
    def run_job(event: dict) -> dict:
        jobs.run(event)
        return {"ok": True}


@app.get("/renders/{house}/{name}", include_in_schema=False)
def render_link(house: str, name: str):
    """A render in the private RENDERS_BUCKET (AWS): redirects to a signed S3 link valid for an hour.
    ponytail: stands in for CloudFront until the account may create distributions; then RENDERS_URL points there."""
    import re
    from fastapi.responses import RedirectResponse
    bucket = os.environ.get("RENDERS_BUCKET")
    if not bucket or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", house) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name) or ".." in name:
        return JSONResponse(status_code=404, content={"detail": "Not found."})
    import boto3
    url = boto3.client("s3").generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": f"{house}/{name}"}, ExpiresIn=3600)
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "public, max-age=3000"})
