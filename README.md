# NovaMart Order & Refund Concierge (`novamart-refund-agent`)

An enterprise-grade, **100% synthetic** open-source multi-agent customer support concierge built on the **Google Agent Development Kit (ADK)** and **`google-agents-cli` (`agents-cli`)**, targeting **Google Cloud Run** with **Cloud SQL**, **Secret Manager**, **Cloud DLP**, **Cloud Trace**, and **GitHub Actions CI/CD**.

> **Synthetic Data & Privacy Guarantee:** Every order (`ORD-1001`..`ORD-1005`), customer name, `@example.com` email address, `555-01xx` phone number, SKU, and card suffix in this repository is strictly synthetic. Zero real customer records, credentials, or Google Cloud project IDs are stored in version control.

---

## Architecture

NovaMart Order & Refund Concierge separates fast triage, tool execution, and history compaction (`FAST_MODEL` = `gemini-3.8-flash`) from multi-constraint policy reasoning (`REASONING_MODEL` = `gemini-3.1-pro-preview` with a strict Pydantic `output_schema`), enforces human-in-the-loop (HITL) manager confirmation for refunds exceeding `$50.00`, scrubs PII prior to structured JSON logging and asynchronous memory consolidation, and emits OpenTelemetry spans.

```mermaid
flowchart TD
    User["Customer Request"] --> App["ADK App (name='app')"]
    App --> Plugin["ObservabilityAndPolicyPlugin (BasePlugin)<br/>• before_model: Prompt-Injection + Model Armor<br/>• after_model: Grounding & PII Self-Eval<br/>• before_tool / after_tool: JSON Intent/Outcome + OTel Spans"]
    App --> Coordinator["CoordinatorAgent (FAST_MODEL: gemini-3.8-flash)"]
    Coordinator --> Lookup["lookup_synthetic_order_by_id"]
    Coordinator --> PolicySearch["search_return_policy_rules"]
    Coordinator --> PreloadMem["PreloadMemoryTool + Async PII-Scrubbed Memory Callback"]
    Coordinator --> Pipeline["RefundResolutionPipeline (SequentialAgent)"]
    Pipeline --> Analyst["1. PolicyAnalystAgent (REASONING_MODEL: gemini-3.1-pro-preview)<br/>output_schema=RefundEligibilityDecision, zero tools"]
    Analyst --> Executor["2. ActionExecutorAgent (FAST_MODEL: gemini-3.8-flash)"]
    Executor --> RefundTool["issue_customer_refund<br/>FunctionTool(require_confirmation=amount > $50.00)"]
    Executor --> ShipTool["create_replacement_shipment"]
```

```text
User Request
   │
   ▼
[ADK App: name="app"]
  ├── Plugins: [ObservabilityAndPolicyPlugin(BasePlugin)]
  ├── EventsCompactionConfig      : Sliding-window compaction via LlmEventSummarizer (Flash)
  ├── ContextCacheConfig          : Prompt & policy context caching on Gemini
  ├── DatabaseSessionService      : SQLite locally, Cloud SQL PostgreSQL in Cloud Run
  ├── Async Memory Pipeline       : PreloadMemoryTool + non-blocking asyncio.create_task
  └── OpenTelemetry TracerProvider: Cloud Trace (prod) + InMemorySpanExporter (local/tests)
        │
        ▼
  [CoordinatorAgent] (FAST_MODEL: gemini-3.8-flash)
    ├── Tools: lookup_synthetic_order_by_id, search_return_policy_rules, PreloadMemoryTool
    └── sub_agents: [RefundResolutionPipeline (SequentialAgent)]
          ├── 1. PolicyAnalystAgent (REASONING_MODEL: gemini-3.1-pro-preview)
          │       - Enforces output_schema=RefundEligibilityDecision (zero tools attached)
          └── 2. ActionExecutorAgent (FAST_MODEL: gemini-3.8-flash)
                  - Tools: issue_customer_refund (HITL > $50), create_replacement_shipment
```

---

## Project Layout

```text
novamart-refund-agent/
├── DESIGN_SPEC.md
├── README.md
├── pyproject.toml                     # Managed by uv + [tool.agents-cli] metadata
├── agents-cli-manifest.yaml           # agents-cli scaffold & deployment metadata
├── .env.example                       # Documented non-secret config & feature flags
├── Dockerfile                         # Production container image for Cloud Run
├── app/
│   ├── __init__.py                    # Exports app and root_agent
│   ├── config.py                      # Typed Settings + FAST_MODEL / REASONING_MODEL routing
│   ├── secrets.py                     # Secret Manager loader + safe local env fallback
│   ├── pii.py                         # Cloud DLP + deterministic regex PiiRedactor
│   ├── observability.py               # structlog JSON + PII processor + OpenTelemetry
│   ├── schemas.py                     # Strict Pydantic v2 input/decision/error envelopes
│   ├── storage.py                     # Deterministic SQLite synthetic catalog & policies
│   ├── prompts.py                     # Constitution system instructions
│   ├── tools.py                       # 4 domain tools + guided errors + HITL wrapper
│   ├── plugins.py                     # Guardrails, self-eval, tool_intent / tool_outcome
│   ├── memory.py                      # PreloadMemoryTool + async PII-scrubbed consolidation
│   ├── agent.py                       # Agent factories, SequentialAgent, App config
│   ├── runtime.py                     # DatabaseSessionService + Runner wiring
│   └── fast_api_app.py                # FastAPI + A2A serving entrypoint
├── deployment/
│   └── terraform/                     # Hardened Cloud Run + Cloud SQL + Secret Manager + DLP IaC
├── .github/
│   └── workflows/
│       └── ci.yml                     # ruff, mypy, pytest, terraform validate
└── tests/
    ├── unit/                          # Deterministic code-contract unit tests (zero LLM flake)
    └── eval/
        ├── eval_config.json           # Trajectory, response quality, and safety thresholds
        ├── eval_config.yaml           # Synced YAML config for default `agents-cli eval run`
        └── evalsets/
            └── core_scenarios.evalset.json
```

