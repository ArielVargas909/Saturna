import base64
import binascii

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.deps import DB, CurrentTenant, CurrentUser
from app.models import AIConversation
from app.modules.ai_agent import audio, service
from app.schemas import SimulateIn

router = APIRouter(prefix="/agent", tags=["ai"])


@router.post("/simulate")
def simulate(data: SimulateIn, db: DB, tenant: CurrentTenant, user: CurrentUser):
    """Simulador de WhatsApp para probar el agente. Está limitado al tenant del usuario y
    nunca envía mensajes reales."""
    return service.handle_message(db, data.phone, data.message, tenant_scope=tenant.id)


class SimulateAudioIn(BaseModel):
    phone: str = Field(min_length=7, max_length=20)
    audio_base64: str = Field(min_length=10)
    mime_type: str = Field(default="audio/webm", max_length=60)


@router.post("/simulate-audio")
def simulate_audio(data: SimulateAudioIn, db: DB, tenant: CurrentTenant, user: CurrentUser):
    """Igual que /simulate pero con una nota de voz grabada en el navegador (demo de la feria)."""
    try:
        raw = base64.b64decode(data.audio_base64.split(",")[-1], validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Audio inválido") from None
    if len(raw) > audio.MAX_AUDIO_BYTES:
        raise HTTPException(413, "El audio es demasiado largo; graba un mensaje más corto")
    if not audio.can_transcribe():
        raise HTTPException(503, "Para usar audios configura una clave de Gemini en LLM_API_KEY")
    transcript = audio.transcribe(raw, data.mime_type)
    if not transcript:
        raise HTTPException(502, "No pude entender el audio. Intenta de nuevo o escríbelo.")
    result = service.handle_message(db, data.phone, transcript, tenant_scope=tenant.id)
    return {**result, "transcripcion": transcript}


@router.get("/conversations")
def conversations(db: DB, tenant: CurrentTenant, limit: int = 30):
    rows = db.scalars(
        select(AIConversation).where(AIConversation.tenant_id == tenant.id)
        .order_by(AIConversation.id.desc()).limit(min(limit, 100))
    ).all()
    return [{"id": c.id, "role": c.role, "user_message": c.user_message, "reply": c.reply,
             "tools_used": c.tools_used, "created_at": c.created_at} for c in rows]
