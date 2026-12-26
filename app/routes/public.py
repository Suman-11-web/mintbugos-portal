"""Public storefront, SampattuPay checkout, webhook verification, and licence delivery routes."""

from __future__ import annotations

import json
import re
import secrets
from typing import Any

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from app.db import db_transaction, get_db, row_to_dict, utc_now
from app.licensing import issue_licence_for_verified_order, record_licence_activation
from app.mailer import send_or_simulate_licence_email
from app.sampattupay import (
    SampattuPayClient,
    SampattuPayConfig,
    is_server_payment_verified,
    verify_webhook_signature,
)

public_bp = Blueprint("public", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _gateway_config() -> SampattuPayConfig:
    return SampattuPayConfig(
        api_key=current_app.config.get("SAMPATTUPAY_API_KEY", ""),
        webhook_secret=current_app.config.get("SAMPATTUPAY_WEBHOOK_SECRET", ""),
        api_base=current_app.config.get("SAMPATTUPAY_API_BASE", "https://payloom.pythonanywhere.com"),
        frontend_base=current_app.config.get("SAMPATTUPAY_FRONTEND_BASE", "https://sampattupay.thesuman.in"),
        mode=current_app.config.get("SAMPATTUPAY_MODE", "test"),
    )


def _get_active_pro_product() -> dict[str, Any]:
    db = get_db()
    row = db.execute(
        "SELECT * FROM products WHERE sku = 'MINTBUG-PRO-LIFETIME' AND is_active = 1 LIMIT 1"
    ).fetchone()
    if not row:
        row = db.execute("SELECT * FROM products WHERE is_active = 1 ORDER BY id ASC LIMIT 1").fetchone()
    prod = row_to_dict(row) or {}
    prod["features"] = json.loads(prod.get("features_json") or "[]")
    configured_paise = int(current_app.config.get("OS_AMOUNT_PAISE", prod.get("price_paise") or 149900))
    if configured_paise > 0:
        prod["price_paise"] = configured_paise
    prod["price_inr"] = round((prod.get("price_paise") or 0) / 100.0, 2)
    return prod


def _finalize_verified_payment(
    *,
    order_row: dict[str, Any],
    gateway_reference: str,
    utr: str,
    method: str,
    verification_source: str,
    payer_name: str,
    payer_app: str,
    raw_payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Atomically mark order paid, persist verified transaction, issue demo licence, and send/simulate email."""
    db = get_db()
    now = utc_now()

    with db_transaction(db):
        db.execute(
            """
            UPDATE orders
            SET status = 'paid', paid_at = COALESCE(paid_at, ?), updated_at = ?
            WHERE id = ?
            """,
            (now, now, order_row["id"]),
        )
        tx = db.execute(
            "SELECT id FROM payment_transactions WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (order_row["id"],),
        ).fetchone()
        if tx:
            db.execute(
                """
                UPDATE payment_transactions
                SET gateway_reference = COALESCE(NULLIF(?, ''), gateway_reference),
                    utr = COALESCE(NULLIF(?, ''), utr),
                    method = COALESCE(NULLIF(?, ''), method),
                    status = 'verified',
                    verification_source = ?,
                    payer_name = COALESCE(NULLIF(?, ''), payer_name),
                    payer_app = COALESCE(NULLIF(?, ''), payer_app),
                    raw_payload_json = ?,
                    verified_at = COALESCE(verified_at, ?),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    gateway_reference,
                    utr,
                    method,
                    verification_source,
                    payer_name,
                    payer_app,
                    json.dumps(raw_payload),
                    now,
                    now,
                    tx["id"],
                ),
            )
        else:
            db.execute(
                """
                INSERT INTO payment_transactions (
                    order_id, gateway, gateway_reference, gateway_session_token, utr, method,
                    amount_paise, currency, status, verification_source, payer_name, payer_app,
                    raw_payload_json, verified_at, created_at, updated_at
                )
                VALUES (?, 'sampattupay', ?, ?, ?, ?, ?, ?, 'verified', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_row["id"],
                    gateway_reference,
                    order_row.get("sampattupay_session_token", ""),
                    utr,
                    method or "upi",
                    order_row["amount_paise"],
                    order_row.get("currency", "INR"),
                    verification_source,
                    payer_name,
                    payer_app,
                    json.dumps(raw_payload),
                    now,
                    now,
                    now,
                ),
            )

    licence = issue_licence_for_verified_order(db, order_row["id"])

    customer = row_to_dict(
        db.execute("SELECT * FROM customers WHERE id = ?", (order_row["customer_id"],)).fetchone()
    ) or {}
    product = row_to_dict(
        db.execute("SELECT * FROM products WHERE id = ?", (order_row["product_id"],)).fetchone()
    ) or {}

    email_log = send_or_simulate_licence_email(
        db,
        order_id=order_row["id"],
        order_code=order_row["order_code"],
        recipient_email=customer.get("email", ""),
        customer_name=customer.get("full_name", "Customer"),
        product_name=product.get("name", "MintBug Pro"),
        amount_inr=order_row["amount_paise"] / 100.0,
        licence_key=licence["licence_key"],
        gateway_reference=gateway_reference,
    )
    return licence, email_log


@public_bp.get("/")
def index():
    product = _get_active_pro_product()
    gw_cfg = _gateway_config()
    return render_template(
        "index.html",
        product=product,
        gateway_ready=gw_cfg.has_public_key,
        gateway_mode=gw_cfg.mode,
    )


@public_bp.post("/api/orders")
def create_order():
    data = request.get_json(silent=True) or request.form.to_dict()
    full_name = str(data.get("full_name") or "").strip()
    email = str(data.get("email") or "").strip().lower()
    phone = str(data.get("phone") or "").strip()
    organization = str(data.get("organization") or "").strip()

    if len(full_name) < 2 or len(full_name) > 120:
        return jsonify({"ok": False, "error": "Please enter your full name (2–120 characters)."}), 400
    if not EMAIL_RE.match(email) or len(email) > 200:
        return jsonify({"ok": False, "error": "Please enter a valid email address."}), 400
    if phone and len(phone) > 32:
        return jsonify({"ok": False, "error": "Phone number is too long."}), 400

    product = _get_active_pro_product()
    if not product:
        return jsonify({"ok": False, "error": "Product catalog is not initialized."}), 500

    db = get_db()
    now = utc_now()
    order_code = f"MBP-{secrets.token_hex(4).upper()}"
    gw_cfg = _gateway_config()

    with db_transaction(db):
        existing_cust = db.execute("SELECT id FROM customers WHERE email = ?", (email,)).fetchone()
        if existing_cust:
            customer_id = existing_cust["id"]
            db.execute(
                """
                UPDATE customers
                SET full_name = ?,
                    phone = COALESCE(NULLIF(?, ''), phone),
                    organization = COALESCE(NULLIF(?, ''), organization),
                    updated_at = ?
                WHERE id = ?
                """,
                (full_name, phone, organization, now, customer_id),
            )
        else:
            cur_c = db.execute(
                """
                INSERT INTO customers (full_name, email, phone, organization, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (full_name, email, phone, organization, now, now),
            )
            customer_id = cur_c.lastrowid

        cur_o = db.execute(
            """
            INSERT INTO orders (
                order_code, customer_id, product_id, amount_paise, currency,
                status, payment_mode, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                order_code,
                customer_id,
                product["id"],
                product["price_paise"],
                product["currency"],
                gw_cfg.mode,
                now,
                now,
            ),
        )
        order_id = cur_o.lastrowid

        db.execute(
            """
            INSERT INTO payment_transactions (
                order_id, gateway, method, amount_paise, currency, status,
                verification_source, created_at, updated_at
            )
            VALUES (?, 'sampattupay', 'upi', ?, ?, 'initiated', 'unverified', ?, ?)
            """,
            (order_id, product["price_paise"], product["currency"], now, now),
        )

    # Attempt real server-locked SampattuPay Checkout Session when credentials are configured
    client = SampattuPayClient(gw_cfg)
    session_res = client.create_checkout_session(
        order_code=order_code,
        amount_paise=product["price_paise"],
        title=f"{product['name']} — One-Time Licence",
        description=f"Order {order_code} · Lifetime Updates",
        customer_name=full_name,
        customer_email=email,
        customer_phone=phone,
    )

    if session_res.get("ok"):
        with db_transaction(db):
            db.execute(
                """
                UPDATE orders
                SET sampattupay_session_token = ?,
                    sampattupay_status_token = ?,
                    sampattupay_checkout_url = ?,
                    sampattupay_status_url = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    session_res.get("session_token", ""),
                    session_res.get("status_token", ""),
                    session_res.get("checkout_url", ""),
                    session_res.get("status_url", ""),
                    utc_now(),
                    order_id,
                ),
            )
            db.execute(
                """
                UPDATE payment_transactions
                SET gateway_session_token = ?, updated_at = ?
                WHERE order_id = ?
                """,
                (session_res.get("session_token", ""), utc_now(), order_id),
            )

    return jsonify(
        {
            "ok": True,
            "order_code": order_code,
            "checkout_page_url": url_for("public.checkout_page", order_code=order_code),
            "sampattupay_session_created": bool(session_res.get("ok")),
            "gateway_notice": None if session_res.get("ok") else session_res.get("error"),
        }
    ), 201


