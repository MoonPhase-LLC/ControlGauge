"""Application factory.

Separated from process execution (`main.py`/`supervised.py`) so tests --
and either process entry point -- can construct an app instance directly
from an explicit `Settings` object, without relying on real process
environment variables or starting a real server.

Two modes, one factory:

- **Standalone** (S1-03, `main.py`): `credential_store`/`startup_challenge`
  omitted. A `CredentialStore` is created and immediately pre-populated
  from `Settings.session_token`, preserving S1-03's exact behavior --
  every existing test and code path is unaffected by S1-04.
- **Supervised** (S1-04, `supervised.py`): the caller passes an *empty*
  `CredentialStore` (installed later, over the private channel, only after
  the D-025 challenge succeeds) and a `StartupChallengeState` plus
  `supervised=True`. The one pre-authentication route
  (`routes/challenge.py`) is mounted and exempted from
  `SessionTokenAuthMiddleware` -- and only that one route, and only while
  the challenge is open.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse

from .analysis.coordinator import AnalysisCoordinator
from .auth import SessionTokenAuthMiddleware
from .challenge import StartupChallengeState
from .config import Settings
from .credentials import CredentialStore
from .db import Database
from .evidence.ingest import IngestionService
from .model_runtime.download import DownloadManager
from .model_runtime.manager import ModelRuntimeManager
from .routes.analysis_runs import router as analysis_runs_router
from .routes.artifacts import router as artifacts_router
from .routes.assessments import router as assessments_router
from .routes.catalog import router as catalog_router
from .routes.challenge import CHALLENGE_PATH
from .routes.challenge import router as challenge_router
from .routes.classification import router as classification_router
from .routes.errors import install_error_handlers
from .routes.frameworks import router as frameworks_router
from .routes.hardware import router as hardware_router
from .routes.health import router as health_router
from .routes.mapping import router as mapping_router
from .routes.model_catalog import router as model_catalog_router
from .routes.model_endpoints import router as model_endpoints_router
from .routes.models import router as models_router
from .routes.recommendations import router as recommendations_router

logger = logging.getLogger("controlgauge_service")


def create_app(
    settings: Settings | None = None,
    *,
    credential_store: CredentialStore | None = None,
    startup_challenge: StartupChallengeState | None = None,
    supervised: bool = False,
    database: Database | None = None,
    ingestion: IngestionService | None = None,
    model_runtime: ModelRuntimeManager | None = None,
    downloads: DownloadManager | None = None,
    analysis_coordinator: AnalysisCoordinator | None = None,
) -> FastAPI:
    """`database` is the migrated local database (Sprint 2). Both process
    entry points always pass one; it is optional here only so tests of
    routes that never touch storage need no database. Data routes answer
    503 `database_unavailable` without one. `model_runtime` is the
    Sprint 5 per-capability manager (S5-02); both entry points construct
    one and call `stop_all()` beside `ingestion.stop()` at shutdown.
    `downloads` is the Sprint 6 download manager (S6-04); both entry
    points construct one and call `shutdown()` beside `stop_all()`.
    `analysis_coordinator` is the Sprint 8 executor singleton (S8-06):
    the entry points construct ONE (the single executor thread, S8_SPEC
    §2.2) over the same database + manager and call `shutdown()` first in
    the shutdown sequence; analysis routes answer 503 without one."""
    resolved_settings = settings if settings is not None else Settings()
    docs_enabled = resolved_settings.environment == "development"

    resolved_store = (
        credential_store
        if credential_store is not None
        else CredentialStore.preinstalled(
            resolved_settings.session_token.get_secret_value()
            if resolved_settings.session_token is not None
            else None
        )
    )

    app = FastAPI(
        title="ControlGauge Local Service",
        version="0.1.0",
        debug=False,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = resolved_settings
    app.state.credential_store = resolved_store
    # Always present (possibly `None`) so `routes/challenge.py` never needs
    # `getattr`/`hasattr` -- a missing attribute and an explicit `None` mean
    # the same thing there (route unavailable), so this keeps them the same
    # code path.
    app.state.startup_challenge = startup_challenge
    app.state.database = database
    #: Sprint 4 evidence ingestion; upload routes answer 503 without it.
    app.state.ingestion = ingestion
    #: Sprint 5 model runtime; model routes answer 503 without it.
    app.state.model_runtime = model_runtime
    #: Sprint 6 download manager; download routes answer 503 without it.
    app.state.downloads = downloads
    #: Sprint 8 analysis executor singleton; analysis routes answer 503
    #: without it. Always present (possibly `None`) so the deps provider
    #: never needs `hasattr` — the same convention as `startup_challenge`.
    app.state.analysis_coordinator = analysis_coordinator

    # Outermost of our own middleware: every request, including ones to
    # undefined paths, is checked before routing ever occurs. The
    # challenge-path exemption is `None`/`None` in standalone mode, which
    # `SessionTokenAuthMiddleware` treats as "no exemption at all" --
    # zero unauthenticated routes, exactly like S1-03.
    app.add_middleware(
        SessionTokenAuthMiddleware,
        credential_store=resolved_store,
        challenge_path=CHALLENGE_PATH if startup_challenge is not None else None,
        challenge_state=startup_challenge,
    )

    app.include_router(health_router)
    # Sprint 2 data routes. Authenticated by the middleware above like every
    # other route; errors use the sanitized contract in `routes/errors.py`.
    install_error_handlers(app)
    app.include_router(frameworks_router)
    app.include_router(assessments_router)
    app.include_router(catalog_router)
    app.include_router(artifacts_router)
    # Sprint 5 model routes (S5-05): import/runtime control, behind the
    # same D-009 middleware as every other route.
    app.include_router(models_router)
    # Sprint 6 hardware detection (S6-02): local-only machine facts,
    # behind the same middleware; no new state objects needed.
    app.include_router(hardware_router)
    # Sprint 6 curated catalog (S6-03): structural listing of the shipped
    # manifest + installed state, behind the same middleware.
    app.include_router(model_catalog_router)
    # Sprint 6 user-registered external endpoints (S6-05): loopback-only,
    # probe-gated registration, behind the same middleware.
    app.include_router(model_endpoints_router)
    # Sprint 6 hardware-aware recommendations (S6-06): pure computation
    # over the manifest + cached hardware or a synthetic profile.
    app.include_router(recommendations_router)
    # Sprint 7 artifact classification (S7-05): one pipeline service per
    # request over the database + the model runtime manager, behind the
    # same middleware; a completed attempt answers 200 (S7_SPEC §3.8).
    app.include_router(classification_router)
    # Sprint 8 analysis-run lifecycle (S8-06): guards + atomic create +
    # enqueue answer 202 while the coordinator executor runs the run
    # (S8_SPEC §2.2), behind the same middleware.
    app.include_router(analysis_runs_router)
    # Sprint 8 mapping review (S8-07): candidate reads + the §7.5
    # decision write (200 with the created row) + the six D-019 coverage
    # signals (§8.1), behind the same middleware.
    app.include_router(mapping_router)
    if startup_challenge is not None:
        app.include_router(challenge_router)

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        # Minimal, constant response body regardless of the real error --
        # never a stack trace, file path, or exception message. Deliberately
        # never touches `request.url` (or anything derived from it): building
        # that property re-parses the raw `Host` header via
        # `urllib.parse.urlsplit`, which raises `ValueError` for a
        # syntactically invalid authority (e.g. `Host: [non-IP-text]`) -- a
        # handler that runs *because something already failed* must not be
        # able to fail the same way itself and turn a clean error response
        # into an unhandled exception/traceback. `request.method` is a plain
        # ASGI-scope read (no URL parsing) and the exception *class name*
        # only (no message/args, which could echo back request/config
        # content) goes to the structured log -- both bounded, predefined
        # values, never attacker-controlled request content.
        logger.error(
            "unhandled_exception",
            extra={"method": request.method, "exc_type": type(exc).__name__},
        )
        return JSONResponse({"detail": "Internal Server Error"}, status_code=500)

    # Supervised mode's credential store is *expected* to be empty at this
    # exact point -- the private-channel handshake that installs it hasn't
    # run yet, and `supervised.py` logs its own accurate startup sequence.
    # Warning here would misleadingly suggest a misconfiguration.
    if not supervised and not resolved_store.is_installed:
        logger.warning(
            "no_session_credential_configured",
            extra={
                "hint": (
                    "every request will be rejected until "
                    "CONTROLGAUGE_SESSION_TOKEN is set (standalone mode) or a "
                    "supervising process installs one (S1-04)"
                )
            },
        )

    return app
