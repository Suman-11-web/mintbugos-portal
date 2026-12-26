"""Protected Stealth Admin Dashboard & Licence Management routes.

Mounted dynamically at Config.ADMIN_URL_PREFIX (never linked on public pages).
"""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from app.auth import (
    admin_required,
    authenticate_admin,
    current_admin,
    logout_admin,
    require_csrf,
    verify_csrf_token,
)
from app.db import db_transaction, get_db, row_to_dict
from app.licensing import record_licence_activation, update_licence_status

admin_bp = Blueprint("admin", __name__)


@admin_bp.get("/login")
def login_page():
    if current_admin():
        return redirect(url_for("admin.dashboard"))
    return render_template("admin_login.html", error=None)


@admin_bp.post("/login")
def login_submit():
    if not verify_csrf_token(request.form.get("csrf_token")):
        return render_template("admin_login.html", error="Session expired. Please refresh and try again."), 403

    email = request.form.get("email", "")
    password = request.form.get("password", "")
    admin = authenticate_admin(email, password)
    if not admin:
        return render_template("admin_login.html", error="Invalid administrator email or password."), 401

    prefix = current_app.config.get("ADMIN_URL_PREFIX", "/mb-ops-7x9k")
    next_url = request.form.get("next") or request.args.get("next") or url_for("admin.dashboard")
    if not next_url.startswith(prefix):
        next_url = url_for("admin.dashboard")
    return redirect(next_url)


@admin_bp.post("/logout")
@admin_required
@require_csrf
def logout():
    logout_admin()
    return redirect(url_for("admin.login_page"))


@admin_bp.get("")
@admin_bp.get("/")
@admin_required
def dashboard():
    return render_template("admin_dashboard.html", admin=current_admin())


@admin_bp.get("/api/overview")
@admin_required
def api_overview():
    db = get_db()
    q = (request.args.get("q") or "").strip().lower()
    status_filter = (request.args.get("status") or "all").strip().lower()
    licence_status_filter = (request.args.get("licence_status") or "all").strip().lower()

    metrics_row = db.execute(
        """
        SELECT
            COUNT(*) AS total_orders,
            SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS successful_payments,
            SUM(CASE WHEN status IN ('pending', 'verifying') THEN 1 ELSE 0 END) AS pending_payments,
            SUM(CASE WHEN status IN ('failed', 'cancelled', 'expired') THEN 1 ELSE 0 END) AS failed_orders,
            COALESCE(SUM(CASE WHEN status = 'paid' THEN amount_paise ELSE 0 END), 0) AS verified_revenue_paise
        FROM orders
        """
    ).fetchone()

    lic_metrics = db.execute(
        """
        SELECT
            COUNT(*) AS generated_licences,
            SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active_licences,
            COALESCE(SUM(activation_count), 0) AS total_activations
        FROM software_licences
        """
    ).fetchone()

    customer_count = db.execute("SELECT COUNT(*) AS cnt FROM customers").fetchone()["cnt"]

    order_where = ["1 = 1"]
    order_params: list = []
    if status_filter != "all":
        order_where.append("o.status = ?")
        order_params.append(status_filter)
    if q:
        like = f"%{q}%"
        order_where.append(
            """(
                LOWER(o.order_code) LIKE ? OR
                LOWER(c.full_name) LIKE ? OR
                LOWER(c.email) LIKE ? OR
                LOWER(COALESCE(tx.utr, '')) LIKE ? OR
                LOWER(COALESCE(tx.gateway_reference, '')) LIKE ? OR
                LOWER(COALESCE(l.licence_key, '')) LIKE ?
            )"""
        )
        order_params.extend([like] * 6)

    orders_rows = db.execute(
        f"""
        SELECT
            o.id, o.order_code, o.amount_paise, o.currency, o.status, o.payment_mode,
            o.paid_at, o.created_at,
            c.full_name AS customer_name, c.email AS customer_email, c.phone AS customer_phone,
            c.organization AS customer_organization,
            p.name AS product_name,
            tx.gateway_reference, tx.utr, tx.method, tx.status AS tx_status,
            tx.verification_source, tx.payer_name, tx.payer_app,
            l.licence_key, l.status AS licence_status
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        JOIN products p ON p.id = o.product_id
        LEFT JOIN payment_transactions tx ON tx.id = (
            SELECT id FROM payment_transactions WHERE order_id = o.id ORDER BY id DESC LIMIT 1
        )
        LEFT JOIN software_licences l ON l.order_id = o.id
        WHERE {' AND '.join(order_where)}
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT 200
        """,
        order_params,
    ).fetchall()
    orders = []
    for r in orders_rows:
        item = row_to_dict(r) or {}
        item["amount_inr"] = round((item.get("amount_paise") or 0) / 100.0, 2)
        orders.append(item)

    lic_where = ["1 = 1"]
    lic_params: list = []
    if licence_status_filter != "all":
        lic_where.append("l.status = ?")
        lic_params.append(licence_status_filter)
    if q:
        like = f"%{q}%"
        lic_where.append(
            """(
                LOWER(l.licence_key) LIKE ? OR
                LOWER(c.full_name) LIKE ? OR
                LOWER(c.email) LIKE ? OR
                LOWER(o.order_code) LIKE ?
            )"""
        )
        lic_params.extend([like] * 4)

    lic_rows = db.execute(
        f"""
        SELECT
            l.*, o.order_code, c.full_name AS customer_name, c.email AS customer_email
        FROM software_licences l
        JOIN orders o ON o.id = l.order_id
        JOIN customers c ON c.id = l.customer_id
        WHERE {' AND '.join(lic_where)}
        ORDER BY l.issued_at DESC, l.id DESC
        LIMIT 200
        """,
        lic_params,
    ).fetchall()
    licences = []
    for r in lic_rows:
        lic = row_to_dict(r) or {}
        acts = db.execute(
            """
            SELECT id, machine_fingerprint, device_label, os_version, status, activated_at
            FROM licence_activations
            WHERE licence_id = ?
            ORDER BY activated_at DESC
            """,
            (lic["id"],),
        ).fetchall()
        lic["activations"] = [row_to_dict(a) for a in acts]
        licences.append(lic)

    cust_where = ["1 = 1"]
    cust_params: list = []
    if q:
        like = f"%{q}%"
        cust_where.append(
            "(LOWER(c.full_name) LIKE ? OR LOWER(c.email) LIKE ? OR LOWER(c.organization) LIKE ?)"
        )
        cust_params.extend([like] * 3)

    customer_rows = db.execute(
        f"""
        SELECT
            c.id, c.full_name, c.email, c.phone, c.organization, c.created_at,
            COUNT(DISTINCT o.id) AS order_count,
            SUM(CASE WHEN o.status = 'paid' THEN 1 ELSE 0 END) AS paid_orders,
            COUNT(DISTINCT l.id) AS licence_count
        FROM customers c
        LEFT JOIN orders o ON o.customer_id = c.id
        LEFT JOIN software_licences l ON l.customer_id = c.id
        WHERE {' AND '.join(cust_where)}
        GROUP BY c.id
        ORDER BY c.created_at DESC
        LIMIT 200
        """,
        cust_params,
    ).fetchall()
    customers = [row_to_dict(r) for r in customer_rows]

    email_rows = db.execute(
        """
        SELECT e.id, e.recipient_email, e.subject, e.delivery_mode, e.status,
               e.body_preview, e.error_message, e.created_at, o.order_code
        FROM email_logs e
        LEFT JOIN orders o ON o.id = e.order_id
        ORDER BY e.created_at DESC
        LIMIT 50
        """
    ).fetchall()
    emails = [row_to_dict(r) for r in email_rows]

    return jsonify(
        {
            "ok": True,
            "metrics": {
                "total_orders": metrics_row["total_orders"] or 0,
                "successful_payments": metrics_row["successful_payments"] or 0,
                "pending_payments": metrics_row["pending_payments"] or 0,
                "failed_orders": metrics_row["failed_orders"] or 0,
                "generated_licences": lic_metrics["generated_licences"] or 0,
                "active_licences": lic_metrics["active_licences"] or 0,
                "total_activations": lic_metrics["total_activations"] or 0,
                "total_customers": customer_count,
                "verified_revenue_inr": round((metrics_row["verified_revenue_paise"] or 0) / 100.0, 2),
            },
            "orders": orders,
            "licences": licences,
            "customers": customers,
            "emails": emails,
        }
    )


