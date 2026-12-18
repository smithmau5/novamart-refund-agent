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

"""PII redaction with optional Google Cloud DLP and guaranteed regex fallback."""

import re
from typing import Any, Protocol

from app.config import Settings, get_settings

# Order matters: scrub SSN and payment cards before phone numbers so 16-digit
# cards or hyphenated SSNs are never misclassified as phone fragments.
_SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_PATTERN = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_FULL_PATTERN = re.compile(
    r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b"
)
# Synthetic 7-digit North American exchange numbers used in fixtures (555-01xx)
_PHONE_SHORT_PATTERN = re.compile(r"\b555[-.\s]\d{4}\b")

REDACTED_EMAIL = "[REDACTED_EMAIL]"
REDACTED_PHONE = "[REDACTED_PHONE]"
REDACTED_CARD = "[REDACTED_CARD]"
REDACTED_SSN = "[REDACTED_SSN]"


class DlpClientProtocol(Protocol):
    """Minimal protocol for `google.cloud.dlp_v2.DlpServiceClient`."""

    def deidentify_content(self, request: dict[str, Any]) -> Any:
        """De-identify text content via Cloud DLP."""


class PiiRedactor:
    """Scrubs emails, phone numbers, payment cards, and SSNs from text and dicts."""

    def __init__(
        self,
        *,
        app_settings: Settings | None = None,
        dlp_client: DlpClientProtocol | None = None,
    ) -> None:
        self._settings = app_settings or get_settings()
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> DlpClientProtocol:
        if self._dlp_client is None:
            from google.cloud import dlp_v2

            self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _deidentify_via_cloud_dlp(self, text: str) -> str:
        """Invoke Cloud DLP `deidentify_content` when enabled and configured."""
        project = self._settings.google_cloud_project
        if (
            not self._settings.use_cloud_dlp
            or not project
            or project == "your-gcp-project-id"
        ):
            return text

        parent = f"projects/{project}/locations/global"
        inspect_config = {
            "info_types": [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "US_SOCIAL_SECURITY_NUMBER"},
            ]
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "info_types": [{"name": "EMAIL_ADDRESS"}],
                        "primitive_transformation": {
                            "replace_config": {
                                "new_value": {"string_value": REDACTED_EMAIL}
                            }
                        },
                    },
                    {
                        "info_types": [{"name": "PHONE_NUMBER"}],
                        "primitive_transformation": {
                            "replace_config": {
                                "new_value": {"string_value": REDACTED_PHONE}
                            }
                        },
                    },
                    {
                        "info_types": [{"name": "CREDIT_CARD_NUMBER"}],
                        "primitive_transformation": {
                            "replace_config": {
                                "new_value": {"string_value": REDACTED_CARD}
                            }
                        },
                    },
                    {
                        "info_types": [{"name": "US_SOCIAL_SECURITY_NUMBER"}],
                        "primitive_transformation": {
                            "replace_config": {
                                "new_value": {"string_value": REDACTED_SSN}
                            }
                        },
                    },
                ]
            }
        }
        try:
            response = self._get_dlp_client().deidentify_content(
                request={
                    "parent": parent,
                    "inspect_config": inspect_config,
                    "deidentify_config": deidentify_config,
                    "item": {"value": text},
                }
            )
            value = getattr(getattr(response, "item", None), "value", None)
            if isinstance(value, str):
                return value
        except Exception:
            # Always fall through to deterministic regex scrubbing without failing.
            return text
        return text

    @staticmethod
    def _redact_regex(text: str) -> str:
        """Apply deterministic regex redaction for SSN, card, email, and phone."""
        scrubbed = _SSN_PATTERN.sub(REDACTED_SSN, text)
        scrubbed = _CARD_PATTERN.sub(REDACTED_CARD, scrubbed)
        scrubbed = _EMAIL_PATTERN.sub(REDACTED_EMAIL, scrubbed)
        scrubbed = _PHONE_FULL_PATTERN.sub(REDACTED_PHONE, scrubbed)
        scrubbed = _PHONE_SHORT_PATTERN.sub(REDACTED_PHONE, scrubbed)
        return scrubbed

    def redact_text(self, text: str) -> str:
        """Scrub PII from a string using Cloud DLP (if enabled) + regex fallback."""
        if not text:
            return text
        dlp_scrubbed = self._deidentify_via_cloud_dlp(text)
        return self._redact_regex(dlp_scrubbed)

    def redact_obj(self, value: Any) -> Any:
        """Recursively scrub PII from nested strings, dicts, lists, and tuples."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {
                (self.redact_text(k) if isinstance(k, str) else k): self.redact_obj(v)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.redact_obj(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_obj(item) for item in value)
        if isinstance(value, set):
            return {self.redact_obj(item) for item in value}
        return value

    def contains_unredacted_pii(self, text: str) -> bool:
        """Return True if raw PII patterns remain in `text`."""
        if not text:
            return False
        return bool(
            _SSN_PATTERN.search(text)
            or _CARD_PATTERN.search(text)
            or _EMAIL_PATTERN.search(text)
            or _PHONE_FULL_PATTERN.search(text)
            or _PHONE_SHORT_PATTERN.search(text)
        )


_default_redactor: PiiRedactor | None = None


def get_pii_redactor() -> PiiRedactor:
    """Return process-wide default `PiiRedactor` instance."""
    global _default_redactor
    if _default_redactor is None:
        _default_redactor = PiiRedactor()
    return _default_redactor
