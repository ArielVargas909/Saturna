"""Autenticación separada con 2FA (TOTP RFC 6238) para Super Usuario y sesiones ligeras de Repartidor.

Aislamiento estricto RBAC:
- El Super Usuario usa un token JWT con claim `type="super_access"` y secreto de dominio separado.
- El Portal de Repartidor usa `type="courier_access"` (obtenido mediante código temporal enviado por WhatsApp).
- Ningún token de paquetería (`type="access"`) puede autenticarse en endpoints de Super Usuario o Repartidor.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated
from urllib.parse import quote

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password, verify_password
from app.core.timeutil import utcnow
from app.db.session import get_db
from app.modules.logistics.models import Courier
from app.modules.logistics.rbac_models import SuperAdmin

ALGO = "HS256"
_bearer = HTTPBearer(auto_error=False)
_DB = Annotated[Session, Depends(get_db)]


def _superadmin_secret() -> str:
    s = get_settings()
    if s.superadmin_jwt_secret and len(s.superadmin_jwt_secret.strip()) >= 16:
        return s.superadmin_jwt_secret.strip()
    return f"{s.jwt_secret}::superadmin-scope"


def _courier_secret() -> str:
    return f"{get_settings().jwt_secret}::courier-scope"


# ---------------- 2FA TOTP (RFC 6238 en Python puro) ----------------
def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_for_counter(secret_b32: str, counter: int, digits: int = 6) -> str:
    padded = secret_b32.strip().upper().replace(" ", "")
    padding = "=" * ((8 - len(padded) % 8) % 8)
    key = base64.b32decode(padded + padding, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % (10**digits):0{digits}d}"


def generate_totp(secret_b32: str, *, for_time: int | None = None, step: int = 30) -> str:
    ts = int(time.time()) if for_time is None else int(for_time)
    return _totp_for_counter(secret_b32, ts // step)


def verify_totp(secret_b32: str, code: str, *, window: int = 1, step: int = 30, for_time: int | None = None) -> bool:
    clean = "".join(c for c in (code or "") if c.isdigit())
    if len(clean) != 6:
        return False
    ts = int(time.time()) if for_time is None else int(for_time)
    counter = ts // step
    for delta in range(-window, window + 1):
        try:
            expected = _totp_for_counter(secret_b32, counter + delta)
        except Exception:
            return False
        if hmac.compare_digest(expected, clean):
            return True
    return False


def totp_provisioning_uri(email: str, secret_b32: str, issuer: str = "Saturna SuperAdmin") -> str:
    label = quote(f"{issuer}:{email}")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}&digits=6&period=30"


# ---------------- Tokens JWT separados ----------------
def create_superadmin_token(admin_id: int, minutes: int = 120) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(admin_id),
        "type": "super_access",
        "role": "super_admin",
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, _superadmin_secret(), algorithm=ALGO)


def decode_superadmin_token(token: str) -> int | None:
    try:
        data = jwt.decode(token, _superadmin_secret(), algorithms=[ALGO])
        if data.get("type") != "super_access" or data.get("role") != "super_admin":
            return None
        return int(data["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def create_courier_token(courier_id: int, hours: int = 24) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(courier_id),
        "type": "courier_access",
        "role": "courier",
        "iat": now,
        "exp": now + timedelta(hours=hours),
    }
    return jwt.encode(payload, _courier_secret(), algorithm=ALGO)


def decode_courier_token(token: str) -> int | None:
    try:
        data = jwt.decode(token, _courier_secret(), algorithms=[ALGO])
        if data.get("type") != "courier_access" or data.get("role") != "courier":
            return None
        return int(data["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def authenticate_superadmin(db: Session, email: str, password: str, totp_code: str) -> SuperAdmin:
    admin = db.scalar(select(SuperAdmin).where(SuperAdmin.email == email.strip().lower(), SuperAdmin.active.is_(True)))
    if admin is None or not verify_password(password, admin.password_hash):
        raise HTTPException(401, "Credenciales de Super Usuario inválidas")
    if admin.totp_enabled and not verify_totp(admin.totp_secret, totp_code):
        raise HTTPException(401, "Código 2FA inválido o expirado")
    admin.last_login_at = utcnow()
    db.commit()
    return admin


def create_superadmin_account(
    db: Session,
    *,
    email: str,
    name: str,
    password: str,
    totp_secret: str | None = None,
    totp_enabled: bool = True,
) -> SuperAdmin:
    clean_email = email.strip().lower()
    existing = db.scalar(select(SuperAdmin).where(SuperAdmin.email == clean_email))
    secret = (totp_secret or generate_totp_secret()).strip().upper()
    if existing is None:
        existing = SuperAdmin(
            email=clean_email,
            name=name.strip(),
            password_hash=hash_password(password),
            totp_secret=secret,
            totp_enabled=totp_enabled,
            active=True,
        )
        db.add(existing)
    else:
        existing.name = name.strip() or existing.name
        existing.password_hash = hash_password(password)
        if totp_secret:
            existing.totp_secret = secret
        existing.totp_enabled = totp_enabled
        existing.active = True
    db.commit()
    db.refresh(existing)
    return existing


def get_current_superadmin(
    db: _DB,
    cred: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> SuperAdmin:
    if cred is None:
        raise HTTPException(401, "Acceso restringido: requiere sesión de Super Usuario")
    admin_id = decode_superadmin_token(cred.credentials)
    admin = db.get(SuperAdmin, admin_id) if admin_id else None
    if admin is None or not admin.active:
        raise HTTPException(403, "Sesión inválida o sin permisos de Super Usuario")
    return admin


def get_current_courier(
    db: _DB,
    cred: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Courier:
    if cred is None:
        raise HTTPException(401, "Acceso restringido: requiere sesión de repartidor")
    courier_id = decode_courier_token(cred.credentials)
    courier = db.get(Courier, courier_id) if courier_id else None
    if courier is None:
        raise HTTPException(403, "Sesión de repartidor inválida")
    return courier


CurrentSuperAdmin = Annotated[SuperAdmin, Depends(get_current_superadmin)]
CurrentCourier = Annotated[Courier, Depends(get_current_courier)]
