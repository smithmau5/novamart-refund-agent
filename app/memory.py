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

"""Asynchronous PII-scrubbed memory consolidation and `PreloadMemoryTool` wiring."""

import asyncio
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.memory import BaseMemoryService, InMemoryMemoryService
from google.adk.sessions.session import Session
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from app.observability import get_logger
from app.pii import PiiRedactor, get_pii_redactor

_memory_service: BaseMemoryService | None = None
_pending_memory_tasks: set[asyncio.Task[None]] = set()


def get_memory_service() -> BaseMemoryService:
    """Return process-wide ADK `BaseMemoryService` singleton."""
    global _memory_service
    if _memory_service is None:
        _memory_service = InMemoryMemoryService()
    return _memory_service


def set_memory_service(service: BaseMemoryService | None) -> None:
    """Override or reset the memory service (used in tests)."""
    global _memory_service
    _memory_service = service


def create_preload_memory_tool() -> PreloadMemoryTool:
    """Create a fresh `PreloadMemoryTool` instance for the root agent."""
    return PreloadMemoryTool()


def _scrub_session_for_memory(
    session: Session,
    redactor: PiiRedactor,
) -> Session:
    """Return a deep copy of `session` with all event text and state PII-scrubbed."""
    scrubbed_events = []
    for event in session.events:
        content = getattr(event, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if parts:
            clean_parts: list[types.Part] = []
            changed = False
            for part in parts:
                text = getattr(part, "text", None)
                if text is not None:
                    redacted_text = redactor.redact_text(text)
                    if redacted_text != text:
                        changed = True
                        clean_parts.append(types.Part.from_text(text=redacted_text))
                        continue
                clean_parts.append(part)
            if changed:
                new_content = types.Content(
                    role=getattr(content, "role", None),
                    parts=clean_parts,
                )
                scrubbed_events.append(
                    event.model_copy(update={"content": new_content})
                )
                continue
        scrubbed_events.append(event)

    scrubbed_state: dict[str, Any] = redactor.redact_obj(dict(session.state))
    return session.model_copy(
        update={"events": scrubbed_events, "state": scrubbed_state}
    )


async def _consolidate_session_async(
    session_snapshot: Session,
    memory_service: BaseMemoryService,
) -> None:
    """Persist PII-scrubbed session snapshot into the ADK memory service."""
    await memory_service.add_session_to_memory(session_snapshot)
    get_logger(__name__).info(
        "async_memory_consolidated",
        event_type="memory_consolidation",
        session_id=session_snapshot.id,
        event_count=len(session_snapshot.events),
    )


def _on_memory_task_done(task: asyncio.Task[None]) -> None:
    """Remove completed task from registry and log any background failure."""
    _pending_memory_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        get_logger(__name__).error(
            "async_memory_consolidation_failed",
            event_type="memory_consolidation_error",
            error_type=type(exc).__name__,
            error_message=str(exc),
        )


def schedule_memory_consolidation_callback(
    callback_context: CallbackContext,
) -> types.Content | None:
    """Non-blocking `after_agent_callback` that scrubs PII and schedules memory save."""
    inv_ctx = getattr(callback_context, "_invocation_context", None)
    session = getattr(inv_ctx, "session", None)
    if not isinstance(session, Session):
        return None

    memory_service = getattr(inv_ctx, "memory_service", None) or get_memory_service()
    scrubbed_snapshot = _scrub_session_for_memory(session, get_pii_redactor())

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    task = loop.create_task(
        _consolidate_session_async(scrubbed_snapshot, memory_service),
        name=f"novamart-memory-{session.id}",
    )
    _pending_memory_tasks.add(task)
    task.add_done_callback(_on_memory_task_done)
    return None


def get_pending_memory_task_count() -> int:
    """Return number of currently tracked background memory tasks."""
    return len(_pending_memory_tasks)


async def flush_pending_memory_tasks() -> None:
    """Await all in-flight background memory consolidation tasks."""
    if not _pending_memory_tasks:
        return
    await asyncio.gather(*list(_pending_memory_tasks), return_exceptions=True)
