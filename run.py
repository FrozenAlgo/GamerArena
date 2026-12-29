"""Single-command launcher for Gaming Arena."""

import uvicorn

from app.config import settings


def main() -> None:
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.app_env.lower() != "production",
    )


if __name__ == "__main__":
    main()
