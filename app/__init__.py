"""Flask application factory for MintBug OS Pro Commerce & Licence Delivery."""

from __future__ import annotations

from flask import Flask, Response
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from app.auth import current_admin, get_csrf_token
from app.db import close_db, init_db


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    # Ensure database schema & seed rows exist on startup
    init_db(
        db_path=app.config["DATABASE_PATH"],
        admin_email=app.config["ADMIN_EMAIL"],
        admin_password=app.config["ADMIN_PASSWORD"],
        admin_name=app.config["ADMIN_NAME"],
        pro_price_paise=app.config.get("OS_AMOUNT_PAISE", 149900),
    )

    app.teardown_appcontext(close_db)

    @app.context_processor
    def inject_globals() -> dict:
        paise = int(app.config.get("OS_AMOUNT_PAISE", 149900))
        inr = paise / 100.0
        amount_display = f"{inr:,.0f}" if paise % 100 == 0 else f"{inr:,.2f}"
        return {
            "csrf_token": get_csrf_token,
            "current_admin": current_admin(),
            "admin_prefix": app.config["ADMIN_URL_PREFIX"],
            "os_amount_display": amount_display,
        }

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    from app.routes.public import public_bp
    from app.routes.admin import admin_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp, url_prefix=app.config["ADMIN_URL_PREFIX"])

    return app
