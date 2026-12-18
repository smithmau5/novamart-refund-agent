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

"""Strict Pydantic v2 schemas for tool inputs, agent decisions, and responses."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ORDER_ID_REGEX = r"^ORD-\d{4}$"

PolicyCategory = Literal["electronics", "accessories", "apparel", "general"]
ShippingTier = Literal["standard", "expedited"]
RecommendedAction = Literal["refund", "replacement", "deny"]


class OrderLookupInput(BaseModel):
    """Validated input for `lookup_synthetic_order_by_id`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_id: str = Field(
        ...,
        pattern=ORDER_ID_REGEX,
        description="Synthetic NovaMart order identifier in ORD-XXXX format.",
    )


class PolicySearchInput(BaseModel):
    """Validated input for `search_return_policy_rules`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: PolicyCategory = Field(
        ...,
        description="NovaMart product category to search.",
    )
    query: str = Field(
        ...,
        min_length=1,
        description="Non-empty search query keywords.",
    )

    @field_validator("query")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Search query must not be blank.")
        return value


class RefundRequestInput(BaseModel):
    """Validated input for `issue_customer_refund`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_id: str = Field(
        ...,
        pattern=ORDER_ID_REGEX,
        description="Synthetic NovaMart order identifier in ORD-XXXX format.",
    )
    refund_amount_usd: float = Field(
        ...,
        gt=0.0,
        description="Approved USD refund amount greater than zero.",
    )
    reason: str = Field(
        ...,
        min_length=5,
        description="Customer-reported reason for the refund (minimum 5 characters).",
    )


class ReplacementShipmentInput(BaseModel):
    """Validated input for `create_replacement_shipment`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    order_id: str = Field(
        ...,
        pattern=ORDER_ID_REGEX,
        description="Synthetic NovaMart order identifier in ORD-XXXX format.",
    )
    item_sku: str = Field(
        ...,
        min_length=3,
        description="SKU of the item to replace (must match original order).",
    )
    shipping_tier: ShippingTier = Field(
        ...,
        description="Replacement shipping speed ('standard' or 'expedited').",
    )


class RefundEligibilityDecision(BaseModel):
    """Structured eligibility verdict emitted by `PolicyAnalystAgent`."""

    order_id: str = Field(
        description="NovaMart synthetic order ID being evaluated (e.g., ORD-1002)."
    )
    eligible: bool = Field(
        description="True when the request satisfies NovaMart return or warranty rules."
    )
    recommended_action: RecommendedAction = Field(
        description="Recommended resolution: 'refund', 'replacement', or 'deny'."
    )
    approved_amount_usd: float = Field(
        ge=0.0,
        description="Approved refund amount in USD (0.0 when denied or replacement).",
    )
    requires_manager_approval: bool = Field(
        description="True whenever approved_amount_usd exceeds 50.00 USD."
    )
    policy_citations: list[str] = Field(
        default_factory=list,
        description="List of NovaMart policy clause IDs supporting the decision.",
    )
    rationale: str = Field(
        description="Concise policy-grounded explanation without raw customer PII."
    )


class ToolSuccessResponse(BaseModel):
    """Standardized JSON-serializable tool success envelope."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class ToolErrorResponse(BaseModel):
    """Standardized JSON-serializable guided error recovery envelope."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    error_code: str
    message: str
    recovery_instructions: str
    details: dict[str, Any] = Field(default_factory=dict)
