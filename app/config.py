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

"""Typed application configuration and verified Gemini model routing."""

import os
from urllib.parse import quote

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = Field(default="app", validation_alias="APP_NAME")
    root_agent_name: str = Field(
        default="novamart_refund_agent",
        validation_alias="ROOT_AGENT_NAME",
    )
    google_cloud_project: str = Field(
        default="your-gcp-project-id",
        validation_alias="GOOGLE_CLOUD_PROJECT",
    )
    google_cloud_location: str = Field(
        default="global",
        validation_alias="GOOGLE_CLOUD_LOCATION",
    )
    cloud_run_region: str = Field(
        default="us-central1",
        validation_alias="CLOUD_RUN_REGION",
    )

    # Verified live Gemini model IDs on Vertex AI global endpoint
    fast_model: str = Field(
        default="gemini-3.8-flash",
        validation_alias="FAST_MODEL",
    )
    reasoning_model: str = Field(
        default="gemini-3.1-pro-preview",
        validation_alias="REASONING_MODEL",
    )

    # Deterministic synthetic catalog & session persistence
    sqlite_db_path: str = Field(
        default="./data/novamart_synthetic.db",
        validation_alias="NOVAMART_SQLITE_PATH",
    )
    session_db_url: str = Field(
        default="sqlite+aiosqlite:///./data/sessions.db",
        validation_alias="SESSION_DB_URL",
    )

    # Policy & guardrail settings
    hitl_refund_threshold_usd: float = Field(
        default=50.0,
        validation_alias="HITL_REFUND_THRESHOLD_USD",
    )

    # Cloud integration flags (default off for deterministic local/CI runs)
    use_secret_manager: bool = Field(
        default=False,
        validation_alias="USE_SECRET_MANAGER",
    )
    use_cloud_dlp: bool = Field(
        default=False,
        validation_alias="USE_CLOUD_DLP",
    )
    use_cloud_trace: bool = Field(
        default=False,
        validation_alias="USE_CLOUD_TRACE",
    )
    otel_console_export: bool = Field(
        default=False,
        validation_alias="OTEL_CONSOLE_EXPORT",
    )
    use_model_armor: bool = Field(
        default=False,
        validation_alias="USE_MODEL_ARMOR",
    )
    model_armor_template_id: str = Field(
        default="",
        validation_alias="MODEL_ARMOR_TEMPLATE_ID",
    )
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    def resolved_session_db_url(self) -> str:
        """Return Cloud SQL asyncpg URL when Cloud Run env vars exist, else SESSION_DB_URL."""
        explicit_url = os.environ.get("SESSION_DB_URL")
        if explicit_url:
            return explicit_url

        instance_conn = os.environ.get("INSTANCE_CONNECTION_NAME")
        db_pass = os.environ.get("DB_PASS")
        if instance_conn and db_pass:
            db_user = os.environ.get("DB_USER", "postgres")
            db_name = os.environ.get("DB_NAME", "postgres")
            encoded_user = quote(db_user, safe="")
            encoded_pass = quote(db_pass, safe="")
            encoded_instance = instance_conn.replace(":", "%3A")
            return (
                f"postgresql+asyncpg://{encoded_user}:{encoded_pass}@"
                f"/{db_name}?host=/cloudsql/{encoded_instance}"
            )
        return self.session_db_url


def get_settings() -> Settings:
    """Load fresh typed settings from environment."""
    return Settings()


settings = get_settings()