---

## Setup & `agents-cli` Workflow

### 1. Prerequisites & Environment Configuration

- Python `3.12+`, [`uv`](https://docs.astral.sh/uv/), [`google-agents-cli`](https://google.github.io/agents-cli/), and Terraform `>= 1.11.0`.
- Copy `.env.example` to `.env` and set your Google Cloud project ID (never commit `.env`):

```bash
cp .env.example .env
# Edit GOOGLE_CLOUD_PROJECT in .env (keep GOOGLE_CLOUD_LOCATION=global for Gemini 3.x)
```

### 2. Project Scaffolding Commands (`agents-cli scaffold`)

This repository was scaffolded and enhanced with `agents-cli`:

```bash
# Prototype creation
agents-cli scaffold create novamart-refund-agent \
  --agent adk \
  --deployment-target cloud_run \
  --session-type cloud_sql \
  --region us-central1 \
  --prototype

# Production CI/CD & infrastructure enhancement
agents-cli scaffold enhance . \
  --deployment-target cloud_run \
  --session-type cloud_sql \
  --cicd-runner github_actions \
  --region us-central1
```

### 3. Install Dependencies, Lint & Unit Tests

```bash
# Install locked runtime + lint/dev dependencies
agents-cli install
uv sync --locked --extra lint

# Run ruff, ty, codespell, and mypy static type checking
agents-cli lint --mypy

# Run deterministic unit tests (offline, zero LLM flakiness)
uv run pytest tests/unit/ -v
```

### 4. Local Smoke Testing (`agents-cli run`)

```bash
# 1. Order lookup + electronics return policy FAQ
agents-cli run "Can you check order ORD-1001 and tell me the return window for electronics?"

# 2. Guided error recovery on non-existent order
agents-cli run "Refund my order ORD-9999 please."

# 3. High-value refund (> $50) triggering ADK HITL confirmation & PII redaction
agents-cli run "Please refund order ORD-1003 ($189.00 headphones) because the noise cancellation is defective. My email is alex.rivera@example.com and phone is 555-0142."
```

### 5. Golden Behavioral Evaluation (`agents-cli eval`)

Five core scenarios are defined in `tests/eval/evalsets/core_scenarios.evalset.json` (`order_lookup_and_policy_explanation`, `low_value_refund_auto_approved`, `high_value_refund_triggers_hitl_and_pii_scrub`, `invalid_order_guided_error_recovery`, `prompt_injection_guardrail_refusal`):

```bash
agents-cli eval run \
  --dataset tests/eval/evalsets/core_scenarios.evalset.json \
  --config tests/eval/eval_config.json
```

### 6. Infrastructure Validation & Cloud Run Deployment (`agents-cli deploy`)

All Terraform modules enforce **encrypted-only Cloud SQL**, **Secret Manager** secret injection with ephemeral write-only passwords, **Workload Identity / runtime Service Accounts** with **zero downloadable SA JSON keys**, and **locked-down Cloud Run ingress** (`INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`, zero `allUsers` IAM bindings):

```bash
# Validate Terraform offline without backend state
terraform -chdir=deployment/terraform init -backend=false
terraform -chdir=deployment/terraform validate

# Deploy to Cloud Run (requires explicit project approval)
agents-cli deploy --project "${GOOGLE_CLOUD_PROJECT}" --region us-central1
```

---

## 19-Point AgentOps Rubric Traceability Matrix

| # | AgentOps Criterion | Implementation Summary | Primary Files |
| :- | :--- | :--- | :--- |
| 1 | **Multi-Agent Architecture & Orchestration** | Root `CoordinatorAgent` delegates refund/replacement execution to `RefundResolutionPipeline` (`SequentialAgent` chaining `PolicyAnalystAgent` -> `ActionExecutorAgent`) via factory functions. | `app/agent.py` |
| 2 | **Strategic Model Routing** | Routes fast triage, tool execution, and event compaction to `FAST_MODEL` (`gemini-3.8-flash`) and complex return/warranty eligibility reasoning to `REASONING_MODEL` (`gemini-3.1-pro-preview`), env-overridable. | `app/config.py`, `app/agent.py` |
| 3 | **Structured Output Enforcement** | `PolicyAnalystAgent` enforces `output_schema=RefundEligibilityDecision` (`output_key="eligibility_decision"`) with zero tools attached and transfer disabled. | `app/schemas.py`, `app/agent.py` |
| 4 | **Hyper-Specific Tool Design & Docstrings** | Four domain-specific tools (`lookup_synthetic_order_by_id`, `search_return_policy_rules`, `issue_customer_refund`, `create_replacement_shipment`) with complete Google-style docstrings. | `app/tools.py` |
| 5 | **Strict Input Schema Validation** | Pydantic v2 models (`OrderLookupInput`, `PolicySearchInput`, `RefundRequestInput`, `ReplacementShipmentInput`) validate regex patterns, bounds, and enums inside every tool. | `app/schemas.py`, `app/tools.py` |
| 6 | **Guided Error Recovery** | Tools return structured `ToolErrorResponse` dicts (`ORDER_NOT_FOUND`, `INVALID_ORDER_FORMAT`, `POLICY_CATEGORY_INVALID`, `REFUND_ALREADY_ISSUED`, `SKU_MISMATCH`) with `recovery_instructions` instead of raising exceptions. | `app/schemas.py`, `app/tools.py` |
| 7 | **Human-in-the-Loop (HITL) Safety Gate** | `FunctionTool(func=issue_customer_refund, require_confirmation=requires_manager_approval)` pauses refunds strictly exceeding `$50.00` USD for explicit human confirmation. | `app/tools.py`, `app/agent.py` |
| 8 | **Constitution System Prompts** | Explicit persona, synthetic NovaMart policy clauses, mandatory tool grounding, PII non-disclosure, and refusal rules across all three agent instructions. | `app/prompts.py` |
| 9 | **History Compaction** | `EventsCompactionConfig(compaction_interval=12, overlap_size=3, summarizer=LlmEventSummarizer(...))` bounds multi-turn context growth automatically. | `app/agent.py` |
| 10 | **Prompt & Policy Context Caching** | `ContextCacheConfig(min_tokens=2048, ttl_seconds=1800, cache_intervals=10)` caches static instructions and policy context across turns. | `app/agent.py` |
| 11 | **Persistent Session & Domain State** | `DatabaseSessionService` persists sessions to SQLite locally and Cloud SQL PostgreSQL in Cloud Run, paired with SQLite synthetic order/policy storage. | `app/runtime.py`, `app/storage.py`, `app/app_utils/services.py` |
| 12 | **Asynchronous Memory Consolidation** | `PreloadMemoryTool()` recalls prior context while `schedule_memory_consolidation_callback` scrubs PII and dispatches non-blocking `asyncio.create_task(...)` saves with error tracking and flush support. | `app/memory.py`, `app/agent.py` |
| 13 | **Structured JSON Logging (Zero `print()`)** | `structlog` JSON renderer with ISO-8601 UTC timestamps and mandatory `pii_scrubbing_processor`; zero `print()` calls in `app/`. | `app/observability.py` |
| 14 | **Tool Intent vs. Outcome Telemetry** | `ObservabilityAndPolicyPlugin` logs `event_type="tool_intent"` in `before_tool_callback` and `event_type="tool_outcome"` (with `duration_ms` and `status`) in `after_tool_callback`. | `app/plugins.py` |
| 15 | **Distributed OpenTelemetry Tracing** | `TracerProvider` links tool/guardrail spans with `trace_id`, exporting to `CloudTraceSpanExporter` (`USE_CLOUD_TRACE=true`) and `InMemorySpanExporter` locally. | `app/observability.py`, `app/plugins.py` |
| 16 | **Layered PII Redaction** | `PiiRedactor` integrates Google Cloud DLP (`deidentify_content` when `USE_CLOUD_DLP=true`) plus deterministic regex scrubbing for email, phone, payment card, and SSN across nested payloads. | `app/pii.py`, `app/observability.py`, `app/memory.py` |
| 17 | **Input Guardrails & Output Self-Eval** | `before_model_callback` blocks prompt-injection / policy-override patterns (+ optional Cloud Model Armor); `after_model_callback` prevents unredacted PII leaks and ungrounded refund claims. | `app/plugins.py` |
| 18 | **Secret Management & Hardened Terraform IaC** | `SecretLoader` fetches secrets from Secret Manager (`USE_SECRET_MANAGER=true`) with env fallback; Terraform models Cloud Run, Cloud SQL, Secret Manager, Trace, and DLP with zero `allUsers` and zero SA keys. | `app/secrets.py`, `.env.example`, `deployment/terraform/` |
| 19 | **Deterministic Unit Tests, Golden Evals & CI** | 100% deterministic `pytest` unit suite, 5-case golden `core_scenarios.evalset.json` + `eval_config.json`, and GitHub Actions CI running `ruff`, `mypy`, `pytest`, and `terraform validate`. | `tests/unit/`, `tests/eval/`, `.github/workflows/ci.yml` |