@public_bp.get("/checkout/<order_code>")
def checkout_page(order_code: str):
    db = get_db()
    order = row_to_dict(
        db.execute(
            """
            SELECT o.*, c.full_name AS customer_name, c.email AS customer_email,
                   c.phone AS customer_phone, c.organization AS customer_organization,
                   p.name AS product_name, p.tagline AS product_tagline, p.features_json
            FROM orders o
            JOIN customers c ON c.id = o.customer_id
            JOIN products p ON p.id = o.product_id
            WHERE o.order_code = ?
            """,
            (order_code.strip().upper(),),
        ).fetchone()
    )
    if not order:
        return redirect(url_for("public.index"))

    if order["status"] == "paid":
        return redirect(url_for("public.success_page", order_code=order["order_code"]))

    order["amount_inr"] = round(order["amount_paise"] / 100.0, 2)
    order["features"] = json.loads(order.get("features_json") or "[]")
    gw_cfg = _gateway_config()

    # Only PUBLIC values are passed to the browser; webhook_secret stays strictly server-side
    public_sdk_config = {
        "apiKey": gw_cfg.api_key if gw_cfg.has_public_key else "",
        "apiBaseUrl": gw_cfg.api_base,
        "sdkUrl": gw_cfg.sdk_url,
        "sessionToken": order.get("sampattupay_session_token") or "",
        "checkoutUrl": order.get("sampattupay_checkout_url") or "",
        "statusUrl": order.get("sampattupay_status_url") or "",
        "mode": gw_cfg.mode,
        "configured": gw_cfg.has_public_key,
        "serverSessionReady": bool(order.get("sampattupay_session_token")),
    }

    return render_template(
        "checkout.html",
        order=order,
        sdk_config=public_sdk_config,
    )


