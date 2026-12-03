"""Modelos aditivos para aislamiento estricto de sesión (chat_id) y máquina de estados conversacional.

No alteran ninguna tabla existente de Saturna.
"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import utcnow
from app.db.base import Base


class ChatSession(Base):
    """Memoria aislada por chat_id (teléfono en DM o JID en grupo), con TTL y ventana deslizante."""

    __tablename__ = "chat_sessions"
    session_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    messages: Mapped[list] = mapped_column(JSON, default=list)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ChatFlowState(Base):
    """Estado explícito por chat_id y por flujo (recojo | entrega), persistido en base de datos."""

    __tablename__ = "chat_flow_states"
    __table_args__ = (UniqueConstraint("chat_id", "flow_type", name="uq_chat_flow_state_chat_flow"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(120), index=True)
    phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    flow_type: Mapped[str] = mapped_column(String(24), index=True)  # recojo | entrega
    state: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(20), default="activo", index=True)  # activo | pausado | completado
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
