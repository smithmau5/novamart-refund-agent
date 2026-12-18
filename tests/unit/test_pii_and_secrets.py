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

"""Deterministic unit tests for `PiiRedactor` (Cloud DLP + regex) and `SecretLoader`."""

from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.pii import (
    REDACTED_CARD,
    REDACTED_EMAIL,
    REDACTED_PHONE,
    REDACTED_SSN,
    PiiRedactor,
)
from app.secrets import SecretLoader


def test_pii_redactor_regex_standalone_and_nested_structures() -> None:
    """Regex fallback redacts email, phone, payment card, and SSN across nested dicts."""
    cfg = Settings(use_cloud_dlp=False)
    redactor = PiiRedactor(app_settings=cfg)

    raw_text = (
        "Email alex.rivera@example.com, phone 555-0142 or (415) 555-0199, "
        "card 4111 1111 1111 4242, SSN 123-45-6789."
    )
    scrubbed = redactor.redact_text(raw_text)

    assert "alex.rivera@example.com" not in scrubbed
    assert "555-0142" not in scrubbed
    assert "555-0199" not in scrubbed
    assert "4111 1111 1111 4242" not in scrubbed
    assert "123-45-6789" not in scrubbed
    assert REDACTED_EMAIL in scrubbed
    assert REDACTED_PHONE in scrubbed
    assert REDACTED_CARD in scrubbed
    assert REDACTED_SSN in scrubbed
    assert redactor.contains_unredacted_pii(scrubbed) is False

    nested = {
        "user": "Alex Rivera",
        "contacts": ["alex.rivera@example.com", "555-0142"],
        "meta": ("123-45-6789", {"card": "4111-2222-3333-4444"}),
    }
    scrubbed_obj = redactor.redact_obj(nested)
    assert scrubbed_obj["contacts"] == [REDACTED_EMAIL, REDACTED_PHONE]
    assert scrubbed_obj["meta"][0] == REDACTED_SSN
    assert scrubbed_obj["meta"][1]["card"] == REDACTED_CARD


def test_pii_redactor_cloud_dlp_and_error_fallback() -> None:
    """When USE_CLOUD_DLP=true, redactor invokes DLP client and falls back safely on error."""
    calls: list[dict[str, Any]] = []

    class FakeDlpClient:
        def deidentify_content(self, request: dict[str, Any]) -> Any:
            calls.append(request)
            text = request["item"]["value"]
            return SimpleNamespace(
                item=SimpleNamespace(
                    value=text.replace("jordan.taylor@example.com", REDACTED_EMAIL)
                )
            )

    cfg = Settings(use_cloud_dlp=True, google_cloud_project="synthetic-test-proj")
    redactor = PiiRedactor(app_settings=cfg, dlp_client=FakeDlpClient())

    out = redactor.redact_text("Reach jordan.taylor@example.com or 555-0101")
    assert len(calls) == 1
    assert out == f"Reach {REDACTED_EMAIL} or {REDACTED_PHONE}"

    class FailingDlpClient:
        def deidentify_content(self, request: dict[str, Any]) -> Any:
            raise RuntimeError("DLP unavailable")

    fallback_redactor = PiiRedactor(app_settings=cfg, dlp_client=FailingDlpClient())
    assert (
        fallback_redactor.redact_text("Email samira.patel@example.com")
        == f"Email {REDACTED_EMAIL}"
    )


def test_secret_loader_secret_manager_and_env_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SecretLoader reads Secret Manager when enabled and falls back cleanly to env."""
    monkeypatch.setenv("NOVAMART_WEBHOOK_TOKEN", "env-fallback-value")

    # 1. Local mode (USE_SECRET_MANAGER=false) reads environment variable directly
    local_cfg = Settings(use_secret_manager=False)
    local_loader = SecretLoader(app_settings=local_cfg)
    assert local_loader.get_secret("novamart-webhook-token") == "env-fallback-value"

    # 2. Cloud mode (USE_SECRET_MANAGER=true) reads Secret Manager payload
    class FakeSecretClient:
        def access_secret_version(self, request: dict[str, Any]) -> Any:
            assert (
                request["name"]
                == "projects/synthetic-test-proj/secrets/novamart-webhook-token/versions/latest"
            )
            return SimpleNamespace(payload=SimpleNamespace(data=b"sm-secret-value\n"))

    sm_cfg = Settings(
        use_secret_manager=True,
        google_cloud_project="synthetic-test-proj",
    )
    sm_loader = SecretLoader(app_settings=sm_cfg, client=FakeSecretClient())
    assert sm_loader.get_secret("novamart-webhook-token") == "sm-secret-value"

    # 3. Cloud mode gracefully falls back to env var on client error
    class BrokenSecretClient:
        def access_secret_version(self, request: dict[str, Any]) -> Any:
            raise PermissionError("Secret access denied")

    broken_loader = SecretLoader(app_settings=sm_cfg, client=BrokenSecretClient())
    assert broken_loader.get_secret("novamart-webhook-token") == "env-fallback-value"