@public_bp.post("/api/orders/<order_code>/client-hint")
def record_client_payment_hint(order_code: str):
    """Record a non-authoritative browser SDK callback hint (NEVER marks order paid)."""
    db = get_db()
    order = row_to_dict(
        db.execute("SELECT * FROM orders WHERE order_code = ?", (order_code.strip().upper(),)).fetchone()
    )
    if not order:
        return jsonify({"ok": False, "error": "Order not found."}), 404

    if order["status"] == "paid":
        return jsonify(
            {
                "ok": True,
                "status": "paid",
                "verified": True,
                "success_url": url_for("public.success_page", order_code=order["order_code"]),
            }
        )

    body = request.get_json(silent=True) or {}
    ref_code = str(body.get("reference_code") or "").strip()[:80]
    utr = str(body.get("utr") or "").strip()[:48]
    method = str(body.get("method") or "upi").strip().lower()[:24]
    now = utc_now()

    with db_transaction(db):
        if order["status"] == "pending":
            db.execute(
                "UPDATE orders SET status = 'verifying', updated_at = ? WHERE id = ?",
                (now, order["id"]),
            )
        db.execute(
            """
            UPDATE payment_transactions
            SET gateway_reference = COALESCE(NULLIF(?, ''), gateway_reference),
                utr = COALESCE(NULLIF(?, ''), utr),
                method = COALESCE(NULLIF(?, ''), method),
                status = CASE WHEN status = 'verified' THEN 'verified' ELSE 'pending_verification' END,
                updated_at = ?
            WHERE order_id = ?
            """,
            (ref_code, utr, method, now, order["id"]),
        )

    return jsonify(
        {
            "ok": True,
            "status": "verifying",
            "verified": False,
            "message": "Payment hint received. Awaiting authoritative backend verification from SampattuPay.",
        }
    )


