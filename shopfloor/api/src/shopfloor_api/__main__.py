"""Entrypoint: ``python -m shopfloor_api``."""

import os

import uvicorn

from shopfloor_api.app import create_app
from shopfloor_api.settings import ApiSettings
from shopfloor_common.config import load_settings
from shopfloor_common.logging import configure_logging

PORT = 8000


def main() -> None:
    # Log before settings load so that config.invalid is JSON too.
    configure_logging("api", os.environ.get("SERVICE_VERSION", "unknown"))
    settings = load_settings(ApiSettings)
    configure_logging("api", settings.service_version, settings.log_level)
    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",
        port=PORT,
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=10,
    )


if __name__ == "__main__":
    main()
