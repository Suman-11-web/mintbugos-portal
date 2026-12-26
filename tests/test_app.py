"""Automated test suite for MintBug OS Pro Commerce & Licence Delivery."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import create_app
from app.db import connect_db


TEST_WEBHOOK_SECRET = "whsec_live_mintbug_portal_secret_9876543210"
TEST_ADMIN_EMAIL = "admin@mintbugos.in"
TEST_ADMIN_PASSWORD = "SuperStrongAdminPassword!2026"
STEALTH_ADMIN_PREFIX = "/mb-ops-7x9k"


@pytest.fixture
def client(tmp_path: Path):
    db_file = tmp_path / "test_mintbug.db"
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "pytest-secret-key-at-least-thirty-two-bytes-long",
            "DATABASE_PATH": str(db_file),
            "ADMIN_URL_PREFIX": STEALTH_ADMIN_PREFIX,
            "ADMIN_EMAIL": TEST_ADMIN_EMAIL,
            "ADMIN_PASSWORD": TEST_ADMIN_PASSWORD,
            "ADMIN_NAME": "MintBug Admin",
            "LICENCE_KEY_PREFIX": "MBPRO",
            "OS_AMOUNT_PAISE": 149900,
            "SAMPATTUPAY_API_KEY": "pk_live_mintbug_prod_key_1234567890",
            "SAMPATTUPAY_WEBHOOK_SECRET": TEST_WEBHOOK_SECRET,
            "SAMPATTUPAY_API_BASE": "http://localhost:4000",
            "SAMPATTUPAY_MODE": "live",
            "SMTP_HOST": "",
            "SMTP_USER": "",
            "SMTP_PASS": "",
        }
    )
    with app.test_client() as c:
        yield c


def _sign_webhook_v2(raw_bytes: bytes, secret: str, ts: int | None = None) -> tuple[str, str]:
    timestamp = str(ts if ts is not None else int(time.time()))
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + raw_bytes,
        hashlib.sha256,
    ).hexdigest()
    return timestamp, sig


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert m, "CSRF token not found in HTML form"
    return m.group(1)


def _login_admin(client) -> str:
    resp = client.get(f"{STEALTH_ADMIN_PREFIX}/login")
    assert resp.status_code == 200
    csrf = _extract_csrf(resp.get_data(as_text=True))
    post_resp = client.post(
        f"{STEALTH_ADMIN_PREFIX}/login",
        data={
            "csrf_token": csrf,
            "email": TEST_ADMIN_EMAIL,
            "password": TEST_ADMIN_PASSWORD,
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302
    dash = client.get(STEALTH_ADMIN_PREFIX)
    assert dash.status_code == 200
    m = re.search(r'csrfToken:\s*"([^"]+)"', dash.get_data(as_text=True))
    assert m, "Admin dashboard JS csrfToken not found"
    return m.group(1)


def test_database_schema_and_pragmas(tmp_path: Path):
    db_file = tmp_path / "schema_check.db"
    create_app({"TESTING": True, "DATABASE_PATH": str(db_file), "OS_AMOUNT_PAISE": 149900})
    conn = connect_db(str(db_file))
    try:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        expected = {
            "admin_users",
            "customers",
            "products",
            "orders",
            "payment_transactions",
            "software_licences",
            "licence_activations",
            "webhook_events",
            "email_logs",
        }
        assert expected.issubset(tables)
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
        prod = conn.execute(
            "SELECT name, price_paise FROM products WHERE sku = 'MINTBUG-PRO-LIFETIME'"
        ).fetchone()
        assert prod["name"] == "MintBug Pro"
        assert prod["price_paise"] == 149900
    finally:
        conn.close()


def test_public_homepage_hides_admin_secrets_and_defaults_to_light_theme(client):
    home = client.get("/")
    assert home.status_code == 200
    html = home.get_data(as_text=True)

    # Light theme default + Daylight/Obsidian switcher
    assert 'data-theme="light"' in html
    assert "theme-toggle-btn" in html
    assert "MintBug Pro" in html
    assert "1,499" in html

    # Strictly zero admin, secret, webhook, or demo leaks on public homepage
    forbidden = [
        STEALTH_ADMIN_PREFIX,
        "/admin",
        "Admin Login",
        "Admin Console",
        "SAMPATTUPAY_WEBHOOK_SECRET",
        "/api/webhooks/sampattupay",
        TEST_WEBHOOK_SECRET,
        "MBPRO-DEMO",
        "Demo Environment",
    ]
    for token in forbidden:
        assert token not in html, f"Forbidden internal string leaked on homepage: {token}"

    # Default /admin routes must return 404 (stealth routing active)
    assert client.get("/admin").status_code == 404
    assert client.get("/admin/login").status_code == 404


def test_frontend_callback_hint_cannot_mark_paid_or_issue_licence(client):
    order_res = client.post(
        "/api/orders",
        json={"full_name": "Neha Verma", "email": "neha@example.in"},
    )
    assert order_res.status_code == 201
    order_code = order_res.get_json()["order_code"]

    chk = client.get(f"/checkout/{order_code}")
    assert chk.status_code == 200
    chk_html = chk.get_data(as_text=True)
    assert TEST_WEBHOOK_SECRET not in chk_html
    assert STEALTH_ADMIN_PREFIX not in chk_html
    assert "/api/webhooks/sampattupay" not in chk_html

    hint_res = client.post(
        f"/api/orders/{order_code}/client-hint",
        json={"reference_code": "PLM-FAKE1234", "utr": "123456789012"},
    )
    assert hint_res.status_code == 200
    assert hint_res.get_json()["verified"] is False
    assert hint_res.get_json()["status"] == "verifying"

    bypass = client.get(f"/success/{order_code}", follow_redirects=False)
    assert bypass.status_code == 302
    assert f"/checkout/{order_code}" in bypass.headers["Location"]


def test_webhook_security_and_real_licence_delivery(client):
    order_res = client.post(
        "/api/orders",
        json={
            "full_name": "Aarav Sharma",
            "email": "aarav@gentix.in",
            "organization": "Gentix Labs",
        },
    )
    order_code = order_res.get_json()["order_code"]

    payload = {
        "event": "payment.approved",
        "event_id": "evt_live_verified_001",
        "mode": "live",
        "order_id": order_code,
        "reference_code": "PLM-9A8B7C6D",
        "utr": "432698765432",
        "method": "upi",
        "amount": 1499.0,
        "currency": "INR",
        "matched_payer": "Aarav Sharma",
        "matched_source": "PhonePe",
    }
    raw = json.dumps(payload).encode("utf-8")

    # Invalid signature rejected
    bad_resp = client.post(
        "/api/webhooks/sampattupay",
        data=raw,
        content_type="application/json",
        headers={"X-PayLoom-Signature": "deadbeef", "X-PayLoom-Event": "payment.approved"},
    )
    assert bad_resp.status_code == 401

    # Tampered amount rejected
    tampered = dict(payload, event_id="evt_tampered_001", amount=1.0)
    raw_tampered = json.dumps(tampered).encode("utf-8")
    ts_t, sig_t = _sign_webhook_v2(raw_tampered, TEST_WEBHOOK_SECRET)
    tampered_resp = client.post(
        "/api/webhooks/sampattupay",
        data=raw_tampered,
        content_type="application/json",
        headers={
            "X-PayLoom-Event": "payment.approved",
            "X-PayLoom-Event-Id": "evt_tampered_001",
            "X-PayLoom-Timestamp": ts_t,
            "X-PayLoom-Signature-V2": sig_t,
            "X-PayLoom-Mode": "live",
        },
    )
    assert tampered_resp.status_code == 400

    # Valid V2 signed webhook verifies payment & issues real MBPRO-XXXX-XXXX-XXXX-XXXX key
    ts, sig = _sign_webhook_v2(raw, TEST_WEBHOOK_SECRET)
    ok_resp = client.post(
        "/api/webhooks/sampattupay",
        data=raw,
        content_type="application/json",
        headers={
            "X-PayLoom-Event": "payment.approved",
            "X-PayLoom-Event-Id": "evt_live_verified_001",
            "X-PayLoom-Timestamp": ts,
            "X-PayLoom-Signature-V2": sig,
            "X-PayLoom-Mode": "live",
        },
    )
    assert ok_resp.status_code == 200
    ok_json = ok_resp.get_json()
    assert ok_json["ok"] is True
    assert ok_json["status"] == "paid"
    licence_key = ok_json["licence_key"]
    assert licence_key.startswith("MBPRO-")
    assert "DEMO" not in licence_key

    # Idempotency check
    dup_resp = client.post(
        "/api/webhooks/sampattupay",
        data=raw,
        content_type="application/json",
        headers={
            "X-PayLoom-Event": "payment.approved",
            "X-PayLoom-Event-Id": "evt_live_verified_001",
            "X-PayLoom-Timestamp": ts,
            "X-PayLoom-Signature-V2": sig,
            "X-PayLoom-Mode": "live",
        },
    )
    assert dup_resp.status_code == 200
    assert dup_resp.get_json()["duplicate"] is True

    # Success page unlocks without admin links
    success_resp = client.get(f"/success/{order_code}")
    assert success_resp.status_code == 200
    success_html = success_resp.get_data(as_text=True)
    assert licence_key in success_html
    assert STEALTH_ADMIN_PREFIX not in success_html

    # 3-seat activation limit enforced
    for idx in range(1, 4):
        act = client.post(
            "/api/licences/activate",
            json={
                "licence_key": licence_key,
                "machine_fingerprint": f"HW-FP-00{idx}",
                "device_label": f"Workstation-{idx}",
            },
        )
        assert act.status_code == 200
        assert act.get_json()["ok"] is True

    fourth = client.post(
        "/api/licences/activate",
        json={
            "licence_key": licence_key,
            "machine_fingerprint": "HW-FP-004",
            "device_label": "Workstation-4",
        },
    )
    assert fourth.status_code == 400


def test_stealth_admin_auth_and_licence_management(client):
    assert client.get(STEALTH_ADMIN_PREFIX, follow_redirects=False).status_code == 302
    assert client.get(f"{STEALTH_ADMIN_PREFIX}/api/overview").status_code == 401

    order_code = client.post(
        "/api/orders",
        json={"full_name": "Riya Menon", "email": "riya@studio.in"},
    ).get_json()["order_code"]

    payload = {
        "event": "payment.approved",
        "event_id": "evt_admin_live_001",
        "mode": "live",
        "order_id": order_code,
        "reference_code": "PLM-LIVE001",
        "amount": 1499.0,
        "currency": "INR",
    }
    raw = json.dumps(payload).encode("utf-8")
    ts, sig = _sign_webhook_v2(raw, TEST_WEBHOOK_SECRET)
    client.post(
        "/api/webhooks/sampattupay",
        data=raw,
        content_type="application/json",
        headers={
            "X-PayLoom-Event": "payment.approved",
            "X-PayLoom-Event-Id": "evt_admin_live_001",
            "X-PayLoom-Timestamp": ts,
            "X-PayLoom-Signature-V2": sig,
            "X-PayLoom-Mode": "live",
        },
    )

    csrf_token = _login_admin(client)
    overview = client.get(f"{STEALTH_ADMIN_PREFIX}/api/overview?q=riya")
    assert overview.status_code == 200
    data = overview.get_json()
    assert data["metrics"]["total_orders"] == 1
    assert data["metrics"]["successful_payments"] == 1
    assert data["metrics"]["generated_licences"] == 1
    licence_id = data["licences"][0]["id"]

    # Missing CSRF blocked
    assert client.post(
        f"{STEALTH_ADMIN_PREFIX}/api/licences/{licence_id}/status",
        json={"status": "suspended"},
    ).status_code == 403

    # Valid CSRF succeeds
    suspend = client.post(
        f"{STEALTH_ADMIN_PREFIX}/api/licences/{licence_id}/status",
        json={"status": "suspended"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert suspend.status_code == 200
    assert suspend.get_json()["licence"]["status"] == "suspended"