@public_bp.get("/api/orders/<order_code>/status")
def order_payment_status(order_code: str):
    """Authoritative backend payment status check (DB + SampattuPay server-to-server poll)."""
    db = get_db()
    order = row_to_dict(
        db.execute("SELECT * FROM orders WHERE order_code = ?", (order_code.strip().upper(),)).fetchone()
    )
    if not order:
        return jsonify({"ok": False, "error": "Order not found."}), 404

    if order["status"] == "paid":
        licence = row_to_dict(
            db.execute("SELECT licence_key, status FROM software_licences WHERE order_id = ?", (order["id"],)).fetchone()
        )
        return jsonify(
            {
                "ok": True,
                "order_code": order["order_code"],
                "status": "paid",
                "verified": True,
                "licence_issued": bool(licence),
                "success_url": url_for("public.success_page", order_code=order["order_code"]),
            }
        )

    # Server-to-server verification against SampattuPay if a real session/status token exists
    gw_cfg = _gateway_config()
    remote_check: dict[str, Any] | None = None
    if order.get("sampattupay_status_token") or order.get("sampattupay_session_token"):
        client = SampattuPayClient(gw_cfg)
        if order.get("sampattupay_status_token"):
            res = client.fetch_order_status(order["sampattupay_status_token"])
            if res.get("ok"):
                remote_check = res.get("order") or {}
        elif order.get("sampattupay_session_token"):
            res = client.fetch_session_detail(order["sampattupay_session_token"])
            if res.get("ok"):
                remote_check = res.get("session") or {}

    if remote_check and is_server_payment_verified(remote_check, allowed_mode=gw_cfg.mode):
        paid_paise = int(remote_check.get("amount_paise") or order["amount_paise"])
        if order["amount_paise"] <= paid_paise <= order["amount_paise"] + 99:
            licence, _ = _finalize_verified_payment(
                order_row=order,
                gateway_reference=str(remote_check.get("transaction_ref") or remote_check.get("provider_order_id") or ""),
                utr=str(remote_check.get("utr") or ""),
                method=str(remote_check.get("payment_method") or "upi"),
                verification_source="sampattupay_server_poll",
                payer_name=str(remote_check.get("customer_name") or ""),
                payer_app=str(remote_check.get("provider") or "SampattuPay"),
                raw_payload=remote_check,
            )
            return jsonify(
                {
                    "ok": True,
                    "order_code": order["order_code"],
                    "status": "paid",
                    "verified": True,
                    "licence_issued": bool(licence),
                    "success_url": url_for("public.success_page", order_code=order["order_code"]),
                }
            )

    tx = row_to_dict(
        db.execute(
            "SELECT status, gateway_reference, utr, verification_source FROM payment_transactions WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (order["id"],),
        ).fetchone()
    )
    return jsonify(
        {
            "ok": True,
            "order_code": order["order_code"],
            "status": order["status"],
            "verified": False,
            "transaction": tx or {},
        }
    )


