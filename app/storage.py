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

"""Deterministic SQLite synthetic order catalog and return policy store.

All customer names, `@example.com` emails, `555-01xx` phone numbers, SKUs,
and payment suffixes are 100% synthetic test fixtures.
"""

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from app.config import get_settings

SYNTHETIC_ORDERS_SEED: tuple[dict[str, Any], ...] = (
    {
        "order_id": "ORD-1001",
        "customer_name": "Jordan Taylor",
        "customer_email": "jordan.taylor@example.com",
        "customer_phone": "555-0101",
        "item_sku": "SKU-ELEC-4KMON",
        "item_name": "NovaView 27-inch 4K IPS Monitor",
        "category": "electronics",
        "amount_usd": 249.00,
        "status": "DELIVERED",
        "days_since_delivery": 12,
        "payment_last4": "4242",
        "refund_issued": 0,
        "refund_id": None,
    },
    {
        "order_id": "ORD-1002",
        "customer_name": "Samira Patel",
        "customer_email": "samira.patel@example.com",
        "customer_phone": "555-0118",
        "item_sku": "SKU-ACC-USBC2M",
        "item_name": "NovaMart Braided USB-C Charging Cable (2m)",
        "category": "accessories",
        "amount_usd": 29.99,
        "status": "DELIVERED",
        "days_since_delivery": 5,
        "payment_last4": "8812",
        "refund_issued": 0,
        "refund_id": None,
    },
    {
        "order_id": "ORD-1003",
        "customer_name": "Alex Rivera",
        "customer_email": "alex.rivera@example.com",
        "customer_phone": "555-0142",
        "item_sku": "SKU-ELEC-ANC900",
        "item_name": "NovaSound Pro ANC Wireless Headphones",
        "category": "electronics",
        "amount_usd": 189.00,
        "status": "DELIVERED",
        "days_since_delivery": 9,
        "payment_last4": "3109",
        "refund_issued": 0,
        "refund_id": None,
    },
    {
        "order_id": "ORD-1004",
        "customer_name": "Morgan Lee",
        "customer_email": "morgan.lee@example.com",
        "customer_phone": "555-0164",
        "item_sku": "SKU-APP-JKT01",
        "item_name": "NovaWear Packable Waterproof Jacket",
        "category": "apparel",
        "amount_usd": 44.50,
        "status": "DELIVERED",
        "days_since_delivery": 18,
        "payment_last4": "5501",
        "refund_issued": 0,
        "refund_id": None,
    },
    {
        "order_id": "ORD-1005",
        "customer_name": "Casey Kim",
        "customer_email": "casey.kim@example.com",
        "customer_phone": "555-0199",
        "item_sku": "SKU-ELEC-SPKR1",
        "item_name": "NovaBeat Bluetooth Speaker",
        "category": "electronics",
        "amount_usd": 45.00,
        "status": "DELIVERED",
        "days_since_delivery": 62,
        "payment_last4": "7740",
        "refund_issued": 0,
        "refund_id": None,
    },
)

