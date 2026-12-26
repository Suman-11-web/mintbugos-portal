"""Initialize and optimize the SQLite3 database for MintBug Pro Commerce Portal."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import Config
from app.db import init_db


def main() -> None:
    init_db(
        db_path=Config.DATABASE_PATH,
        admin_email=Config.ADMIN_EMAIL,
        admin_password=Config.ADMIN_PASSWORD,
        admin_name=Config.ADMIN_NAME,
        pro_price_paise=Config.OS_AMOUNT_PAISE,
    )
    print(f"SQLite3 database initialized & optimized at: {Config.DATABASE_PATH}")
    print(f"MintBug Pro price: ₹{Config.OS_AMOUNT_INR:g} ({Config.OS_AMOUNT_PAISE} paise)")
    print(f"Default admin email: {Config.ADMIN_EMAIL}")


if __name__ == "__main__":
    main()
