from __future__ import annotations

import uvicorn

from webhook2rabbitmq.config import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        "webhook2rabbitmq.main:app",
        host=settings.server.host,
        port=settings.server.port,
        log_level=settings.server.log_level,
    )


if __name__ == "__main__":
    main()
