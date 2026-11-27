"""Liveness and readiness probes. Both are public: load balancers send no API key."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.dependencies import ServicesDep
from app.schemas import HealthResponse, ReadyResponse

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Liveness: the process is up. It checks nothing else, so a slow provider never
    gets a healthy container restarted."""
    return HealthResponse(status="ok")


@router.get("/readyz", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
async def readyz(services: ServicesDep) -> JSONResponse:
    """Readiness: the provider answers, so this instance should receive traffic."""
    ready = await services.provider.ready()
    body = ReadyResponse(status="ready" if ready else "not_ready", provider=services.provider.name)
    return JSONResponse(body.model_dump(), status_code=200 if ready else 503)
