"""SQLite3 database layer with WAL optimization, supersede-safe schema management,
strict foreign keys, covering indexes, and atomic transaction helpers."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'superadmin' CHECK (role IN ('superadmin', 'operator', 'auditor')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    last_login_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone TEXT DEFAULT '',
    organization TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    tagline TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    price_paise INTEGER NOT NULL CHECK (price_paise >= 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    billing_type TEXT NOT NULL DEFAULT 'one_time' CHECK (billing_type IN ('one_time', 'subscription')),
    max_activations INTEGER NOT NULL DEFAULT 3 CHECK (max_activations >= 1),
    features_json TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'verifying', 'paid', 'failed', 'cancelled', 'expired', 'refunded')
    ),
    payment_mode TEXT NOT NULL DEFAULT 'test' CHECK (payment_mode IN ('test', 'live')),
    sampattupay_session_token TEXT DEFAULT '',
    sampattupay_status_token TEXT DEFAULT '',
    sampattupay_checkout_url TEXT DEFAULT '',
    sampattupay_status_url TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    paid_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    gateway TEXT NOT NULL DEFAULT 'sampattupay',
    gateway_reference TEXT DEFAULT '',
    gateway_session_token TEXT DEFAULT '',
    utr TEXT DEFAULT '',
    method TEXT NOT NULL DEFAULT 'upi',
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    status TEXT NOT NULL DEFAULT 'initiated' CHECK (
        status IN ('initiated', 'pending_verification', 'verified', 'failed', 'rejected', 'expired')
    ),
    verification_source TEXT NOT NULL DEFAULT 'unverified',
    payer_name TEXT DEFAULT '',
    payer_app TEXT DEFAULT '',
    raw_payload_json TEXT NOT NULL DEFAULT '{}',
    verified_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS software_licences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    licence_key TEXT NOT NULL UNIQUE,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id) ON DELETE RESTRICT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    edition TEXT NOT NULL DEFAULT 'MintBug Pro',
    is_demo_key INTEGER NOT NULL DEFAULT 1 CHECK (is_demo_key IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'revoked', 'expired')),
    max_activations INTEGER NOT NULL DEFAULT 3 CHECK (max_activations >= 1),
    activation_count INTEGER NOT NULL DEFAULT 0 CHECK (activation_count >= 0),
    issued_at TEXT NOT NULL,
    revoked_at TEXT,
    revocation_reason TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS licence_activations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    licence_id INTEGER NOT NULL REFERENCES software_licences(id) ON DELETE CASCADE,
    machine_fingerprint TEXT NOT NULL,
    device_label TEXT NOT NULL DEFAULT '',
    os_version TEXT NOT NULL DEFAULT 'MintBug OS 3.0',
    ip_address TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'deactivated')),
    activated_at TEXT NOT NULL,
    deactivated_at TEXT,
    UNIQUE(licence_id, machine_fingerprint)
);

CREATE TABLE IF NOT EXISTS webhook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    event_name TEXT NOT NULL,
    order_code TEXT DEFAULT '',
    signature_valid INTEGER NOT NULL DEFAULT 0 CHECK (signature_valid IN (0, 1)),
    mode TEXT NOT NULL DEFAULT 'test',
    payload_json TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS email_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    recipient_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    delivery_mode TEXT NOT NULL CHECK (delivery_mode IN ('smtp', 'simulated')),
    status TEXT NOT NULL CHECK (status IN ('sent', 'simulated', 'failed')),
    body_preview TEXT NOT NULL DEFAULT '',
    error_message TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

-- Covering & lookup indexes for fast storefront and admin dashboard queries
CREATE INDEX IF NOT EXISTS idx_orders_status_created ON orders(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_session_token ON orders(sampattupay_session_token);
CREATE INDEX IF NOT EXISTS idx_tx_order_status ON payment_transactions(order_id, status);
CREATE INDEX IF NOT EXISTS idx_tx_gateway_ref ON payment_transactions(gateway_reference);
CREATE INDEX IF NOT EXISTS idx_tx_utr ON payment_transactions(utr);
CREATE INDEX IF NOT EXISTS idx_licences_status_issued ON software_licences(status, issued_at DESC);
CREATE INDEX IF NOT EXISTS idx_licences_customer ON software_licences(customer_id);
CREATE INDEX IF NOT EXISTS idx_activations_licence ON licence_activations(licence_id, status);
CREATE INDEX IF NOT EXISTS idx_email_logs_order ON email_logs(order_id, created_at DESC);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def configure_connection(conn: sqlite3.Connection) -> sqlite3.Connection:
    """Apply high-throughput, ACID-safe SQLite3 PRAGMA optimizations."""
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -16000;")  # 16 MB page cache
    conn.execute("PRAGMA mmap_size = 67108864;")  # 64 MB memory-mapped I/O
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def connect_db(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None, detect_types=sqlite3.PARSE_DECLTYPES)
    return configure_connection(conn)


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect_db(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(_exc: BaseException | None = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        try:
            db.execute("PRAGMA optimize;")
        except sqlite3.Error:
            pass
        db.close()


@contextmanager
def db_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Execute a write block inside an atomic BEGIN IMMEDIATE transaction."""
    in_tx = conn.in_transaction
    if not in_tx:
        conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
        if not in_tx:
            conn.execute("COMMIT;")
    except Exception:
        if not in_tx and conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise


def init_db(
    db_path: str,
    admin_email: str = "admin@mintbug-demo.local",
    admin_password: str = "ChangeMeNow!2026",
    admin_name: str = "Portal Administrator",
    pro_price_paise: int = 149900,
) -> None:
    """Initialize schema, apply supersede-safe upsert seeds, and optimize indexes."""
    conn = connect_db(db_path)
    now = utc_now()
    try:
        conn.executescript(SCHEMA_SQL)
        with db_transaction(conn):
            conn.execute(
                """
                INSERT INTO schema_meta (key, value, updated_at)
                VALUES ('schema_version', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (str(SCHEMA_VERSION), now),
            )

            # Supersede-safe upsert for MintBug Pro flagship product
            pro_features = [
                "Everything in Community Edition — memory-safe Rust core & zero telemetry",
                "Pre-configured Rust, C/C++, Docker & GPU-ready AI/ML workstation toolchains",
                "Atomic system snapshots & instant cryptographic kernel rollback protection",
                "Signed SHA-256 ISO mirror access with automated SBOM verification",
                "Priority engineering support channel & lifetime major release updates",
                "Up to 3 workstation activations per licence key with instant seat management",
            ]
            conn.execute(
                """
                INSERT INTO products (
                    sku, name, tagline, description, price_paise, currency,
                    billing_type, max_activations, features_json, is_active, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'INR', 'one_time', 3, ?, 1, ?, ?)
                ON CONFLICT(sku) DO UPDATE SET
                    name = excluded.name,
                    tagline = excluded.tagline,
                    description = excluded.description,
                    price_paise = excluded.price_paise,
                    max_activations = excluded.max_activations,
                    features_json = excluded.features_json,
                    is_active = excluded.is_active,
                    updated_at = excluded.updated_at
                """,
                (
                    "MINTBUG-PRO-LIFETIME",
                    "MintBug Pro",
                    "Workstation & Creators · One-Time Licence",
                    (
                        "Engineered for startups, systems engineers, and creative studios that "
                        "need hardened toolchains, atomic rollback protection, and lifetime signed updates."
                    ),
                    int(pro_price_paise) if int(pro_price_paise) > 0 else 149900,
                    json.dumps(pro_features),
                    now,
                    now,
                ),
            )

            # Ensure default admin exists without overwriting an already-changed password
            existing_admin = conn.execute(
                "SELECT id FROM admin_users WHERE email = ?", (admin_email.strip().lower(),)
            ).fetchone()
            if not existing_admin:
                conn.execute(
                    """
                    INSERT INTO admin_users (
                        email, full_name, password_hash, role, is_active, created_at, updated_at
                    )
                    VALUES (?, ?, ?, 'superadmin', 1, ?, ?)
                    """,
                    (
                        admin_email.strip().lower(),
                        admin_name.strip() or "Portal Administrator",
                        generate_password_hash(admin_password, method="pbkdf2:sha256:600000"),
                        now,
                        now,
                    ),
                )

        conn.execute("PRAGMA optimize;")
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}
