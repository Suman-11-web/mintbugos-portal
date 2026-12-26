"""Admin authentication, CSRF protection, and backend authorization guards."""

from __future__ import annotations

import hmac
import secrets
from functools import wraps
from typing import Any, Callable

from flask import current_app, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash

from app.db import db_transaction, get_db, row_to_dict, utc_now


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf_token(submitted: str | None) -> bool:
    expected = session.get("_csrf_token") or ""
    candidate = (submitted or "").strip()
    if not expected or not candidate:
        return False
    return hmac.compare_digest(expected, candidate)


def current_admin() -> dict[str, Any] | None:
    admin_id = session.get("admin_user_id")
    if not admin_id:
        return None
    db = get_db()
    row = db.execute(
        """
        SELECT id, email, full_name, role, is_active, last_login_at, created_at
        FROM admin_users
        WHERE id = ? AND is_active = 1
        """,
        (admin_id,),
    ).fetchone()
    if not row:
        session.pop("admin_user_id", None)
        return None
    return row_to_dict(row)


def authenticate_admin(email: str, password: str) -> dict[str, Any] | None:
    normalized = (email or "").strip().lower()
    if not normalized or not password:
        return None
    db = get_db()
    row = db.execute(
        """
        SELECT id, email, full_name, password_hash, role, is_active
        FROM admin_users
        WHERE email = ? AND is_active = 1
        """,
        (normalized,),
    ).fetchone()
    if not row:
        return None
    if not check_password_hash(row["password_hash"], password):
        return None

    now = utc_now()
    with db_transaction(db):
        db.execute(
            "UPDATE admin_users SET last_login_at = ?, updated_at = ? WHERE id = ?",
            (now, now, row["id"]),
        )

    session.clear()
    session.permanent = True
    session["admin_user_id"] = row["id"]
    session["admin_role"] = row["role"]
    session["_csrf_token"] = secrets.token_urlsafe(32)
    return {
        "id": row["id"],
        "email": row["email"],
        "full_name": row["full_name"],
        "role": row["role"],
    }


def logout_admin() -> None:
    session.clear()


def _is_admin_api_request() -> bool:
    prefix = current_app.config.get("ADMIN_URL_PREFIX", "/mb-ops-7x9k")
    return request.path.startswith(f"{prefix}/api/") or request.is_json


def admin_required(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Protect stealth admin HTML views and JSON API routes with backend session verification."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        admin = current_admin()
        if not admin:
            if _is_admin_api_request():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            return redirect(url_for("admin.login_page", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def require_csrf(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Validate CSRF token on mutating admin routes (JSON header or form field)."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        submitted = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        if not verify_csrf_token(submitted):
            if _is_admin_api_request():
                return jsonify({"ok": False, "error": "Invalid or missing CSRF token."}), 403
            return redirect(url_for("admin.login_page"))
        return fn(*args, **kwargs)

    return wrapper
