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

"""Google Cloud Secret Manager loader with deterministic environment fallback."""

import os
from typing import Any, Protocol

from google.cloud import secretmanager

from app.config import Settings, get_settings


class SecretManagerClientProtocol(Protocol):
    """Minimal protocol for Google Cloud Secret Manager client injection."""

    def access_secret_version(self, request: dict[str, Any]) -> Any:
        """Access a secret version payload."""


class SecretLoader:
    """Loads runtime secrets from Secret Manager with safe local env fallback."""

    def __init__(
        self,
        *,
        app_settings: Settings | None = None,
        client: SecretManagerClientProtocol | None = None,
    ) -> None:
        self._settings = app_settings or get_settings()
        self._client = client

    def _get_client(self) -> SecretManagerClientProtocol:
        if self._client is None:
            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var: str | None = None,
        default: str | None = None,
        version: str = "latest",
    ) -> str | None:
        """Resolve a secret from Secret Manager when enabled, falling back to env.

        Args:
            secret_id: Secret Manager secret identifier (not the secret value).
            env_var: Optional environment variable override/fallback name.
            default: Default value when neither Secret Manager nor env provides one.
            version: Secret Manager version alias (defaults to ``latest``).

        Returns:
            The resolved secret string or ``default`` if unavailable.
        """
        fallback_key = env_var or secret_id.upper().replace("-", "_")

        if (
            self._settings.use_secret_manager
            and self._settings.google_cloud_project
            and self._settings.google_cloud_project != "your-gcp-project-id"
        ):
            resource_name = (
                f"projects/{self._settings.google_cloud_project}"
                f"/secrets/{secret_id}/versions/{version}"
            )
            try:
                response = self._get_client().access_secret_version(
                    request={"name": resource_name}
                )
                payload_bytes: bytes = response.payload.data
                return payload_bytes.decode("utf-8").strip()
            except Exception as exc:
                from app.observability import get_logger

                get_logger(__name__).warning(
                    "secret_manager_fallback_triggered",
                    secret_id=secret_id,
                    fallback_env_var=fallback_key,
                    error_type=type(exc).__name__,
                )

        return os.environ.get(fallback_key, default)
