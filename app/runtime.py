# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Runtime wiring for `DatabaseSessionService` (SQLite / Cloud SQL) and `Runner`."""

from pathlib import Path

from google.adk.apps import App
from google.adk.memory import BaseMemoryService
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, DatabaseSessionService

from app.agent import app as default_app
from app.config import Settings, get_settings
from app.memory import get_memory_service


def _ensure_sqlite_parent_dir(db_url: str) -> None:
    """Ensure local parent directory exists for SQLite session URLs."""
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if db_url.startswith(prefix):
            raw_path = db_url[len(prefix) :].split("?", 1)[0]
            if raw_path and raw_path != ":memory:":
                Path(raw_path).expanduser().resolve().parent.mkdir(
                    parents=True, exist_ok=True
                )
            return


def create_session_service(
    app_settings: Settings | None = None,
) -> DatabaseSessionService:
    """Create persistent `DatabaseSessionService` (SQLite locally, Cloud SQL in prod)."""
    cfg = app_settings or get_settings()
    db_url = cfg.resolved_session_db_url()
    _ensure_sqlite_parent_dir(db_url)
    return DatabaseSessionService(db_url=db_url)


def create_runner(
    *,
    adk_app: App | None = None,
    app_settings: Settings | None = None,
    session_service: BaseSessionService | None = None,
    memory_service: BaseMemoryService | None = None,
) -> Runner:
    """Create an ADK `Runner` wired with `DatabaseSessionService` and memory service."""
    cfg = app_settings or get_settings()
    active_app = adk_app or default_app
    active_sessions = session_service or create_session_service(cfg)
    active_memory = memory_service or get_memory_service()
    return Runner(
        app=active_app,
        session_service=active_sessions,
        memory_service=active_memory,
        auto_create_session=True,
    )
