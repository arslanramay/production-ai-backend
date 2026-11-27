"""`python -m app`: run the server with host and port from settings (`HOST`, `PORT`)."""

import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        # Our JSON logging replaces uvicorn's config, and RequestContextMiddleware
        # already writes one line per request, so uvicorn's access log would duplicate it.
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
