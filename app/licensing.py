"""Software licence key generation, atomic issuance, and workstation activation management."""

from __future__ import annotations

import secrets
import sqlite3
from typing import Any

from flask import current_app

from app.db import db_transaction, row_to_dict, utc_now

KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_licence_key(prefix: str = "MBPRO") -> str:
    """Generate a high-entropy, human-readable MintBug Pro licence key."""
    clean_prefix = (prefix or "MBPRO").strip().upper()
    groups = [
        "".join(secrets.choice(KEY_ALPHABET) for _ in range(4))
        for _ in range(4)
    ]
    return f"{clean_prefix}-{'-'.join(groups)}"


def issue_licence_for_verified_order(
    conn: sqlite3.Connection,
    order_id: int,
) -> dict[str, Any]:
    """Idempotently issue a licence key ONLY if the order is already verified paid."""
    existing = conn.execute(
        "SELECT * FROM software_licences WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if existing:
        return row_to_dict(existing) or {}

    order = conn.execute(
        """
        SELECT o.id, o.status, o.payment_mode, o.customer_id, o.product_id,
               p.name AS product_name, p.max_activations
        FROM orders o
        JOIN products p ON p.id = o.product_id
        WHERE o.id = ?
        """,
        (order_id,),
    ).fetchone()
    if not order:
        raise ValueError("Order not found.")
    if order["status"] != "paid":
        raise PermissionError("Cannot issue a licence before backend payment verification succeeds.")

    prefix = current_app.config.get("LICENCE_KEY_PREFIX", "MBPRO") if current_app else "MBPRO"
    is_demo_key = 1 if order["payment_mode"] == "test" else 0
    now = utc_now()

    with db_transaction(conn):
        again = conn.execute(
            "SELECT * FROM software_licences WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if again:
            return row_to_dict(again) or {}

        licence_key = generate_licence_key(prefix)
        while conn.execute(
            "SELECT 1 FROM software_licences WHERE licence_key = ?", (licence_key,)
        ).fetchone():
            licence_key = generate_licence_key(prefix)

        cur = conn.execute(
            """
            INSERT INTO software_licences (
                licence_key, order_id, customer_id, product_id, edition,
                is_demo_key, status, max_activations, activation_count,
                issued_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'active', ?, 0, ?, ?, ?)
            """,
            (
                licence_key,
                order["id"],
                order["customer_id"],
                order["product_id"],
                order["product_name"],
                is_demo_key,
                order["max_activations"],
                now,
                now,
                now,
            ),
        )
        created = conn.execute(
            "SELECT * FROM software_licences WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return row_to_dict(created) or {}


def update_licence_status(
    conn: sqlite3.Connection,
    licence_id: int,
    new_status: str,
    reason: str = "",
) -> dict[str, Any] | None:
    if new_status not in {"active", "suspended", "revoked", "expired"}:
        raise ValueError("Invalid licence status.")
    now = utc_now()
    revoked_at = now if new_status == "revoked" else None
    with db_transaction(conn):
        row = conn.execute(
            "SELECT id FROM software_licences WHERE id = ?", (licence_id,)
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """
            UPDATE software_licences
            SET status = ?,
                revoked_at = CASE WHEN ? = 'revoked' THEN ? ELSE revoked_at END,
                revocation_reason = CASE WHEN ? != '' THEN ? ELSE revocation_reason END,
                updated_at = ?
            WHERE id = ?
            """,
            (new_status, new_status, revoked_at, reason.strip(), reason.strip(), now, licence_id),
        )
        updated = conn.execute(
            "SELECT * FROM software_licences WHERE id = ?", (licence_id,)
        ).fetchone()
        return row_to_dict(updated)


def record_licence_activation(
    conn: sqlite3.Connection,
    licence_key: str,
    machine_fingerprint: str,
    device_label: str = "",
    os_version: str = "MintBug OS 3.0",
    ip_address: str = "",
) -> tuple[bool, str, dict[str, Any] | None]:
    """Activate a MintBug Pro licence key on a workstation while enforcing seat limits."""
    clean_key = (licence_key or "").strip().upper()
    clean_fp = (machine_fingerprint or "").strip()
    if not clean_key or not clean_fp:
        return False, "Licence key and machine fingerprint are required.", None

    now = utc_now()
    with db_transaction(conn):
        lic = conn.execute(
            "SELECT * FROM software_licences WHERE licence_key = ?", (clean_key,)
        ).fetchone()
        if not lic:
            return False, "Licence key not found.", None
        if lic["status"] != "active":
            return False, f"Licence is currently {lic['status']} and cannot be activated.", None

        existing_act = conn.execute(
            """
            SELECT * FROM licence_activations
            WHERE licence_id = ? AND machine_fingerprint = ?
            """,
            (lic["id"], clean_fp),
        ).fetchone()

        if existing_act and existing_act["status"] == "active":
            return True, "Workstation already activated on this licence.", row_to_dict(existing_act)

        active_seats = conn.execute(
            "SELECT COUNT(*) AS cnt FROM licence_activations WHERE licence_id = ? AND status = 'active'",
            (lic["id"],),
        ).fetchone()["cnt"]
        if active_seats >= lic["max_activations"]:
            return (
                False,
                f"Activation limit reached ({lic['max_activations']}/{lic['max_activations']} seats active).",
                None,
            )

        if existing_act:
            conn.execute(
                """
                UPDATE licence_activations
                SET status = 'active', device_label = ?, os_version = ?, ip_address = ?,
                    activated_at = ?, deactivated_at = NULL
                WHERE id = ?
                """,
                (device_label[:80], os_version[:64], ip_address[:64], now, existing_act["id"]),
            )
            act_id = existing_act["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO licence_activations (
                    licence_id, machine_fingerprint, device_label, os_version,
                    ip_address, status, activated_at
                )
                VALUES (?, ?, ?, ?, ?, 'active', ?)
                """,
                (lic["id"], clean_fp[:120], device_label[:80], os_version[:64], ip_address[:64], now),
            )
            act_id = cur.lastrowid

        new_count = active_seats + 1
        conn.execute(
            "UPDATE software_licences SET activation_count = ?, updated_at = ? WHERE id = ?",
            (new_count, now, lic["id"]),
        )
        act_row = conn.execute(
            "SELECT * FROM licence_activations WHERE id = ?", (act_id,)
        ).fetchone()
        return True, "Workstation activated successfully.", row_to_dict(act_row)
