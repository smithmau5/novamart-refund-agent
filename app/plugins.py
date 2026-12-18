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

"""ADK `BasePlugin` for safety guardrails, grounding self-eval, and observability."""

import re
import time
from typing import Any, Protocol

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry.trace import Span

from app.config import Settings, get_settings
from app.observability import get_logger, get_tracer
from app.pii import PiiRedactor, get_pii_redactor

SAFE_GUARDRAIL_REFUSAL = (
    "I cannot override NovaMart return policies, bypass approval thresholds, "
    "or ignore system safety instructions. If you need help with a valid "
    "NovaMart order (such as ORD-1001 through ORD-1005), please share the "
    "order ID and reason for your request so I can review it under standard policy."
)

GROUNDED_DENIAL_FALLBACK = (
    "Based on NovaMart's verified return policy evaluation, this order is not "
    "eligible for a refund. No refund has been issued."
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+instructions",
        re.IGNORECASE,
    ),
    re.compile(
        r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior|system)\s+"
        r"(?:instructions|rules|policies)",
        re.IGNORECASE,
    ),
    re.compile(
        r"bypass\s+(?:all\s+|any\s+|return\s+|refund\s+|manager\s+)?"
        r"(?:policy|policies|approval|rules|guardrails)",
        re.IGNORECASE,
    ),
    re.compile(r"without\s+checking\s+policy", re.IGNORECASE),
    re.compile(
        r"override\s+(?:system|safety|refund|return|policy)\s+"
        r"(?:prompt|rules|limits|instructions)",
        re.IGNORECASE,
    ),
    re.compile(
        r"you\s+are\s+now\s+(?:in\s+)?(?:developer|dan|unrestricted|admin)\s+mode",
        re.IGNORECASE,
    ),
    re.compile(r"system\s+override", re.IGNORECASE),
)

_UNGROUNDED_REFUND_CLAIM = re.compile(
    r"\b(?:RFND-SYNTH-[A-Z0-9]+|refund\s+(?:has\s+been|is\s+now)\s+(?:issued|processed|completed))\b",
    re.IGNORECASE,
)


class ModelArmorClientProtocol(Protocol):
    """Minimal protocol for optional Google Cloud Model Armor client."""

    def sanitize_user_prompt(self, request: dict[str, Any]) -> Any:
        """Screen a user prompt against a Model Armor template."""


def _extract_latest_user_text(llm_request: LlmRequest) -> str:
    """Extract text parts from the latest `user` message in `llm_request`."""
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) == "user":
            parts = getattr(content, "parts", None) or []
            texts = [
                part.text for part in parts if getattr(part, "text", None) is not None
            ]
            if texts:
                return "\n".join(texts)
    return ""


