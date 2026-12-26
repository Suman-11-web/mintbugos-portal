# MintBug OS — Pro Commerce & Automated Licence Delivery

Production-ready **Python Flask + SQLite3 + Vanilla HTML/CSS/JS + GSAP 3.12.5** storefront and automated licensing engine for **MintBug Pro (₹1,499 one-time)** integrated with **SampattuPay UPI**.

## Highlights

- **Adaptive Daylight (Default Light) & Obsidian (Dark) Theme**: Instant theme toggle persisted in `localStorage`.
- **Stealth Private Admin Console**: Mounted only at the secret `ADMIN_URL_PREFIX` configured in `.env` (default `/mb-ops-7x9k`); never linked or mentioned on any public page, and `/admin` returns `404`.
- **Real SampattuPay UPI Integration**: Uses `POST /api/checkout/sessions`, `payment.js` (`PaymentGateway.pay`), `GET /api/orders/status/<status_token>`, and signed HMAC-SHA256 webhooks (`X-PayLoom-Signature-V2` / `X-PayLoom-Signature`).
- **Automated `MBPRO-XXXX-XXXX-XXXX-XXXX` Licensing**: Issued atomically in SQLite3 WAL transactions only after backend payment verification, with 3-seat workstation activation tracking and SMTP email dispatch.

## Setup & Run

```bash
cd /Users/suman/mintbugos
cp .env.example .env
# Edit .env with your live SampattuPay API key, webhook signing secret, SMTP, and private ADMIN_URL_PREFIX

source .venv/bin/activate
python scripts/init_db.py
python app.py
```

- **Public Storefront:** `localhost:5050/`
- **Private Admin Login (only for you):** `localhost:5050/mb-ops-7x9k/login` (or your custom `ADMIN_URL_PREFIX` in `.env`)
- **SampattuPay Webhook Endpoint (configure in SampattuPay Dashboard):** `POST /api/webhooks/sampattupay`

## Automated Tests

```bash
source .venv/bin/activate
pytest -v
```