@admin_bp.post("/api/licences/<int:licence_id>/status")
@admin_required
@require_csrf
def api_update_licence_status(licence_id: int):
    body = request.get_json(silent=True) or {}
    new_status = str(body.get("status") or "").strip().lower()
    reason = str(body.get("reason") or "").strip()
    try:
        updated = update_licence_status(get_db(), licence_id, new_status, reason)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if not updated:
        return jsonify({"ok": False, "error": "Licence not found."}), 404
    return jsonify({"ok": True, "licence": updated})


@admin_bp.post("/api/licences/<int:licence_id>/activate")
@admin_required
@require_csrf
def api_admin_record_activation(licence_id: int):
    db = get_db()
    lic = db.execute("SELECT licence_key FROM software_licences WHERE id = ?", (licence_id,)).fetchone()
    if not lic:
        return jsonify({"ok": False, "error": "Licence not found."}), 404

    body = request.get_json(silent=True) or {}
    machine_fp = str(body.get("machine_fingerprint") or "").strip()
    device_label = str(body.get("device_label") or "Verified Workstation").strip()
    os_version = str(body.get("os_version") or "MintBug OS 3.0").strip()

    ok, msg, activation = record_licence_activation(
        db,
        licence_key=lic["licence_key"],
        machine_fingerprint=machine_fp,
        device_label=device_label,
        os_version=os_version,
        ip_address=request.remote_addr or "",
    )
    return jsonify({"ok": ok, "message": msg, "activation": activation}), (200 if ok else 400)


@admin_bp.delete("/api/orders/<int:order_id>")
@admin_required
@require_csrf
def api_delete_order(order_id: int):
    """Atomically delete an order and its linked licence, transactions, emails, webhooks, and orphan customer."""
    db = get_db()
    order = db.execute(
        "SELECT id, order_code, customer_id FROM orders WHERE id = ?", (order_id,)
    ).fetchone()
    if not order:
        return jsonify({"ok": False, "error": "Order not found."}), 404

    order_code = order["order_code"]
    customer_id = order["customer_id"]

    with db_transaction(db):
        db.execute("DELETE FROM software_licences WHERE order_id = ?", (order_id,))
        db.execute("DELETE FROM payment_transactions WHERE order_id = ?", (order_id,))
        db.execute("DELETE FROM email_logs WHERE order_id = ?", (order_id,))
        db.execute("DELETE FROM webhook_events WHERE order_code = ?", (order_code,))
        db.execute("DELETE FROM orders WHERE id = ?", (order_id,))

        remaining = db.execute(
            "SELECT COUNT(*) AS cnt FROM orders WHERE customer_id = ?", (customer_id,)
        ).fetchone()["cnt"]
        if remaining == 0:
            db.execute("DELETE FROM customers WHERE id = ?", (customer_id,))

    return jsonify({"ok": True, "deleted_order_code": order_code})
