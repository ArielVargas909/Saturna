"""Crea o actualiza la cuenta del Super Usuario (login separado + 2FA TOTP).

Uso (desde backend/):
  python -m scripts.seed_superadmin

Variables opcionales:
  SUPERADMIN_EMAIL, SUPERADMIN_PASSWORD, SUPERADMIN_NAME, SUPERADMIN_TOTP_SECRET
"""
import os

from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.modules.logistics import models as _lm  # noqa: F401
from app.modules.logistics import rbac_models as _rm  # noqa: F401
from app.modules.logistics.superadmin_auth import (
    create_superadmin_account,
    generate_totp,
    totp_provisioning_uri,
)


def run() -> None:
    Base.metadata.create_all(engine)
    email = os.getenv("SUPERADMIN_EMAIL", "superadmin@saturna.com")
    password = os.getenv("SUPERADMIN_PASSWORD", "SaturnaSuper2026!")
    name = os.getenv("SUPERADMIN_NAME", "Super Usuario Saturna")
    totp_secret = os.getenv("SUPERADMIN_TOTP_SECRET") or None

    with SessionLocal() as db:
        admin = create_superadmin_account(
            db,
            email=email,
            name=name,
            password=password,
            totp_secret=totp_secret,
            totp_enabled=True,
        )
        print(f"Super Usuario listo: {admin.email} (id={admin.id}, 2FA={'activo' if admin.totp_enabled else 'inactivo'})")
        print(f"Secreto 2FA (Base32 para Google Authenticator / Authy): {admin.totp_secret}")
        print(f"URI otpauth: {totp_provisioning_uri(admin.email, admin.totp_secret)}")
        print(f"Código 2FA actual (válido ~30s): {generate_totp(admin.totp_secret)}")


if __name__ == "__main__":
    run()
