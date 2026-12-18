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

"""Multi-agent hierarchy and `App` configuration for NovaMart Order & Refund Concierge."""

from google.adk.agents import Agent, SequentialAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps import App
from google.adk.apps.app import EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.genai import types

from app.config import Settings, get_settings
from app.memory import (
    create_preload_memory_tool,
    schedule_memory_consolidation_callback,
)
from app.observability import configure_logging, setup_telemetry
from app.plugins import ObservabilityAndPolicyPlugin
from app.prompts import (
    ACTION_EXECUTOR_INSTRUCTION,
    COORDINATOR_INSTRUCTION,
    POLICY_ANALYST_INSTRUCTION,
)
from app.schemas import RefundEligibilityDecision
from app.storage import get_catalog_store
from app.tools import (
    create_replacement_shipment,
    issue_customer_refund_tool,
    lookup_synthetic_order_by_id,
    search_return_policy_rules,
)


def _retry_options() -> types.HttpRetryOptions:
    """Standard transient error retry configuration for Gemini requests."""
    return types.HttpRetryOptions(attempts=3)


def create_policy_analyst_agent(app_settings: Settings | None = None) -> Agent:
    """Build `PolicyAnalystAgent` (Pro model, strict `output_schema`, zero tools)."""
    cfg = app_settings or get_settings()
    return Agent(
        name="policy_analyst_agent",
        model=Gemini(model=cfg.reasoning_model, retry_options=_retry_options()),
        description=(
            "Evaluates NovaMart return and warranty policies against verified "
            "order facts and outputs a structured RefundEligibilityDecision."
        ),
        instruction=POLICY_ANALYST_INSTRUCTION,
        output_schema=RefundEligibilityDecision,
        output_key="eligibility_decision",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


def create_action_executor_agent(app_settings: Settings | None = None) -> Agent:
    """Build `ActionExecutorAgent` (Flash model, HITL refund + replacement tools)."""
    cfg = app_settings or get_settings()
    return Agent(
        name="action_executor_agent",
        model=Gemini(model=cfg.fast_model, retry_options=_retry_options()),
        description=(
            "Executes policy-approved customer refunds (with manager HITL gating "
            "above $50.00) or synthetic replacement shipments."
        ),
        instruction=ACTION_EXECUTOR_INSTRUCTION,
        tools=[issue_customer_refund_tool, create_replacement_shipment],
    )


def create_refund_resolution_pipeline(
    app_settings: Settings | None = None,
) -> SequentialAgent:
    """Build `RefundResolutionPipeline` (`SequentialAgent` chaining analyst -> executor)."""
    cfg = app_settings or get_settings()
    return SequentialAgent(
        name="refund_resolution_pipeline",
        description=(
            "Delegate here ONLY after looking up a valid order when the customer "
            "requests a refund or replacement. Evaluates policy eligibility first "
            "and then executes the approved refund or replacement."
        ),
        sub_agents=[
            create_policy_analyst_agent(cfg),
            create_action_executor_agent(cfg),
        ],
    )


def create_coordinator_agent(app_settings: Settings | None = None) -> Agent:
    """Build root `CoordinatorAgent` (Flash model, lookup/policy/memory tools)."""
    cfg = app_settings or get_settings()
    return Agent(
        # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml
        name=cfg.root_agent_name,
        model=Gemini(model=cfg.fast_model, retry_options=_retry_options()),
        description=(
            "NovaMart Order & Refund Concierge root coordinator handling synthetic "
            "order lookups, return policy FAQs, and refund/replacement workflows."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[
            lookup_synthetic_order_by_id,
            search_return_policy_rules,
            create_preload_memory_tool(),
        ],
        sub_agents=[create_refund_resolution_pipeline(cfg)],
        after_agent_callback=schedule_memory_consolidation_callback,
    )


def create_app(
    app_settings: Settings | None = None,
    *,
    root: Agent | None = None,
) -> App:
    """Build the ADK `App` with guardrails, compaction, and context caching."""
    cfg = app_settings or get_settings()
    configure_logging(cfg)
    setup_telemetry(cfg)
    get_catalog_store()

    active_root = root or create_coordinator_agent(cfg)
    return App(
        name=cfg.app_name,
        root_agent=active_root,
        plugins=[ObservabilityAndPolicyPlugin(app_settings=cfg)],
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=12,
            overlap_size=3,
            summarizer=LlmEventSummarizer(
                llm=Gemini(model=cfg.fast_model, retry_options=_retry_options())
            ),
        ),
        context_cache_config=ContextCacheConfig(
            min_tokens=2048,
            ttl_seconds=1800,
            cache_intervals=10,
        ),
    )


root_agent = create_coordinator_agent()
app = create_app(root=root_agent)
