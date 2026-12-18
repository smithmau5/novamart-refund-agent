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

"""Deterministic unit tests for Pydantic v2 schemas, tools, guided errors, and HITL."""

from types import SimpleNamespace
from typing import Any, cast

import pytest
from google.adk.tools import ToolContext
from pydantic import ValidationError

from app.schemas import (
    OrderLookupInput,
    PolicySearchInput,
    RefundEligibilityDecision,
    RefundRequestInput,
    ReplacementShipmentInput,
)
from app.storage import SyntheticCatalogStore, set_catalog_store
from app.tools import (
    create_replacement_shipment,
    issue_customer_refund,
    issue_customer_refund_tool,
    lookup_synthetic_order_by_id,
    requires_manager_approval,
    search_return_policy_rules,
)


def _fake_tool_context() -> ToolContext:
    """Create a lightweight ToolContext stand-in with mutable session state."""
    inv_ctx = SimpleNamespace(
        session=SimpleNamespace(id="sess-unit-001"),
        _active_background_tools={},
        live_request_queue=None,
    )
    ctx = SimpleNamespace(
        state={},
        agent_name="test_agent",
        function_call_id="fc-unit-001",
        _invocation_context=inv_ctx,
    )
    return cast(ToolContext, ctx)


@pytest.fixture(autouse=True)
def isolated_memory_catalog() -> Any:
    """Provide a fresh in-memory seeded SQLite catalog for every test."""
    store = SyntheticCatalogStore(":memory:")
    set_catalog_store(store)
    yield store
    set_catalog_store(None)


def test_pydantic_input_and_decision_schemas() -> None:
    """Validate strict Pydantic v2 models accept valid inputs and reject bad ones."""
    valid_lookup = OrderLookupInput(order_id="ORD-1001")
    assert valid_lookup.order_id == "ORD-1001"

    with pytest.raises(ValidationError):
        OrderLookupInput(order_id="1001")

    with pytest.raises(ValidationError):
        PolicySearchInput(category="electronics", query="   ")

    with pytest.raises(ValidationError):
        RefundRequestInput(order_id="ORD-1002", refund_amount_usd=-5.0, reason="broken")

    with pytest.raises(ValidationError):
        RefundRequestInput(order_id="ORD-1002", refund_amount_usd=10.0, reason="bad")

    shipment_in = ReplacementShipmentInput(
        order_id="ORD-1005",
        item_sku="SKU-ELEC-SPKR1",
        shipping_tier="expedited",
    )
    assert shipment_in.shipping_tier == "expedited"

    decision = RefundEligibilityDecision(
        order_id="ORD-1003",
        eligible=True,
        recommended_action="refund",
        approved_amount_usd=189.0,
        requires_manager_approval=True,
        policy_citations=["POL-ELEC-30D", "POL-GEN-HITL-50"],
        rationale="Defective headphones within 30-day window; exceeds $50 limit.",
    )
    assert decision.requires_manager_approval is True


def test_lookup_order_success_redacts_pii_and_populates_state() -> None:
    """Order lookup succeeds for ORD-1003 and redacts synthetic email and phone."""
    ctx = _fake_tool_context()
    res = lookup_synthetic_order_by_id("ORD-1003", ctx)

    assert res["status"] == "success"
    order = res["data"]["order"]
    assert order["order_id"] == "ORD-1003"
    assert order["amount_usd"] == 189.00
    assert order["customer_email"] == "[REDACTED_EMAIL]"
    assert order["customer_phone"] == "[REDACTED_PHONE]"
    assert ctx.state["current_order"]["order_id"] == "ORD-1003"


def test_lookup_order_guided_errors() -> None:
    """Order lookup returns structured guided errors instead of raising exceptions."""
    ctx = _fake_tool_context()

    bad_format = lookup_synthetic_order_by_id("ORDER-12", ctx)
    assert bad_format["status"] == "error"
    assert bad_format["error_code"] == "INVALID_ORDER_FORMAT"
    assert "ORD-XXXX" in bad_format["recovery_instructions"]

    missing = lookup_synthetic_order_by_id("ORD-9999", ctx)
    assert missing["status"] == "error"
    assert missing["error_code"] == "ORDER_NOT_FOUND"
    assert "ORD-1001" in missing["recovery_instructions"]


def test_policy_search_and_category_guided_error() -> None:
    """Policy search returns clauses for valid categories and guided errors otherwise."""
    ok = search_return_policy_rules("electronics", "return window")
    assert ok["status"] == "success"
    policy_ids = {p["policy_id"] for p in ok["data"]["policies"]}
    assert "POL-ELEC-30D" in policy_ids

    invalid_cat = search_return_policy_rules("furniture", "sofa return")
    assert invalid_cat["status"] == "error"
    assert invalid_cat["error_code"] == "POLICY_CATEGORY_INVALID"
    assert "electronics" in invalid_cat["recovery_instructions"]


def test_refund_execution_and_duplicate_prevention() -> None:
    """Refund succeeds once and returns REFUND_ALREADY_ISSUED on duplicate call."""
    ctx = _fake_tool_context()

    too_high = issue_customer_refund("ORD-1002", 99.00, "Cable arrived frayed", ctx)
    assert too_high["status"] == "error"
    assert too_high["error_code"] == "REFUND_EXCEEDS_ORDER_TOTAL"

    first = issue_customer_refund("ORD-1002", 29.99, "Cable arrived frayed", ctx)
    assert first["status"] == "success"
    assert first["data"]["refund_id"].startswith("RFND-SYNTH-")
    assert first["data"]["status"] == "REFUNDED"

    duplicate = issue_customer_refund("ORD-1002", 29.99, "Cable arrived frayed", ctx)
    assert duplicate["status"] == "error"
    assert duplicate["error_code"] == "REFUND_ALREADY_ISSUED"
    assert first["data"]["refund_id"] in duplicate["recovery_instructions"]


def test_replacement_shipment_and_sku_mismatch_error() -> None:
    """Replacement shipment enforces SKU matching and returns synthetic tracking ID."""
    ctx = _fake_tool_context()

    mismatch = create_replacement_shipment(
        "ORD-1005", "SKU-WRONG-999", "expedited", ctx
    )
    assert mismatch["status"] == "error"
    assert mismatch["error_code"] == "SKU_MISMATCH"
    assert "SKU-ELEC-SPKR1" in mismatch["recovery_instructions"]

    ok = create_replacement_shipment("ORD-1005", "SKU-ELEC-SPKR1", "expedited", ctx)
    assert ok["status"] == "success"
    assert ok["data"]["tracking_id"].startswith("TRK-SYNTH-")


@pytest.mark.asyncio
async def test_hitl_manager_approval_predicate_and_function_tool() -> None:
    """HITL predicate strictly triggers above $50.00 USD and integrates with ADK."""
    assert requires_manager_approval(29.99) is False
    assert requires_manager_approval(50.00) is False
    assert requires_manager_approval(50.01) is True
    assert requires_manager_approval(189.00, order_id="ORD-1003") is True

    ctx = _fake_tool_context()
    low_confirm = await issue_customer_refund_tool.check_require_confirmation(
        {
            "order_id": "ORD-1002",
            "refund_amount_usd": 29.99,
            "reason": "Cable arrived frayed",
        },
        ctx,
    )
    high_confirm = await issue_customer_refund_tool.check_require_confirmation(
        {
            "order_id": "ORD-1003",
            "refund_amount_usd": 189.00,
            "reason": "ANC headphones defective",
        },
        ctx,
    )
    assert low_confirm is False
    assert high_confirm is True