@public_bp.post("/api/webhooks/sampattupay")
def sampattupay_webhook():
    """Authoritative signed webhook receiver for SampattuPay payment events."""
    raw_body = request.get_data()
    gw_cfg = _gateway_config()

    valid, reason = verify_webhook_signature(
        raw_body=raw_body,
        signing_secret=gw_cfg.webhook_secret,
        sig_v1=request.headers.get("X-PayLoom-Signature"),
        sig_v2=request.headers.get("X-PayLoom-Signature-V2"),
        timestamp_header=request.headers.get("X-PayLoom-Timestamp"),
    )
    if not valid:
        return jsonify({"ok": False, "error": reason}), 401

    payload = request.get_json(silent=True) or {}
    event_name = str(request.headers.get("X-PayLoom-Event") or payload.get("event") or "").strip()
    event_id = str(request.headers.get("X-PayLoom-Event-Id") or payload.get("event_id") or "").strip()
    mode = str(request.headers.get("X-PayLoom-Mode") or payload.get("mode") or "test").strip().lower()
    order_code = str(payload.get("order_id") or payload.get("merchant_order_id") or "").strip().upper()

    if not event_id:
        event_id = f"evt_auto_{secrets.token_hex(8)}"

    db = get_db()
    existing_evt = db.execute("SELECT id FROM webhook_events WHERE event_id = ?", (event_id,)).fetchone()
    if existing_evt:
        return jsonify({"ok": True, "duplicate": True, "event_id": event_id}), 200

    now = utc_now()
    with db_transaction(db):
        db.execute(
            """
            INSERT INTO webhook_events (
                event_id, event_name, order_code, signature_valid, mode, payload_json, processed_at
            )
            VALUES (?, ?, ?, 1, ?, ?, ?)
            """,
            (event_id, event_name, order_code, mode, json.dumps(payload), now),
        )

    if event_name == "webhook.test_ping":
        return jsonify({"ok": True, "event_id": event_id, "message": "Pong from MintBug Pro Portal"}), 200

    if not order_code:
        return jsonify({"ok": True, "ignored": "missing_order_id"}), 200

    order = row_to_dict(db.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone())
    if not order:
        # Acknowledge webhooks for orders created outside MintBug OS (e.g. DEMO-... from shared gateways)
        return jsonify(
            {
                "ok": True,
                "event_id": event_id,
                "ignored": "order_not_in_mintbug",
                "order_code": order_code,
            }
        ), 200

    approved_events = {"payment.approved", "payment.confirmed"}
    if gw_cfg.mode == "test" and mode == "test":
        approved_events.add("payment.test_approved")

    if event_name in approved_events:
        # Enforce strict server-side amount verification (allows SampattuPay Unique-Paise +0.01..+0.99 guard, never underpayment)
        if "amount_paise" in payload and payload["amount_paise"] is not None:
            paid_paise = int(payload["amount_paise"])
        elif "amount" in payload and payload["amount"] is not None:
            paid_paise = int(round(float(payload["amount"]) * 100))
        else:
            return jsonify({"ok": False, "error": "Webhook payload missing paid amount."}), 400

        if not (order["amount_paise"] <= paid_paise <= order["amount_paise"] + 99):
            return jsonify(
                {
                    "ok": False,
                    "error": f"Amount mismatch: expected {order['amount_paise']} paise, got {paid_paise} paise.",
                }
            ), 400

        customer_obj = payload.get("customer") or {}
        licence, email_log = _finalize_verified_payment(
            order_row=order,
            gateway_reference=str(payload.get("reference_code") or ""),
            utr=str(payload.get("utr") or ""),
            method=str(payload.get("method") or "upi"),
            verification_source=f"webhook:{event_name}:{reason}",
            payer_name=str(payload.get("matched_payer") or payload.get("customer_name") or customer_obj.get("name") or ""),
            payer_app=str(payload.get("matched_source") or payload.get("method") or "UPI"),
            raw_payload=payload,
        )
        return jsonify(
            {
                "ok": True,
                "event_id": event_id,
                "order_code": order_code,
                "status": "paid",
                "licence_key": licence["licence_key"],
                "email_delivery_mode": email_log.get("delivery_mode"),
            }
        ), 200

    if event_name == "payment.utr_submitted":
        with db_transaction(db):
            if order["status"] != "paid":
                db.execute("UPDATE orders SET status = 'verifying', updated_at = ? WHERE id = ?", (now, order["id"]))
                db.execute(
                    """
                    UPDATE payment_transactions
                    SET gateway_reference = COALESCE(NULLIF(?, ''), gateway_reference),
                        utr = COALESCE(NULLIF(?, ''), utr),
                        status = 'pending_verification',
                        raw_payload_json = ?,
                        updated_at = ?
                    WHERE order_id = ?
                    """,
                    (
                        str(payload.get("reference_code") or ""),
                        str(payload.get("utr") or ""),
                        json.dumps(payload),
                        now,
                        order["id"],
                    ),
                )
        return jsonify({"ok": True, "event_id": event_id, "status": "verifying"}), 200

    if event_name in {"payment.rejected", "checkout.expired"}:
        next_status = "expired" if event_name == "checkout.expired" else "failed"
        tx_status = "expired" if event_name == "checkout.expired" else "rejected"
        with db_transaction(db):
            if order["status"] != "paid":
                db.execute("UPDATE orders SET status = ?, updated_at = ? WHERE id = ?", (next_status, now, order["id"]))
                db.execute(
                    """
                    UPDATE payment_transactions
                    SET status = ?, raw_payload_json = ?, updated_at = ?
                    WHERE order_id = ?
                    """,
                    (tx_status, json.dumps(payload), now, order["id"]),
                )
        return jsonify({"ok": True, "event_id": event_id, "status": next_status}), 200

    return jsonify({"ok": True, "event_id": event_id, "ignored_event": event_name}), 200