SYNTHETIC_POLICIES_SEED: tuple[dict[str, Any], ...] = (
    {
        "policy_id": "POL-ELEC-30D",
        "category": "electronics",
        "title": "Electronics 30-Day Return & Refund Window",
        "return_window_days": 30,
        "summary": (
            "Electronics are eligible for a full refund or replacement within "
            "30 calendar days of delivery when unopened or defective, with "
            "original accessories included."
        ),
        "keywords": "electronics return window 30 days monitor headphones speaker refund defective",
    },
    {
        "policy_id": "POL-ELEC-WARR-90D",
        "category": "electronics",
        "title": "Electronics 31-to-90-Day Defective Replacement Warranty",
        "return_window_days": 90,
        "summary": (
            "Electronics with verified hardware defects reported between 31 and "
            "90 calendar days after delivery qualify for a replacement shipment "
            "only; cash refunds are not available after 30 days."
        ),
        "keywords": "electronics warranty 90 days defective replacement after 30 days",
    },
    {
        "policy_id": "POL-ACC-45D",
        "category": "accessories",
        "title": "Accessories 45-Day Return & Damaged-on-Arrival Policy",
        "return_window_days": 45,
        "summary": (
            "Cables, chargers, and accessories have a 45-day return window from "
            "delivery. Items arriving frayed, damaged, or dead-on-arrival qualify "
            "for an immediate full refund or free replacement."
        ),
        "keywords": "accessories cable charger frayed damaged return window 45 days refund",
    },
    {
        "policy_id": "POL-APP-60D",
        "category": "apparel",
        "title": "Apparel 60-Day Return & Exchange Policy",
        "return_window_days": 60,
        "summary": (
            "Unworn apparel with original tags may be returned or refunded within "
            "60 calendar days of delivery. Items with manufacturing seam or "
            "zipper defects qualify for full refund or replacement."
        ),
        "keywords": "apparel clothing jacket return window 60 days exchange tags defective",
    },
    {
        "policy_id": "POL-GEN-HITL-50",
        "category": "general",
        "title": "Manager Approval Gate for High-Value Refunds (> $50.00)",
        "return_window_days": 0,
        "summary": (
            "Eligible refunds of $50.00 USD or less are auto-approved. Any refund "
            "exceeding $50.00 USD strictly requires human manager confirmation "
            "(HITL) prior to execution. Duplicate refunds are prohibited."
        ),
        "keywords": "general refund threshold 50 manager approval hitl high value duplicate",
    },
    {
        "policy_id": "POL-GEN-SHIP",
        "category": "general",
        "title": "Replacement Shipment Fulfillment Rules",
        "return_window_days": 90,
        "summary": (
            "Replacement shipments require a DELIVERED order status and exact SKU "
            "match. Standard shipping delivers in 3-5 business days; expedited "
            "shipping delivers in 1-2 business days for defective items."
        ),
        "keywords": "general replacement shipment standard expedited tracking sku",
    },
)


