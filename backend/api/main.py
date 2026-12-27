"""FastAPI application entry point (task 4.1).

Run locally:   uvicorn backend.api.main:app --reload
In Docker:     see Dockerfile / docker-compose.yml (service "api")

Data endpoints: tasks 4.2 + 4.2b. Models (task 4.3): the prediction model and
the plate recognizer are loaded ONCE at startup from MODEL_DIR. If a model file
is missing the API still starts (data endpoints keep working): the card's
prediction is null and the model endpoints answer 503.
"""

import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy import Engine

from backend.api.auth import LoginLimiter, load_auth_config
from backend.api.config import (load_settings, messenger_settings, oil_interval_km, payment_due_hours, reminder_rules,
                            unpaid_lookback_days)
from backend.api.config import model_dir as model_dir_from_env
from backend.api.db import create_db_engine
from backend.api.messenger.logs import install_log_filter
from backend.api.messenger.send import GraphSender
from backend.api.prediction import load_predictor
from backend.api.routers import (auth, companies, destinations, health, km_checks, messenger, payments, plates, products,
                             readings, reminders, services, stats, vehicles)
from ml.vision.plate_reader import PlateRecognizer

API_VERSION = "0.20.0"  # = docs/api_contract.md version
log = logging.getLogger("uvicorn.error")


def _load(what: str, loader: Callable[[Path], Any], folder: Path) -> Any:
    """Load one model; on failure log why and return None (the API runs without it)."""
    try:
        return loader(folder)
    except (OSError, ValueError, KeyError) as exc:
        log.warning("%s not loaded from %s: %s", what, folder, exc)
        return None


def create_app(engine: Engine | None = None, model_dir: Path | None = None) -> FastAPI:
    """Build the FastAPI app.

    ``engine`` is for tests (e.g. an in-memory SQLite engine). When it is None,
    settings are read from the environment at startup, not at import time, so
    importing this module never needs a database or a password.
    ``model_dir`` is for tests too; default = MODEL_DIR env or ./models.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        oil_interval_km()  # 9.5a: a bad OIL_INTERVAL_KM stops the start here, not every card request
        reminder_rules()   # 9.5c/9.14a: bad REMINDER_DAYS / AT_RISK_DAYS / REMINDER_LEAD_DAYS / KM_CHECK_DAYS stop it too
        unpaid_lookback_days()  # 9.12-3: a bad ARTLAB_UNPAID_LOOKBACK_DAYS stops it too
        payment_due_hours()  # 9.16b: a bad PAYMENT_DUE_HOURS stops it too
        # 8.5r: UI_PASSWORD + AUTH_SECRET read once; UI_PASSWORD set without AUTH_SECRET stops the start
        app.state.auth = load_auth_config()
        # 9.15a: MESSENGER_ENABLED=true with an empty META_* value stops the start here
        bot = messenger_settings()
        app.state.messenger_sender = (GraphSender(bot.page_id, bot.page_token, bot.graph_version) if bot.enabled
                                      else None)
        app.state.engine = engine if engine is not None else create_db_engine(load_settings().database_url)
        folder = model_dir if model_dir is not None else model_dir_from_env()
        app.state.predictor = _load("prediction model", load_predictor, folder)
        app.state.recognizer = _load("plate recognizer", PlateRecognizer, folder)
        yield
        app.state.engine.dispose()  # close pooled connections on shutdown

    install_log_filter()  # 9.15a: the webhook's verify token never reaches the access log
    app = FastAPI(title="Oil Change Predictor API", version=API_VERSION, lifespan=lifespan)
    app.state.clock = time.time                # tests replace it to test token expiry and the lock
    app.state.login_limiter = LoginLimiter()   # wrong-password counts, in memory (8.5r)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(vehicles.router)
    app.include_router(services.router)
    app.include_router(stats.router)
    app.include_router(destinations.router)
    app.include_router(companies.router)  # Airtable task 3: who can pay
    app.include_router(products.router)  # Airtable task 5: filter list
    app.include_router(plates.router)
    app.include_router(reminders.router)
    app.include_router(payments.router)  # task 9.6b-4: Artlab payments, read only
    app.include_router(readings.router)   # task 9.14a: driver km readings
    app.include_router(km_checks.router)  # task 9.14a: «Км шалгах» list
    app.include_router(messenger.router)  # task 9.15a: Messenger km bot (webhook public via Caddy, signed only)
    return app


app = create_app()