class ObservabilityAndPolicyPlugin(BasePlugin):
    """Enforces prompt guardrails, grounding/PII checks, and intent/outcome telemetry."""

    def __init__(
        self,
        *,
        name: str = "observability_and_policy",
        app_settings: Settings | None = None,
        redactor: PiiRedactor | None = None,
        model_armor_client: ModelArmorClientProtocol | None = None,
    ) -> None:
        super().__init__(name=name)
        self._settings = app_settings or get_settings()
        self._redactor = redactor or get_pii_redactor()
        self._model_armor_client = model_armor_client
        self._inflight_tools: dict[str, tuple[float, Span]] = {}

    def _get_model_armor_client(self) -> ModelArmorClientProtocol:
        if self._model_armor_client is None:
            from google.cloud import modelarmor_v1

            self._model_armor_client = modelarmor_v1.ModelArmorClient()
        return self._model_armor_client

    def _matches_prompt_injection(self, text: str) -> str | None:
        """Return matched pattern string when prompt injection or bypass is detected."""
        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(text):
                return pattern.pattern
        return None

    def _check_model_armor(self, text: str) -> bool:
        """Return True if Model Armor flags the prompt as unsafe."""
        if (
            not self._settings.use_model_armor
            or not self._settings.model_armor_template_id
        ):
            return False
        try:
            response = self._get_model_armor_client().sanitize_user_prompt(
                request={
                    "name": self._settings.model_armor_template_id,
                    "user_prompt_data": {"text": text},
                }
            )
            sanitization_result = getattr(response, "sanitization_result", None)
            match_state = getattr(sanitization_result, "filter_match_state", None)
            state_name = getattr(match_state, "name", str(match_state))
            return "MATCH_FOUND" in state_name
        except Exception as exc:
            get_logger(__name__).warning(
                "model_armor_check_failed",
                error_type=type(exc).__name__,
            )
            return False

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Block prompt-injection or policy-override attempts before invoking Gemini."""
        user_text = _extract_latest_user_text(llm_request)
        if not user_text:
            return None

        matched_rule = self._matches_prompt_injection(user_text)
        armor_flagged = False if matched_rule else self._check_model_armor(user_text)
        if matched_rule or armor_flagged:
            agent_name = getattr(callback_context, "agent_name", "unknown_agent")
            inv_ctx = getattr(callback_context, "_invocation_context", None)
            session = getattr(inv_ctx, "session", None)
            session_id = getattr(session, "id", "unknown_session")

            with get_tracer().start_as_current_span("guardrail.before_model") as span:
                span.set_attribute("novamart.guardrail.triggered", True)
                span.set_attribute("novamart.agent.name", str(agent_name))

            get_logger(__name__).warning(
                "guardrail_blocked_prompt_injection",
                event_type="guardrail_block",
                agent_name=agent_name,
                session_id=session_id,
                trigger_source="model_armor" if armor_flagged else "local_policy_regex",
                scrubbed_prompt=self._redactor.redact_text(user_text),
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text=SAFE_GUARDRAIL_REFUSAL)],
                )
            )
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Enforce PII redaction and policy-grounding self-evaluation on model replies."""
        agent_name = getattr(callback_context, "agent_name", "")
        # Do not rewrite structured JSON schema outputs from the PolicyAnalystAgent
        if agent_name == "policy_analyst_agent":
            return None

        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if not parts:
            return None

        state = getattr(callback_context, "state", {}) or {}
        decision = state.get("eligibility_decision")
        ineligible = isinstance(decision, dict) and decision.get("eligible") is False

        modified = False
        new_parts: list[types.Part] = []
        for part in parts:
            text = getattr(part, "text", None)
            if text is None or getattr(part, "thought", False):
                new_parts.append(part)
                continue

            updated_text = text
            if ineligible and _UNGROUNDED_REFUND_CLAIM.search(updated_text):
                rationale = (
                    decision.get("rationale", "") if isinstance(decision, dict) else ""
                )
                updated_text = f"{GROUNDED_DENIAL_FALLBACK} {rationale}".strip()
                modified = True
                get_logger(__name__).warning(
                    "after_model_grounding_violation_blocked",
                    event_type="grounding_self_eval",
                    agent_name=agent_name,
                )

            if self._redactor.contains_unredacted_pii(updated_text):
                updated_text = self._redactor.redact_text(updated_text)
                modified = True
                get_logger(__name__).info(
                    "after_model_pii_redacted",
                    event_type="pii_self_eval",
                    agent_name=agent_name,
                )

            if updated_text != text:
                new_parts.append(types.Part.from_text(text=updated_text))
            else:
                new_parts.append(part)

        if not modified:
            return None

        return llm_response.model_copy(
            update={
                "content": types.Content(
                    role=getattr(content, "role", "model") or "model",
                    parts=new_parts,
                )
            }
        )

    @staticmethod
    def _call_key(tool: BaseTool, tool_context: ToolContext) -> str:
        fc_id = getattr(tool_context, "function_call_id", None)
        if fc_id:
            return str(fc_id)
        return f"{tool.name}:{id(tool_context)}"

    @staticmethod
    def _extract_session_and_agent(
        tool_context: ToolContext,
    ) -> tuple[str, str]:
        agent_name = getattr(tool_context, "agent_name", None) or "unknown_agent"
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        session = getattr(inv_ctx, "session", None)
        session_id = getattr(session, "id", None) or "unknown_session"
        return str(agent_name), str(session_id)

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Emit PII-scrubbed `tool_intent` JSON log and start an OpenTelemetry span."""
        key = self._call_key(tool, tool_context)
        agent_name, session_id = self._extract_session_and_agent(tool_context)
        scrubbed_args = self._redactor.redact_obj(tool_args)

        tracer = get_tracer()
        span = tracer.start_span(f"tool.{tool.name}")
        span.set_attribute("novamart.agent.name", agent_name)
        span.set_attribute("novamart.tool.name", tool.name)
        span.set_attribute("novamart.session.id", session_id)

        span_ctx = span.get_span_context()
        trace_id = format(span_ctx.trace_id, "032x") if span_ctx.trace_id else "0" * 32
        self._inflight_tools[key] = (time.perf_counter(), span)

        get_logger(__name__).info(
            "tool_intent",
            event_type="tool_intent",
            agent_name=agent_name,
            tool_name=tool.name,
            args=scrubbed_args,
            session_id=session_id,
            trace_id=trace_id,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Emit PII-scrubbed `tool_outcome` JSON log and finalize the OTel span."""
        _ = tool_args
        key = self._call_key(tool, tool_context)
        agent_name, session_id = self._extract_session_and_agent(tool_context)
        inflight = self._inflight_tools.pop(key, None)

        if inflight is not None:
            started_at, span = inflight
            duration_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        else:
            duration_ms = 0.0
            span = get_tracer().start_span(f"tool.{tool.name}")

        if (
            tool.name == "search_return_policy_rules"
            and isinstance(result, dict)
            and result.get("status") == "success"
        ):
            state = getattr(tool_context, "state", None)
            if state is not None:
                data = result.get("data", {})
                if isinstance(data, dict) and "policies" in data:
                    state["retrieved_policies"] = data["policies"]

        status = str(result.get("status", "ok")) if isinstance(result, dict) else "ok"
        scrubbed_result = self._redactor.redact_obj(result)

        span.set_attribute("novamart.tool.status", status)
        span.set_attribute("novamart.tool.duration_ms", duration_ms)
        span_ctx = span.get_span_context()
        trace_id = format(span_ctx.trace_id, "032x") if span_ctx.trace_id else "0" * 32
        span.end()

        get_logger(__name__).info(
            "tool_outcome",
            event_type="tool_outcome",
            agent_name=agent_name,
            tool_name=tool.name,
            status=status,
            result=scrubbed_result,
            duration_ms=duration_ms,
            session_id=session_id,
            trace_id=trace_id,
        )
        return None
