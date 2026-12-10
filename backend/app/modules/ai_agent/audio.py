"""Notas de voz: transcribe el audio del vendedor/cliente y lo procesa como si fuera un mensaje de texto.

Usa Gemini (el mismo modelo multimodal del agente). Si no hay clave de Gemini configurada, devuelve None
y el bot pide amablemente que el mensaje se envíe por escrito.
"""
import base64
import logging

import httpx

from app.core.config import get_settings
from app.modules.ai_agent import llm

log = logging.getLogger("saturna.audio")

MAX_AUDIO_BYTES = 15 * 1024 * 1024  # límite de datos en línea de la API de Gemini (~20 MB)
NO_AUDIO_MSG = (
    "Recibí tu audio, pero por ahora no puedo escucharlo. ¿Me lo escribes por mensaje? "
    "Por ejemplo: dirección de recojo y la lista de clientes con su número y qué lleva cada paquete."
)
TRANSCRIBE_PROMPT = (
    "Transcribe literalmente esta nota de voz en español de Bolivia. Escribe los números de teléfono "
    "con dígitos seguidos (ej. 71234567), los pesos con 'kg' y separa cada cliente con punto y coma. "
    "Devuelve solo la transcripción, sin comentarios."
)


def can_transcribe() -> bool:
    s = get_settings()
    key = s.active_llm_api_key
    return bool(key) and llm._is_gemini(key, s.llm_model)


def transcribe(data: bytes, mime_type: str = "audio/ogg") -> str | None:
    """Devuelve el texto de la nota de voz o None si no se puede transcribir."""
    if not data or len(data) > MAX_AUDIO_BYTES or not can_transcribe():
        return None
    s = get_settings()
    model = s.llm_model.strip() if s.llm_model.strip().lower().startswith("gemini") else llm.DEFAULT_GEMINI_MODEL
    mime = (mime_type or "audio/ogg").split(";")[0].strip() or "audio/ogg"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model.removeprefix('models/')}:generateContent"
    try:
        r = httpx.post(
            url,
            params={"key": s.active_llm_api_key},
            json={
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": TRANSCRIBE_PROMPT},
                            {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}},
                        ],
                    }
                ],
                "generationConfig": {"maxOutputTokens": 800, "temperature": 0},
            },
            timeout=45,
        )
        r.raise_for_status()
        parts = r.json()["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        return text or None
    except Exception as exc:  # red, cuota o formato: el bot pide el mensaje escrito
        log.error("No se pudo transcribir el audio: %s", str(exc)[:200])
        return None
