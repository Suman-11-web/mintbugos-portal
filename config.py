"""Application configuration loaded strictly from environment variables."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _normalize_prefix(raw: str | None, fallback: str = "/mb-ops-7x9k") -> str:
    cleaned = (raw or fallback).strip()
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    cleaned = cleaned.rstrip("/")
    return cleaned or fallback


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or "change-this-to-a-strong-random-32-byte-secret"
    FLASK_ENV = os.environ.get("FLASK_ENV", "production")
    DEBUG = _as_bool(os.environ.get("FLASK_DEBUG"), False)
    PORT = int(os.environ.get("PORT", "5050"))

    # Database
    _raw_db = os.environ.get("DATABASE_PATH", "data/mintbug_commerce.db")
    DATABASE_PATH = str((BASE_DIR / _raw_db).resolve()) if not Path(_raw_db).is_absolute() else _raw_db

    # Stealth Admin Route Prefix (kept private — never linked on public pages)
    ADMIN_URL_PREFIX = _normalize_prefix(os.environ.get("ADMIN_URL_PREFIX"), "/mb-ops-7x9k")

    # Session Cookie Hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = FLASK_ENV == "production" and not DEBUG
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 8  # 8 hours

    # Admin Bootstrap Credentials
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@mintbugos.in").strip().lower()
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "ChangeMeNow!2026")
    ADMIN_NAME = os.environ.get("ADMIN_NAME", "MintBug Administrator").strip()

    # Licence Key Configuration
    LICENCE_KEY_PREFIX = (os.environ.get("LICENCE_KEY_PREFIX", "MBPRO").strip().upper() or "MBPRO")

    # MintBug Pro Price in INR (set OSamount=1 for live ₹1 verification, then OSamount=1499)
    _raw_os_amount = (os.environ.get("OSamount") or os.environ.get("OS_AMOUNT") or "1499").strip()
    try:
        _parsed_inr = float(_raw_os_amount)
        OS_AMOUNT_PAISE = int(round(_parsed_inr * 100)) if _parsed_inr > 0 else 149900
    except ValueError:
        OS_AMOUNT_PAISE = 149900
    OS_AMOUNT_INR = round(OS_AMOUNT_PAISE / 100.0, 2)

    # SampattuPay Integration (Public key vs Server-only secret)
    SAMPATTUPAY_API_KEY = os.environ.get("SAMPATTUPAY_API_KEY", "").strip()
    SAMPATTUPAY_WEBHOOK_SECRET = os.environ.get("SAMPATTUPAY_WEBHOOK_SECRET", "").strip()
    SAMPATTUPAY_API_BASE = os.environ.get(
        "SAMPATTUPAY_API_BASE", "https://payloom.pythonanywhere.com"
    ).rstrip("/")
    SAMPATTUPAY_FRONTEND_BASE = os.environ.get(
        "SAMPATTUPAY_FRONTEND_BASE", "https://sampattupay.thesuman.in"
    ).rstrip("/")
    SAMPATTUPAY_MODE = (
        "test" if os.environ.get("SAMPATTUPAY_MODE", "live").strip().lower() == "test" else "live"
    )

    # SMTP Email Delivery Settings
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USER = os.environ.get("SMTP_USER", "").strip()
    SMTP_PASS = os.environ.get("SMTP_PASS", "").strip()
    SMTP_FROM = os.environ.get("SMTP_FROM", "MintBug OS Licensing <licensing@mintbugos.in>").strip()
    SMTP_USE_TLS = _as_bool(os.environ.get("SMTP_USE_TLS"), True)
