"""Standalone process entry point.

`python -m controlgauge_service` or the `controlgauge-service` console
script. Reads `Settings` from the environment (see `config.py`), fails
closed at startup if the host/port configuration is structurally invalid,
and otherwise starts serving -- including with no session token configured
yet, which is the normal pre-S1-04 state (every request gets 401 until one
is set).
"""

from __future__ import annotations

import logging
import sys

import uvicorn
from pydantic import ValidationError

from .analysis.coordinator import AnalysisCoordinator, mark_interrupted_runs
from .app import create_app
from .config import Settings
from .db import DatabaseInitError, initialize_database
from .evidence.ingest import start_ingestion
from .logging_config import configure_logging
from .model_runtime.download import DownloadManager
from .model_runtime.manager import ModelRuntimeManager

logger = logging.getLogger("controlgauge_service")


def main() -> None:
    configure_logging()

    try:
        settings = Settings()
    except ValidationError as exc:
        # Startup-only, operator-facing diagnostic on stderr -- never an
        # HTTP response. Configuration values (host/port/environment) are
        # not secrets; the session token is a `SecretStr` and pydantic
        # never renders its value in this output.
        print(f"controlgauge-service: invalid configuration:\n{exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    try:
        database = initialize_database()
    except DatabaseInitError as exc:
        # Fixed category only -- never the path (it contains the OS user name).
        print(f"controlgauge-service: database unavailable: {exc.reason}", file=sys.stderr)
        raise SystemExit(1) from None

    # A restart interrupted whatever was queued or running: relabel the
    # open analysis runs terminal BEFORE any request can observe them
    # (spec §4.7 -- models never auto-start, so nothing may honestly
    # resume).
    mark_interrupted_runs(database)

    ingestion = start_ingestion(database)
    model_runtime = ModelRuntimeManager(settings.llama_server)
    downloads = DownloadManager(database)
    # Sprint 8: the ONE analysis executor (S8_SPEC §2.2) over the same
    # database + manager; queued runs left by the §4.7 sweep above are
    # already terminal, so the executor starts empty and idle.
    coordinator = AnalysisCoordinator(database, model_runtime)
    app = create_app(
        settings,
        database=database,
        ingestion=ingestion,
        model_runtime=model_runtime,
        downloads=downloads,
        analysis_coordinator=coordinator,
    )

    logger.info(
        "starting",
        extra={
            "host": settings.host,
            "port": settings.port,
            "environment": settings.environment,
            "credential_configured": settings.has_valid_credential_configured,
        },
    )

    try:
        uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")
    finally:
        # The executor stops claiming first; an in-flight model call
        # finishes or fails on its own (its own sanitized failure path).
        coordinator.shutdown()
        model_runtime.stop_all()
        downloads.shutdown()
        if ingestion is not None:
            ingestion.stop()
        database.dispose()


if __name__ == "__main__":
    main()
