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

"""Process-wide ADK session, memory, and artifact services."""

import functools
import os
from typing import Any

from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.adk.cli.service_registry import get_service_registry
from google.adk.memory import BaseMemoryService
from google.adk.sessions import BaseSessionService

from app.memory import get_memory_service as _get_app_memory_service
from app.runtime import create_session_service

SESSION_SERVICE_URI = "shared://session"
ARTIFACT_SERVICE_URI = "shared://artifact"
MEMORY_SERVICE_URI = "shared://memory"


@functools.cache
def get_session_service() -> BaseSessionService:
    """Process-wide persistent `DatabaseSessionService` (SQLite locally, Cloud SQL in prod)."""
    return create_session_service()


@functools.cache
def get_artifact_service() -> GcsArtifactService | InMemoryArtifactService:
    """Process-wide artifact service: GCS when a bucket is set, else in-memory."""
    if bucket := os.environ.get("LOGS_BUCKET_NAME"):
        return GcsArtifactService(bucket_name=bucket)
    return InMemoryArtifactService()


@functools.cache
def get_memory_service() -> BaseMemoryService:
    """Process-wide memory service shared across serving surfaces."""
    return _get_app_memory_service()


_registry: Any = get_service_registry()
_registry.register_session_service("shared", lambda uri, **kw: get_session_service())
_registry.register_artifact_service("shared", lambda uri, **kw: get_artifact_service())
if hasattr(_registry, "register_memory_service"):
    _registry.register_memory_service("shared", lambda uri, **kw: get_memory_service())
