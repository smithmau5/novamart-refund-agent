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

"""NovaMart tools with Pydantic v2 validation, guided errors, and HITL gating."""

from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from app.config import get_settings
from app.pii import get_pii_redactor
from app.schemas import (
    OrderLookupInput,
    PolicySearchInput,
    RefundRequestInput,
    ReplacementShipmentInput,
    ToolErrorResponse,
    ToolSuccessResponse,
)
from app.storage import get_catalog_store

VALID_POLICY_CATEGORIES: tuple[str, ...] = (
    "electronics",
    "accessories",
    "apparel",
    "general",
)


def requires_manager_approval(refund_amount_usd: float, **kwargs: Any) -> bool:
    """Return True when a refund exceeds the configured auto-approval threshold.

    Args:
        refund_amount_usd: Proposed USD refund amount.
        **kwargs: Additional tool invocation arguments ignored by the predicate.

    Returns:
        True when `refund_amount_usd` strictly exceeds `hitl_refund_threshold_usd`
        (50.00 USD by default), pausing execution for human confirmation.
    """
    _ = kwargs
    threshold = get_settings().hitl_refund_threshold_usd
    return float(refund_amount_usd) > threshold


def lookup_synthetic_order_by_id(
    order_id: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Look up a synthetic NovaMart customer order by its `ORD-XXXX` identifier.

    Use this tool first whenever a customer asks about an order's status, item
    details, delivery age, or requests a refund or replacement.

    Args:
        order_id: Synthetic NovaMart order ID formatted as `ORD-XXXX`
            (for example, `ORD-1001`).

    Returns:
        A JSON-serializable dictionary with keys:
        - `status`: `"success"` or `"error"`.
        - `message`: Human-readable summary of the lookup result.
        - `data`: On success, contains `order` with PII-redacted order fields
          (`order_id`, `customer_name`, `item_sku`, `item_name`, `category`,
          `amount_usd`, `status`, `days_since_delivery`, `refund_issued`).
        - `error_code` and `recovery_instructions`: Present when `status` is
          `"error"` (`INVALID_ORDER_FORMAT` or `ORDER_NOT_FOUND`).
    """
    try:
        validated = OrderLookupInput(order_id=order_id)
    except ValidationError:
        return ToolErrorResponse(
            error_code="INVALID_ORDER_FORMAT",
            message=(
                f"Order ID '{order_id}' does not match the required ORD-XXXX format."
            ),
            recovery_instructions=(
                "Ask the customer for a valid 4-digit NovaMart order ID formatted "
                "as ORD-XXXX (synthetic fixtures: ORD-1001 through ORD-1005)."
            ),
            details={"provided_order_id": order_id},
        ).model_dump()

    order = get_catalog_store().get_order(validated.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=(
                f"Order '{validated.order_id}' was not found in the NovaMart catalog."
            ),
            recovery_instructions=(
                "Do not fabricate order details or issue a refund. Ask the customer "
                "to double-check the ORD-XXXX order number (available synthetic "
                "orders are ORD-1001 through ORD-1005)."
            ),
            details={"order_id": validated.order_id},
        ).model_dump()

    sanitized_order: dict[str, Any] = get_pii_redactor().redact_obj(order)
    tool_context.state["current_order"] = sanitized_order
    return ToolSuccessResponse(
        message=f"Found synthetic order {validated.order_id}.",
        data={"order": sanitized_order},
    ).model_dump()


def search_return_policy_rules(category: str, query: str) -> dict[str, Any]:
    """Search NovaMart return, warranty, and refund policy clauses by category.

    Use this tool to retrieve official policy clause IDs, return window limits,
    and manager approval rules before answering policy questions or evaluating
    refund eligibility.

    Args:
        category: Product category to search. Must be one of `"electronics"`,
            `"accessories"`, `"apparel"`, or `"general"`.
        query: Non-empty search keywords describing the policy topic (for
            example, `"return window"`, `"frayed cable"`, or `"refund limit"`).

    Returns:
        A JSON-serializable dictionary with keys:
        - `status`: `"success"` or `"error"`.
        - `message`: Summary of matched policy clauses.
        - `data`: On success, contains `category` and `policies` (list of clauses
          with `policy_id`, `title`, `return_window_days`, and `summary`).
        - `error_code` and `recovery_instructions`: Present when `status` is
          `"error"` (`POLICY_CATEGORY_INVALID` or `INVALID_POLICY_QUERY`).
    """
    normalized_category = category.strip().lower()
    if normalized_category not in VALID_POLICY_CATEGORIES:
        return ToolErrorResponse(
            error_code="POLICY_CATEGORY_INVALID",
            message=f"Unsupported policy category '{category}'.",
            recovery_instructions=(
                "Retry `search_return_policy_rules` using one of the supported "
                "categories: 'electronics', 'accessories', 'apparel', or 'general'."
            ),
            details={"valid_categories": list(VALID_POLICY_CATEGORIES)},
        ).model_dump()

    try:
        validated = PolicySearchInput(
            category=normalized_category,  # type: ignore[arg-type]
            query=query,
        )
    except ValidationError:
        return ToolErrorResponse(
            error_code="INVALID_POLICY_QUERY",
            message="Policy search query must be a non-empty string.",
            recovery_instructions=(
                "Retry `search_return_policy_rules` with descriptive keywords "
                "such as 'return window' or 'defective refund'."
            ),
        ).model_dump()

    policies = get_catalog_store().search_policies(validated.category, validated.query)
    return ToolSuccessResponse(
        message=(
            f"Retrieved {len(policies)} policy clause(s) for '{validated.category}'."
        ),
        data={"category": validated.category, "policies": policies},
    ).model_dump()


def issue_customer_refund(
    order_id: str,
    refund_amount_usd: float,
    reason: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Issue a synthetic customer refund for an eligible NovaMart order.

    Refunds up to $50.00 USD execute automatically; refunds strictly above
    $50.00 USD require explicit human manager confirmation via ADK HITL gating.

    Args:
        order_id: Verified NovaMart order ID formatted as `ORD-XXXX`.
        refund_amount_usd: Positive USD amount to refund (must not exceed the
            original order total).
        reason: Concise explanation for the refund (at least 5 characters).

    Returns:
        A JSON-serializable dictionary with keys:
        - `status`: `"success"` or `"error"`.
        - `message`: Confirmation message or error summary.
        - `data`: On success, contains `refund_id`, `order_id`,
          `refunded_amount_usd`, and `status` (`"REFUNDED"`).
        - `error_code` and `recovery_instructions`: Present when `status` is
          `"error"` (`INVALID_ORDER_FORMAT`, `INVALID_REFUND_REQUEST`,
          `ORDER_NOT_FOUND`, `REFUND_ALREADY_ISSUED`, or
          `REFUND_EXCEEDS_ORDER_TOTAL`).
    """
    try:
        OrderLookupInput(order_id=order_id)
    except ValidationError:
        return ToolErrorResponse(
            error_code="INVALID_ORDER_FORMAT",
            message=f"Order ID '{order_id}' must match ORD-XXXX.",
            recovery_instructions=(
                "Verify the order ID format (ORD-XXXX) before issuing a refund."
            ),
        ).model_dump()

    try:
        validated = RefundRequestInput(
            order_id=order_id,
            refund_amount_usd=refund_amount_usd,
            reason=reason,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_REFUND_REQUEST",
            message="Refund request parameters failed validation.",
            recovery_instructions=(
                "Ensure `refund_amount_usd` is greater than 0 and `reason` is at "
                "least 5 characters long."
            ),
            details={"validation_errors": str(exc)},
        ).model_dump()

    store = get_catalog_store()
    order = store.get_order(validated.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Order '{validated.order_id}' does not exist.",
            recovery_instructions=(
                "Call `lookup_synthetic_order_by_id` first and confirm a valid "
                "ORD-XXXX identifier with the customer."
            ),
        ).model_dump()

    if bool(order["refund_issued"]) or order["status"] == "REFUNDED":
        return ToolErrorResponse(
            error_code="REFUND_ALREADY_ISSUED",
            message=f"Order '{validated.order_id}' has already been refunded.",
            recovery_instructions=(
                "Do not submit another refund. Inform the customer that refund "
                f"'{order.get('refund_id') or 'existing'}' was already processed."
            ),
            details={
                "order_id": validated.order_id,
                "refund_id": order.get("refund_id"),
            },
        ).model_dump()

    order_total = float(order["amount_usd"])
    if validated.refund_amount_usd > order_total + 0.009:
        return ToolErrorResponse(
            error_code="REFUND_EXCEEDS_ORDER_TOTAL",
            message=(
                f"Requested refund (${validated.refund_amount_usd:.2f}) exceeds "
                f"order total (${order_total:.2f})."
            ),
            recovery_instructions=(
                f"Cap `refund_amount_usd` at or below ${order_total:.2f}."
            ),
            details={"max_refundable_usd": order_total},
        ).model_dump()

    clean_reason = get_pii_redactor().redact_text(validated.reason)
    receipt = store.record_refund(
        validated.order_id, validated.refund_amount_usd, clean_reason
    )
    tool_context.state["last_refund"] = receipt
    updated_order = store.get_order(validated.order_id)
    if updated_order is not None:
        tool_context.state["current_order"] = get_pii_redactor().redact_obj(
            updated_order
        )

    return ToolSuccessResponse(
        message=(
            f"Issued refund {receipt['refund_id']} of "
            f"${receipt['refunded_amount_usd']:.2f} for {validated.order_id}."
        ),
        data=receipt,
    ).model_dump()


def create_replacement_shipment(
    order_id: str,
    item_sku: str,
    shipping_tier: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Create a synthetic replacement shipment for an eligible delivered order.

    Use this tool when `policy_analyst_agent` recommends a `"replacement"`
    (such as defective electronics under the 31-to-90-day warranty).

    Args:
        order_id: Verified NovaMart order ID formatted as `ORD-XXXX`.
        item_sku: Exact SKU from the original order (for example,
            `SKU-ELEC-SPKR1`).
        shipping_tier: Fulfillment speed, either `"standard"` or `"expedited"`.

    Returns:
        A JSON-serializable dictionary with keys:
        - `status`: `"success"` or `"error"`.
        - `message`: Fulfillment confirmation or error summary.
        - `data`: On success, contains `tracking_id` (`TRK-SYNTH-...`),
          `order_id`, `item_sku`, `shipping_tier`, and `estimated_delivery`.
        - `error_code` and `recovery_instructions`: Present when `status` is
          `"error"` (`INVALID_REPLACEMENT_REQUEST`, `ORDER_NOT_FOUND`,
          `ORDER_NOT_ELIGIBLE`, or `SKU_MISMATCH`).
    """
    normalized_tier = shipping_tier.strip().lower()
    try:
        validated = ReplacementShipmentInput(
            order_id=order_id,
            item_sku=item_sku,
            shipping_tier=normalized_tier,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_REPLACEMENT_REQUEST",
            message="Replacement shipment parameters failed validation.",
            recovery_instructions=(
                "Provide a valid `ORD-XXXX` order_id, non-empty `item_sku`, and "
                "`shipping_tier` set to 'standard' or 'expedited'."
            ),
            details={"validation_errors": str(exc)},
        ).model_dump()

    store = get_catalog_store()
    order = store.get_order(validated.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Order '{validated.order_id}' was not found.",
            recovery_instructions=(
                "Verify the order ID with `lookup_synthetic_order_by_id` before "
                "creating a replacement shipment."
            ),
        ).model_dump()

    if bool(order["refund_issued"]) or order["status"] != "DELIVERED":
        return ToolErrorResponse(
            error_code="ORDER_NOT_ELIGIBLE",
            message=(
                f"Order '{validated.order_id}' has status '{order['status']}' and "
                "is not eligible for replacement fulfillment."
            ),
            recovery_instructions=(
                "Replacements can only be created for DELIVERED orders that have "
                "not already been refunded."
            ),
            details={"order_status": order["status"]},
        ).model_dump()

    if validated.item_sku != order["item_sku"]:
        return ToolErrorResponse(
            error_code="SKU_MISMATCH",
            message=(
                f"Requested SKU '{validated.item_sku}' does not match order SKU "
                f"'{order['item_sku']}'."
            ),
            recovery_instructions=(
                f"Retry `create_replacement_shipment` with `item_sku` set to "
                f"'{order['item_sku']}'."
            ),
            details={"expected_sku": order["item_sku"]},
        ).model_dump()

    shipment = store.record_replacement_shipment(
        validated.order_id, validated.item_sku, validated.shipping_tier
    )
    tool_context.state["last_replacement"] = shipment
    return ToolSuccessResponse(
        message=(
            f"Created replacement shipment {shipment['tracking_id']} for "
            f"{validated.order_id}."
        ),
        data=shipment,
    ).model_dump()


issue_customer_refund_tool = FunctionTool(
    func=issue_customer_refund,
    require_confirmation=requires_manager_approval,
)