@public_bp.get("/payment/success")
def payment_success_redirect():
    """Static Success Redirect URL for SampattuPay (?order_id=MBP-...&ref=...&utr=...)."""
    order_code = str(
        request.args.get("order_id") or request.args.get("merchant_order_id") or ""
    ).strip().upper()
    if not order_code:
        return redirect(url_for("public.index"))

    db = get_db()
    order = row_to_dict(
        db.execute("SELECT order_code, status FROM orders WHERE order_code = ?", (order_code,)).fetchone()
    )
    if not order:
        return redirect(url_for("public.index"))

    if order["status"] == "paid":
        return redirect(url_for("public.success_page", order_code=order["order_code"]))

    # Never trust query params alone — return to checkout with ?returning=1 to auto-poll backend verification
    return redirect(url_for("public.checkout_page", order_code=order["order_code"], returning="1"))


@public_bp.get("/payment/cancel")
def payment_cancel_redirect():
    """Static Cancel Redirect URL for SampattuPay (?order_id=MBP-...)."""
    order_code = str(
        request.args.get("order_id") or request.args.get("merchant_order_id") or ""
    ).strip().upper()
    if order_code:
        db = get_db()
        order = row_to_dict(
            db.execute("SELECT order_code, status FROM orders WHERE order_code = ?", (order_code,)).fetchone()
        )
        if order:
            if order["status"] == "paid":
                return redirect(url_for("public.success_page", order_code=order["order_code"]))
            return redirect(url_for("public.checkout_page", order_code=order["order_code"], cancelled="1"))
    return redirect(url_for("public.index") + "#purchase")


@public_bp.get("/success/<order_code>")
def success_page(order_code: str):
    """Display verified purchase receipt & demo licence key ONLY for backend-verified paid orders."""
    db = get_db()
    order = row_to_dict(
        db.execute(
            """
            SELECT o.*, c.full_name AS customer_name, c.email AS customer_email,
                   c.organization AS customer_organization,
                   p.name AS product_name, p.tagline AS product_tagline
            FROM orders o
            JOIN customers c ON c.id = o.customer_id
            JOIN products p ON p.id = o.product_id
            WHERE o.order_code = ?
            """,
            (order_code.strip().upper(),),
        ).fetchone()
    )
    if not order:
        return redirect(url_for("public.index"))

    if order["status"] != "paid":
        return redirect(url_for("public.checkout_page", order_code=order["order_code"]))

    licence = row_to_dict(
        db.execute("SELECT * FROM software_licences WHERE order_id = ?", (order["id"],)).fetchone()
    )
    if not licence:
        return redirect(url_for("public.checkout_page", order_code=order["order_code"]))

    tx = row_to_dict(
        db.execute(
            "SELECT * FROM payment_transactions WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (order["id"],),
        ).fetchone()
    ) or {}
    email_log = row_to_dict(
        db.execute(
            "SELECT * FROM email_logs WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (order["id"],),
        ).fetchone()
    ) or {}
    activations = [
        row_to_dict(r)
        for r in db.execute(
            "SELECT * FROM licence_activations WHERE licence_id = ? ORDER BY activated_at DESC",
            (licence["id"],),
        ).fetchall()
    ]

    order["amount_inr"] = round(order["amount_paise"] / 100.0, 2)
    return render_template(
        "success.html",
        order=order,
        licence=licence,
        transaction=tx,
        email_log=email_log,
        activations=activations,
    )


@public_bp.post("/api/licences/activate")
def activate_licence_api():
    """Workstation activation endpoint for testing demo licence activation tracking."""
    data = request.get_json(silent=True) or {}
    licence_key = str(data.get("licence_key") or "").strip().upper()
    machine_fp = str(data.get("machine_fingerprint") or "").strip()
    device_label = str(data.get("device_label") or "Workstation").strip()
    os_version = str(data.get("os_version") or "MintBug OS 3.0").strip()

    ok, message, activation = record_licence_activation(
        get_db(),
        licence_key=licence_key,
        machine_fingerprint=machine_fp,
        device_label=device_label,
        os_version=os_version,
        ip_address=request.remote_addr or "",
    )
    return jsonify({"ok": ok, "message": message, "activation": activation}), (200 if ok else 400)