class SyntheticCatalogStore:
    """SQLite-backed store for synthetic NovaMart orders, policies, and actions."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        resolved = str(db_path or get_settings().sqlite_db_path)
        self._db_path = resolved
        if resolved != ":memory:":
            Path(resolved).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        self._persistent_conn: sqlite3.Connection | None = None
        if resolved == ":memory:":
            self._persistent_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._persistent_conn.row_factory = sqlite3.Row
        self.initialize_and_seed()

    def _connect(self) -> sqlite3.Connection:
        if self._persistent_conn is not None:
            return self._persistent_conn
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _close_if_transient(self, conn: sqlite3.Connection) -> None:
        if conn is not self._persistent_conn:
            conn.close()

    def initialize_and_seed(self) -> None:
        """Create SQLite tables if missing and idempotently seed synthetic fixtures."""
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS orders (
                        order_id TEXT PRIMARY KEY,
                        customer_name TEXT NOT NULL,
                        customer_email TEXT NOT NULL,
                        customer_phone TEXT NOT NULL,
                        item_sku TEXT NOT NULL,
                        item_name TEXT NOT NULL,
                        category TEXT NOT NULL,
                        amount_usd REAL NOT NULL,
                        status TEXT NOT NULL,
                        days_since_delivery INTEGER NOT NULL,
                        payment_last4 TEXT NOT NULL,
                        refund_issued INTEGER NOT NULL DEFAULT 0,
                        refund_id TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS return_policies (
                        policy_id TEXT PRIMARY KEY,
                        category TEXT NOT NULL,
                        title TEXT NOT NULL,
                        return_window_days INTEGER NOT NULL,
                        summary TEXT NOT NULL,
                        keywords TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS replacement_shipments (
                        tracking_id TEXT PRIMARY KEY,
                        order_id TEXT NOT NULL,
                        item_sku TEXT NOT NULL,
                        shipping_tier TEXT NOT NULL
                    )
                    """
                )
                for order in SYNTHETIC_ORDERS_SEED:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO orders (
                            order_id, customer_name, customer_email, customer_phone,
                            item_sku, item_name, category, amount_usd, status,
                            days_since_delivery, payment_last4, refund_issued, refund_id
                        ) VALUES (
                            :order_id, :customer_name, :customer_email, :customer_phone,
                            :item_sku, :item_name, :category, :amount_usd, :status,
                            :days_since_delivery, :payment_last4, :refund_issued, :refund_id
                        )
                        """,
                        order,
                    )
                for policy in SYNTHETIC_POLICIES_SEED:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO return_policies (
                            policy_id, category, title, return_window_days, summary, keywords
                        ) VALUES (
                            :policy_id, :category, :title, :return_window_days, :summary, :keywords
                        )
                        """,
                        policy,
                    )
        finally:
            self._close_if_transient(conn)

    def reset_seed_state(self) -> None:
        """Reset synthetic orders and shipments to initial clean seed state."""
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM replacement_shipments")
                conn.execute("DELETE FROM orders")
            self.initialize_and_seed()
        finally:
            self._close_if_transient(conn)

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        """Fetch a synthetic order record by ID."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            self._close_if_transient(conn)

    def search_policies(self, category: str, query: str) -> list[dict[str, Any]]:
        """Return matching policy clauses for `category` (plus `general` rules)."""
        tokens = [
            tok.lower()
            for tok in query.replace(",", " ").split()
            if len(tok.strip()) >= 2
        ]
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT policy_id, category, title, return_window_days, summary, keywords
                FROM return_policies
                WHERE category = ? OR category = 'general'
                ORDER BY CASE WHEN category = ? THEN 0 ELSE 1 END, policy_id ASC
                """,
                (category, category),
            ).fetchall()
            candidates = [dict(r) for r in rows]
        finally:
            self._close_if_transient(conn)

        if not tokens:
            return [
                {k: v for k, v in item.items() if k != "keywords"}
                for item in candidates
            ]

        matched: list[dict[str, Any]] = []
        for item in candidates:
            haystack = (
                f"{item['policy_id']} {item['category']} {item['title']} "
                f"{item['summary']} {item['keywords']}"
            ).lower()
            if item["category"] == category or any(t in haystack for t in tokens):
                matched.append({k: v for k, v in item.items() if k != "keywords"})

        return matched or [
            {k: v for k, v in item.items() if k != "keywords"} for item in candidates
        ]

    def record_refund(
        self, order_id: str, refund_amount_usd: float, reason: str
    ) -> dict[str, Any]:
        """Mark an order as refunded and generate a deterministic synthetic refund ID."""
        digest = (
            hashlib.sha256(f"{order_id}:{refund_amount_usd:.2f}:{reason}".encode())
            .hexdigest()[:8]
            .upper()
        )
        refund_id = f"RFND-SYNTH-{digest}"
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE orders
                    SET refund_issued = 1, status = 'REFUNDED', refund_id = ?
                    WHERE order_id = ?
                    """,
                    (refund_id, order_id),
                )
        finally:
            self._close_if_transient(conn)
        return {
            "refund_id": refund_id,
            "order_id": order_id,
            "refunded_amount_usd": round(refund_amount_usd, 2),
            "status": "REFUNDED",
        }

    def record_replacement_shipment(
        self, order_id: str, item_sku: str, shipping_tier: str
    ) -> dict[str, Any]:
        """Insert or return a deterministic synthetic replacement shipment."""
        digest = (
            hashlib.sha256(f"{order_id}:{item_sku}:{shipping_tier}".encode())
            .hexdigest()[:8]
            .upper()
        )
        tracking_id = f"TRK-SYNTH-{digest}"
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO replacement_shipments (
                        tracking_id, order_id, item_sku, shipping_tier
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (tracking_id, order_id, item_sku, shipping_tier),
                )
        finally:
            self._close_if_transient(conn)
        estimated_days = (
            "1-2 business days" if shipping_tier == "expedited" else "3-5 business days"
        )
        return {
            "tracking_id": tracking_id,
            "order_id": order_id,
            "item_sku": item_sku,
            "shipping_tier": shipping_tier,
            "estimated_delivery": estimated_days,
        }


_default_store: SyntheticCatalogStore | None = None


def get_catalog_store() -> SyntheticCatalogStore:
    """Return process-wide `SyntheticCatalogStore` singleton."""
    global _default_store
    if _default_store is None:
        _default_store = SyntheticCatalogStore()
    return _default_store


def set_catalog_store(store: SyntheticCatalogStore | None) -> None:
    """Override or reset the process-wide store (used by unit tests)."""
    global _default_store
    _default_store = store
