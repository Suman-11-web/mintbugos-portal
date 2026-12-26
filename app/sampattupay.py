"""Authentic SampattuPay server-side client and HMAC-SHA256 webhook verifier.

Uses only verified SampattuPay endpoints documented in PAYLOOM_CLIENT_INTEGRATION_GUIDE.md
and implemented in django_backend/payloom_core/urls.py:
- POST {api_base}/api/checkout/sessions
- GET  {api_base}/api/orders/status/{status_token}
- GET  {api_base}/api/checkout/sessions/{session_token}
- Embed SDK script: {api_base}/payment.js (PaymentGateway.pay)
- Signed webhooks: X-PayLoom-Signature and X-PayLoom-Signature-V2
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


PLACEHOLDER_MARKERS = ("replace_with", "your_", "example", "changeme")


def is_configured_credential(value: str) -> bool:
    cleaned = (value or "").strip()
    if len(cleaned) < 12:
        return False
    lowered = cleaned.lower()
    return not any(marker in lowered for marker in PLACEHOLDER_MARKERS)


@dataclass
class SampattuPayConfig:
    api_key: str
    webhook_secret: str
    api_base: str
    frontend_base: str
    mode: str = "test"

    @property
    def sdk_url(self) -> str:
        return f"{self.api_base.rstrip('/')}/payment.js"

    @property
    def has_public_key(self) -> bool:
        return is_configured_credential(self.api_key)

    @property
    def has_webhook_secret(self) -> bool:
        return is_configured_credential(self.webhook_secret)

    @property
    def server_sessions_ready(self) -> bool:
        return self.has_public_key and self.has_webhook_secret


class SampattuPayClient:
    """Server-to-server HTTP client for SampattuPay Checkout Sessions & Status Verification."""

    def __init__(self, cfg: SampattuPayConfig, timeout: int = 12) -> None:
        self.cfg = cfg
        self.timeout = timeout

    def create_checkout_session(
        self,
        *,
        order_code: str,
        amount_paise: int,
        title: str,
        description: str,
        customer_name: str,
        customer_email: str,
        customer_phone: str = "",
        expires_in_minutes: int = 30,
    ) -> dict[str, Any]:
        """Call POST /api/checkout/sessions with server-locked amount in paise."""
        if not self.cfg.server_sessions_ready:
            return {
                "ok": False,
                "configured": False,
                "error": (
                    "SampattuPay API key or webhook signing secret is not configured in .env. "
                    "Set SAMPATTUPAY_API_KEY and SAMPATTUPAY_WEBHOOK_SECRET to create live/test checkout sessions."
                ),
            }

        url = f"{self.cfg.api_base.rstrip('/')}/api/checkout/sessions"
        payload = {
            "merchant_order_id": order_code,
            "amount_paise": int(amount_paise),
            "currency": "INR",
            "title": title,
            "description": description,
            "customer_name": customer_name,
            "customer_email": customer_email,
            "customer_phone": customer_phone,
            "language": "en",
            "expires_in_minutes": expires_in_minutes,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-PayLoom-Api-Key": self.cfg.api_key,
            "X-PayLoom-Secret": self.cfg.webhook_secret,
            "Idempotency-Key": order_code,
            "User-Agent": "MintBugPro-Portal/1.0",
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                session_obj = body.get("session") or {}
                return {
                    "ok": True,
                    "configured": True,
                    "reused": bool(body.get("reused")),
                    "session_token": session_obj.get("session_token", ""),
                    "status_token": session_obj.get("status_token", ""),
                    "checkout_url": body.get("checkout_url", ""),
                    "status_url": body.get("status_url", ""),
                    "session": session_obj,
                }
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(err_body)
                msg = err_json.get("error") or err_body
            except Exception:
                msg = err_body or str(exc)
            return {"ok": False, "configured": True, "status_code": exc.code, "error": msg}
        except Exception as exc:
            return {"ok": False, "configured": True, "error": f"Gateway unreachable: {exc}"}

    def fetch_order_status(self, status_token: str) -> dict[str, Any]:
        """Server-to-server verification via GET /api/orders/status/<status_token>."""
        token = (status_token or "").strip()
        if not token:
            return {"ok": False, "error": "Missing SampattuPay status token."}

        url = f"{self.cfg.api_base.rstrip('/')}/api/orders/status/{token}"
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "MintBugPro-Portal/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                return {"ok": True, "data": body, "order": body.get("order") or {}}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            return {"ok": False, "status_code": exc.code, "error": err_body or str(exc)}
        except Exception as exc:
            return {"ok": False, "error": f"Status verification failed: {exc}"}

    def fetch_session_detail(self, session_token: str) -> dict[str, Any]:
        """Server-to-server verification via GET /api/checkout/sessions/<session_token>."""
        token = (session_token or "").strip()
        if not token:
            return {"ok": False, "error": "Missing SampattuPay session token."}

        url = f"{self.cfg.api_base.rstrip('/')}/api/checkout/sessions/{token}"
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "MintBugPro-Portal/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                return {"ok": True, "data": body, "session": body.get("session") or {}}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            return {"ok": False, "status_code": exc.code, "error": err_body or str(exc)}
        except Exception as exc:
            return {"ok": False, "error": f"Session lookup failed: {exc}"}


def verify_webhook_signature(
    *,
    raw_body: bytes,
    signing_secret: str,
    sig_v1: str | None = None,
    sig_v2: str | None = None,
    timestamp_header: str | None = None,
    max_skew_seconds: int = 300,
) -> tuple[bool, str]:
    """Verify SampattuPay HMAC-SHA256 webhook signature (V2 replay-safe preferred, V1 fallback)."""
    if not signing_secret:
        return False, "Webhook signing secret is not configured on the server."

    secret_bytes = signing_secret.encode("utf-8")

    # Prefer replay-safe V2 signature when timestamp + V2 header are both present
    if sig_v2 and timestamp_header:
        try:
            ts_int = int(timestamp_header.strip())
        except ValueError:
            return False, "Invalid X-PayLoom-Timestamp header."
        if abs(int(time.time()) - ts_int) > max_skew_seconds:
            return False, "Webhook timestamp outside allowed replay window."
        signed_payload = f"{timestamp_header.strip()}.".encode("utf-8") + raw_body
        expected_v2 = hmac.new(secret_bytes, signed_payload, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_v2, sig_v2.strip()):
            return True, "verified_v2"
        return False, "Invalid X-PayLoom-Signature-V2."

    if sig_v1:
        expected_v1 = hmac.new(secret_bytes, raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_v1, sig_v1.strip()):
            return True, "verified_v1"
        return False, "Invalid X-PayLoom-Signature."

    return False, "Missing SampattuPay signature header."


def is_server_payment_verified(session_or_order: dict[str, Any], allowed_mode: str = "test") -> bool:
    """Strictly determine whether a SampattuPay server object proves a verified payment."""
    if not isinstance(session_or_order, dict):
        return False

    status = str(session_or_order.get("status") or "").strip().lower()
    recon = str(session_or_order.get("reconciliation_status") or "").strip().upper()
    fulfilment_auth = bool(session_or_order.get("fulfilment_authorized"))
    mode = str(session_or_order.get("mode") or allowed_mode).strip().lower()

    if allowed_mode == "live" and mode != "live":
        return False

    return fulfilment_auth or status in {"paid", "approved", "confirmed"} or recon == "SUCCESS"
