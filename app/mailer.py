"""Confirmation email delivery via SMTP with audit logging."""

from __future__ import annotations

import smtplib
import sqlite3
from email.message import EmailMessage
from typing import Any

from flask import current_app

from app.db import db_transaction, row_to_dict, utc_now


def send_or_simulate_licence_email(
    conn: sqlite3.Connection,
    *,
    order_id: int,
    order_code: str,
    recipient_email: str,
    customer_name: str,
    product_name: str,
    amount_inr: float,
    licence_key: str,
    gateway_reference: str = "",
) -> dict[str, Any]:
    """Send real SMTP confirmation if configured; otherwise log queued receipt cleanly."""
    existing = conn.execute(
        "SELECT * FROM email_logs WHERE order_id = ? AND status IN ('sent', 'simulated') ORDER BY id DESC LIMIT 1",
        (order_id,),
    ).fetchone()
    if existing:
        return row_to_dict(existing) or {}

    subject = f"Your {product_name} Licence Key — Order {order_code}"
    body = (
        f"Hello {customer_name},\n\n"
        f"Thank you for purchasing {product_name}. Your payment of ₹{amount_inr:,.2f} has been verified.\n\n"
        f"Order Code: {order_code}\n"
        f"Payment Reference: {gateway_reference or 'Verified via SampattuPay'}\n"
        f"Licence Key: {licence_key}\n\n"
        f"Keep this key safe — you can activate MintBug Pro on up to 3 workstations with lifetime updates.\n\n"
        f"— MintBug OS Licensing Team"
    )

    smtp_host = current_app.config.get("SMTP_HOST", "")
    smtp_port = int(current_app.config.get("SMTP_PORT", 587))
    smtp_user = current_app.config.get("SMTP_USER", "")
    smtp_pass = current_app.config.get("SMTP_PASS", "")
    smtp_from = current_app.config.get("SMTP_FROM", "MintBug OS Licensing <licensing@mintbugos.in>")
    smtp_tls = bool(current_app.config.get("SMTP_USE_TLS", True))

    delivery_mode = "simulated"
    status = "simulated"
    error_message = ""

    if smtp_host and smtp_user and smtp_pass:
        delivery_mode = "smtp"
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = smtp_from
        msg["To"] = recipient_email
        msg.set_content(body)
        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                if smtp_tls:
                    server.starttls()
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
            status = "sent"
        except Exception as exc:
            status = "failed"
            error_message = str(exc)

    now = utc_now()
    with db_transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO email_logs (
                order_id, recipient_email, subject, delivery_mode, status,
                body_preview, error_message, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (order_id, recipient_email, subject, delivery_mode, status, body, error_message, now),
        )
        row = conn.execute("SELECT * FROM email_logs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return row_to_dict(row) or {}
