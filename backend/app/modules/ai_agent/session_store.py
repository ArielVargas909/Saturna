"""Capa de memoria de sesión aislada por chat_id (DM = teléfono, grupo = JID), con TTL 24h y máx 50 mensajes.

Garantías:
- Nunca usa un session_id global ni compartido en memoria RAM.
- Cada conversación se persiste en `chat_sessions` indexada estrictamente por `session_id = chat_id`.
- Al expirar el TTL (SESSION_TTL_HOURS, por defecto 24h), la sesión se limpia y empieza desde cero.
- Si se supera SESSION_MAX_MESSAGES (por defecto 50), se descartan los mensajes más antiguos (ventana deslizante).
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.modules.ai_agent.session_models import ChatSession


def resolve_session_id(phone: str, chat_id: str | None = None) -> str:
    """Devuelve un session_id estricto y aislado: chat_id (JID en grupo) o teléfono normalizado en DM."""
    if chat_id and str(chat_id).strip():
        return str(chat_id).strip()[:120]
    return (phone or "").strip()[:120]


def load_history(
    db: Session,
    session_id: str,
    *,
    now_utc: datetime | None = None,
) -> tuple[list[dict], bool]:
    """Carga el historial aislado de una sesión respetando TTL y límite de mensajes.

    Retorna `(messages, expired)`.
    """
    s = get_settings()
    now = now_utc or utcnow()
    row = db.get(ChatSession, session_id)
    if row is None:
        return [], False

    ttl = timedelta(hours=max(0.001, float(s.session_ttl_hours)))
    if row.last_activity_at and (now - row.last_activity_at) > ttl:
        row.messages = []
        row.last_activity_at = now
        db.commit()
        return [], True

    max_msgs = max(2, int(s.session_max_messages))
    msgs = list(row.messages or [])
    if len(msgs) > max_msgs:
        msgs = msgs[-max_msgs:]
        row.messages = msgs
        db.commit()
    return msgs, False


def append_turn(
    db: Session,
    session_id: str,
    phone: str,
    user_message: str,
    assistant_reply: str,
    *,
    now_utc: datetime | None = None,
) -> list[dict]:
    """Agrega un turno (usuario + asistente) a la sesión del chat_id y aplica ventana deslizante."""
    s = get_settings()
    now = now_utc or utcnow()
    max_msgs = max(2, int(s.session_max_messages))

    row = db.get(ChatSession, session_id)
    if row is None:
        row = ChatSession(
            session_id=session_id,
            phone=(phone or "")[:20],
            messages=[],
            last_activity_at=now,
            created_at=now,
        )
        db.add(row)

    msgs = list(row.messages or [])
    if user_message:
        msgs.append({"role": "user", "content": user_message})
    if assistant_reply:
        msgs.append({"role": "assistant", "content": assistant_reply})
    if len(msgs) > max_msgs:
        msgs = msgs[-max_msgs:]

    row.messages = msgs
    row.phone = (phone or row.phone or "")[:20]
    row.last_activity_at = now
    db.commit()
    return msgs


def clear_session(db: Session, session_id: str) -> None:
    row = db.get(ChatSession, session_id)
    if row is not None:
        row.messages = []
        row.last_activity_at = utcnow()
        db.commit()
