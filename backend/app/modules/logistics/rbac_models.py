"""Modelos aditivos para RBAC (Super Usuario con 2FA), compradores, QR de ingreso y bitácora qr_events.

No modifican ninguna tabla base de Saturna.
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import utcnow
from app.db.base import Base


class SuperAdmin(Base):
    """Dueño de la plataforma con login separado y autenticación de dos factores (TOTP 2FA)."""

    __tablename__ = "super_admins"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    totp_secret: Mapped[str] = mapped_column(String(64))
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Buyer(Base):
    """Comprador final registrado previamente por un vendedor al iniciar un recojo."""

    __tablename__ = "buyers"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    zone: Mapped[str] = mapped_column(String(80), default="")
    address: Mapped[str] = mapped_column(String(240), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class IntakeQRToken(Base):
    """QR de entrega en mano que SIEMPRE escanea el repartidor desde su portal.

    purpose:
    - ingreso: lo genera la paquetería cuando llega el repartidor (pickup_id puede ser nulo: QR de mostrador).
    - recojo: lo recibe el vendedor por WhatsApp y lo muestra al repartidor al entregarle el paquete.
    - entrega: lo recibe el cliente (envío inmediato) y lo muestra al repartidor al recibir el paquete.
    """

    __tablename__ = "intake_qr_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    pickup_id: Mapped[int | None] = mapped_column(ForeignKey("pickups.id"), index=True, nullable=True)
    purpose: Mapped[str] = mapped_column(String(16), default="ingreso", server_default="ingreso")
    issued_by_tenant_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    issued_by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    used_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class QREvent(Base):
    """Trazabilidad completa de escaneos de los 3 tipos de QR (ingreso, retiro, entrega_domicilio)."""

    __tablename__ = "qr_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_kind: Mapped[str] = mapped_column(String(20), index=True)  # pickup | package | delivery
    order_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("packages.id"), nullable=True, index=True)
    qr_type: Mapped[str] = mapped_column(String(24), index=True)  # ingreso | retiro | entrega_domicilio | pin_respaldo
    scanned_by_role: Mapped[str] = mapped_column(String(24))  # paqueteria | repartidor | super_admin
    scanned_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scanned_by_phone: Mapped[str] = mapped_column(String(20), default="")
    result: Mapped[str] = mapped_column(String(16), index=True)  # valido | invalido
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class CourierAccessCode(Base):
    """Código temporal (OTP) de 6 dígitos enviado por WhatsApp para acceder al portal web ligero de repartidor."""

    __tablename__ = "courier_access_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    courier_id: Mapped[int] = mapped_column(ForeignKey("couriers.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
