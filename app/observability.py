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

"""Structured JSON logging (`structlog`) with PII scrubbing and OpenTelemetry tracing."""

import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from app.config import Settings, get_settings
from app.pii import PiiRedactor, get_pii_redactor

_configured_logging = False
_tracer_provider: TracerProvider | None = None
_in_memory_exporter: InMemorySpanExporter | None = None
_recent_log_events: list[dict[str, Any]] = []
_MAX_RECENT_LOGS = 500


def pii_scrubbing_processor(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
    *,
    redactor: PiiRedactor | None = None,
) -> MutableMapping[str, Any]:
    """Mandatory `structlog` processor that scrubs PII before emission."""
    active_redactor = redactor or get_pii_redactor()
    scrubbed = active_redactor.redact_obj(dict(event_dict))
    _recent_log_events.append(dict(scrubbed))
    if len(_recent_log_events) > _MAX_RECENT_LOGS:
        del _recent_log_events[0 : len(_recent_log_events) - _MAX_RECENT_LOGS]
    return scrubbed


def get_recent_log_events() -> list[dict[str, Any]]:
    """Return a copy of scrubbed structured log dictionaries for diagnostics/tests."""
    return list(_recent_log_events)


def clear_recent_log_events() -> None:
    """Clear the in-memory scrubbed log buffer."""
    _recent_log_events.clear()


def configure_logging(app_settings: Settings | None = None) -> None:
    """Configure `structlog` to render PII-scrubbed JSON log lines."""
    global _configured_logging
    cfg = app_settings or get_settings()
    level = getattr(logging, cfg.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=level,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            pii_scrubbing_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=False,
    )
    _configured_logging = True


def get_logger(name: str = "novamart_refund_agent") -> structlog.stdlib.BoundLogger:
    """Return a PII-scrubbing structured logger."""
    if not _configured_logging:
        configure_logging()
    logger: Any = structlog.get_logger(logger_name=name)
    return logger


def setup_telemetry(
    app_settings: Settings | None = None,
    *,
    force_reinit: bool = False,
) -> TracerProvider:
    """Initialize OpenTelemetry `TracerProvider` with Cloud Trace or local exporters."""
    global _tracer_provider, _in_memory_exporter
    if _tracer_provider is not None and not force_reinit:
        return _tracer_provider

    cfg = app_settings or get_settings()
    resource = Resource.create(
        {
            "service.name": "novamart-refund-agent",
            "service.namespace": "novamart",
        }
    )
    provider = TracerProvider(resource=resource)

    _in_memory_exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(_in_memory_exporter))

    if cfg.otel_console_export:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    if (
        cfg.use_cloud_trace
        and cfg.google_cloud_project
        and cfg.google_cloud_project != "your-gcp-project-id"
    ):
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            cloud_exporter: Any = CloudTraceSpanExporter(
                project_id=cfg.google_cloud_project
            )
            provider.add_span_processor(BatchSpanProcessor(cloud_exporter))
        except Exception as exc:
            get_logger(__name__).warning(
                "cloud_trace_exporter_init_failed",
                error_type=type(exc).__name__,
            )

    current_provider = trace.get_tracer_provider()
    # Set global TracerProvider once if not already overridden by the host server
    if not isinstance(current_provider, TracerProvider):
        trace.set_tracer_provider(provider)

    _tracer_provider = provider
    return provider


def get_tracer(name: str = "novamart.agent") -> trace.Tracer:
    """Return an OpenTelemetry tracer backed by our configured provider."""
    provider = setup_telemetry()
    return provider.get_tracer(name)


def get_in_memory_span_exporter() -> InMemorySpanExporter:
    """Return the local `InMemorySpanExporter` for inspection and testing."""
    if _in_memory_exporter is None:
        setup_telemetry()
    assert _in_memory_exporter is not None
    return _in_memory_exporter
