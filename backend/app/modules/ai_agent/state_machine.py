"""Máquina de estados explícita por chat_id y por flujo (recojo / entrega), persistida en base de datos.

Reglas:
- Cada usuario tiene un estado activo por flujo en `chat_flow_states` (no en RAM).
- Si el usuario cambia de tema ("mejor después", "otra cosa" o consulta distinta), el estado se conserva
  y puede retomarse cuando diga "sigamos" o "volvamos a lo de mi paquete".
- Si abandona el flujo por más de STATE_PAUSE_HOURS (2h), pasa a "pausado" y el bot pregunta si desea
  continuar o empezar algo nuevo.
- Antes de cotizar, valida que estén todos los datos requeridos y pregunta específicamente por el dato faltante.
"""
import re
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.modules.ai_agent.session_models import ChatFlowState

RECOJO_STATES = (
    "inicio_recojo",
    "esperando_direccion_recojo",
    "esperando_tipo_local",
    "esperando_peso_y_articulos",
    "esperando_comprador",
    "esperando_confirmacion_cotizacion",
    "recojo_confirmado",
    "recojo_en_curso",
    "recojo_completado",
)

ENTREGA_STATES = (
    "inicio_entrega",
    "esperando_direccion_entrega",
    "esperando_confirmacion_cotizacion",
    "entrega_confirmada",
    "entrega_en_curso",
    "entrega_completada",
)

STATE_LABELS = {
    "inicio_recojo": "iniciar el recojo",
    "esperando_direccion_recojo": "indicar la dirección y zona de recojo",
    "esperando_tipo_local": "indicar si es local comercial o domicilio particular",
    "esperando_peso_y_articulos": "indicar el peso aproximado y cantidad de paquetes",
    "esperando_comprador": "dar los datos del comprador (nombre y teléfono)",
    "esperando_confirmacion_cotizacion": "confirmar la cotización",
    "recojo_confirmado": "recojo confirmado con repartidor",
    "recojo_en_curso": "recojo en curso",
    "recojo_completado": "recojo completado",
    "inicio_entrega": "iniciar la entrega a domicilio",
    "esperando_direccion_entrega": "indicar la dirección y zona de entrega",
    "entrega_confirmada": "entrega confirmada con repartidor",
    "entrega_en_curso": "entrega en camino",
    "entrega_completada": "entrega completada",
}

START_PICKUP_RE = re.compile(
    r"(quiero enviar|mandar (?:un |unos |\d+ )?paquete|enviar (?:un |unos |\d+ )?paquete|"
    r"recojo a domicilio|solicitar recojo|cotizar recojo|que recojan|necesito recojo)",
    re.I,
)
START_DELIVERY_RE = re.compile(
    r"(entrega a domicilio|env[ií]o a domicilio|manden a mi casa|lleven a mi casa|que me lo traigan|delivery a mi casa)",
    re.I,
)
PAUSE_RE = re.compile(r"\b(mejor despu[eé]s|otra cosa|m[aá]s tarde|luego seguimos|despu[eé]s lo vemos|pausa)\b", re.I)
RESUME_RE = re.compile(
    r"\b(sigamos|continuemos|retomemos|volvamos|seguir con|lo de mi paquete|lo del recojo|lo de la entrega)\b",
    re.I,
)
RESTART_RE = re.compile(r"\b(algo nuevo|empezar de nuevo|empecemos de cero|cancelar (?:recojo|entrega)|reiniciar)\b", re.I)
CONFIRM_RE = re.compile(r"^\s*(s[ií]|dale|ya pues|confirmo|ok|listo|agendemos|va|claro|perfecto)\b", re.I)

KNOWN_ZONES = (
    "Centro",
    "Miraflores",
    "Sopocachi",
    "San Pedro",
    "San Jorge",
    "Obrajes",
    "Calacoto",
    "Achumani",
    "Irpavi",
    "Villa Fátima",
    "El Alto",
    "Zona Sur",
)
WEIGHT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:kg|kilos?|kilogramos?)\b", re.I)
# 1 a 3 dígitos: evita que un teléfono (71234567 polera) se tome como cantidad de artículos
ITEMS_RE = re.compile(r"(?<![\d+])\b(\d{1,3})\s*(?:paquetes?|art[ií]culos?|cajas?|poleras?|prendas?|bolsas?|unidades?)\b", re.I)
PHONE_BO_RE = re.compile(r"\b(?:\+?591[\s-]?)?([67]\d{7})\b")
ADDRESS_HINT_RE = re.compile(r"\b(?:av\.?|avenida|calle|c/|pasaje|plaza|edificio|zona|n[°#]?\s*\d+)\b", re.I)
DEST_CENTER_RE = re.compile(
    r"(?:paqueter[ií]a|enviar(?:lo|los)? a|mandar(?:lo|los)? a|destino)\s*[:\-]?\s*"
    r"(?:la |el |de |paqueter[ií]a )?([A-Za-zÁÉÍÓÚÑáéíóúñ0-9][A-Za-zÁÉÍÓÚÑáéíóúñ0-9 .'&-]{1,40})",
    re.I,
)
LIST_HEADER_RE = re.compile(r"^.*?\b(?:clientes?|compradores?|destinatarios?|lista)\s*[:\-]\s*", re.I | re.S)
MAX_ITEMS_PER_PICKUP = 50
OFF_TOPIC_HINT_RE = re.compile(
    r"(horario|atienden|abren|ubicaci[oó]n|mapa|d[oó]nde est[aá]n|SAT-[A-Z0-9]{6}|"
    r"quiero ser (?:repartidor|deliver[iy])|correos de bolivia|aliadas)",
    re.I,
)


def get_flow(db: Session, chat_id: str, flow_type: str) -> ChatFlowState | None:
    return db.scalar(
        select(ChatFlowState).where(ChatFlowState.chat_id == chat_id, ChatFlowState.flow_type == flow_type)
    )


def get_active_flow(
    db: Session,
    chat_id: str,
    *,
    now_utc: datetime | None = None,
) -> tuple[ChatFlowState | None, bool]:
    """Devuelve el flujo más reciente no completado del chat_id y si acaba de pasar a pausado (>2h)."""
    s = get_settings()
    now = now_utc or utcnow()
    row = db.scalar(
        select(ChatFlowState)
        .where(ChatFlowState.chat_id == chat_id, ChatFlowState.status.in_(("activo", "pausado")))
        .order_by(ChatFlowState.updated_at.desc())
    )
    if row is None:
        return None, False
    pause_after = timedelta(hours=max(0.001, float(s.state_pause_hours)))
    if row.status == "activo" and row.updated_at and (now - row.updated_at) > pause_after:
        row.status = "pausado"
        db.commit()
        return row, True
    return row, False


def upsert_flow(
    db: Session,
    *,
    chat_id: str,
    phone: str,
    flow_type: str,
    state: str,
    data: dict,
    status: str = "activo",
    now_utc: datetime | None = None,
) -> ChatFlowState:
    now = now_utc or utcnow()
    row = get_flow(db, chat_id, flow_type)
    if row is None:
        row = ChatFlowState(
            chat_id=chat_id,
            phone=(phone or "")[:20],
            flow_type=flow_type,
            state=state,
            status=status,
            data=dict(data),
            updated_at=now,
            created_at=now,
        )
        db.add(row)
    else:
        row.phone = (phone or row.phone or "")[:20]
        row.state = state
        row.status = status
        row.data = dict(data)
        row.updated_at = now
    db.commit()
    db.refresh(row)
    return row


def detect_zone(text: str) -> str:
    low = (text or "").lower()
    for z in KNOWN_ZONES:
        if z.lower() in low:
            return z
    return ""


def extract_pickup_fields(text: str, current_state: str, existing: dict) -> tuple[dict, bool]:
    """Extrae datos de recojo desde lenguaje natural sin exigir formato rígido. Devuelve `(data, changed)`."""
    data = dict(existing or {})
    changed = False
    low = (text or "").lower()

    if m_w := WEIGHT_RE.search(text):
        val = float(m_w.group(1).replace(",", "."))
        if val > 0:
            data["peso_kg"] = val
            changed = True
    elif "medio kilo" in low:
        data["peso_kg"] = 0.5
        changed = True

    if m_it := ITEMS_RE.search(text):
        val = int(m_it.group(1))
        if val >= 1:
            data["num_articulos"] = val
            changed = True

    if re.search(r"\b(local comercial|tienda|local|negocio)\b", low):
        data["tipo_vendedor"] = "local_comercial"
        changed = True
    elif re.search(r"\b(domicilio|casa|particular|tiktok|facebook|instagram|redes)\b", low):
        data["tipo_vendedor"] = "domicilio_particular"
        changed = True

    if z := detect_zone(text):
        if not data.get("zona") or current_state in ("inicio_recojo", "esperando_direccion_recojo"):
            data["zona"] = z
            changed = True
        elif current_state == "esperando_comprador":
            data["comprador_zona"] = z
            changed = True

    if ADDRESS_HINT_RE.search(text) and current_state in ("inicio_recojo", "esperando_direccion_recojo"):
        data["direccion_recojo"] = text.strip()[:220]
        changed = True
    elif (
        current_state == "esperando_direccion_recojo"
        and len(text.strip()) >= 5
        and not OFF_TOPIC_HINT_RE.search(text)
        and not PAUSE_RE.search(text)
    ):
        data["direccion_recojo"] = text.strip()[:220]
        if not data.get("zona"):
            data["zona"] = detect_zone(text) or "Centro"
        changed = True

    recipients = extract_recipients(text)
    if len(recipients) > 1 or (recipients and LIST_HEADER_RE.search(text)):
        data["destinatarios"] = recipients
        data["comprador_nombre"] = recipients[0]["comprador_nombre"]
        data["comprador_telefono"] = recipients[0]["comprador_telefono"]
        data["num_articulos"] = max(int(data.get("num_articulos") or 0), len(recipients))
        # Peso total = suma de cada paquete (1 kg estimado si el vendedor no lo indicó)
        data["peso_kg"] = round(sum(float(r.get("peso_kg") or 1.0) for r in recipients), 2)
        data["peso_estimado"] = any(not r.get("peso_kg") for r in recipients)
        if data.get("direccion_recojo") and (m_hdr := LIST_HEADER_RE.search(data["direccion_recojo"])):
            data["direccion_recojo"] = re.sub(
                r"\b(?:clientes?|compradores?|destinatarios?|lista)\s*[:\-]\s*$", "", m_hdr.group(0), flags=re.I
            ).strip(" .,;")[:220] or data["direccion_recojo"]
        changed = True
    elif m_ph := PHONE_BO_RE.search(text):
        data["comprador_telefono"] = "591" + m_ph.group(1)
        changed = True
        # Intenta extraer nombre del comprador junto al teléfono
        before = text[: m_ph.start()].strip(" ,:-")
        m_name = re.search(r"(?:para|a|comprador[: ]+|destinatario[: ]+)\s*([A-ZÁÉÍÓÚÑa-záéíóúñ ]{2,40})$", before, re.I)
        if m_name:
            data["comprador_nombre"] = " ".join(m_name.group(1).split())
        elif current_state == "esperando_comprador" and before:
            data["comprador_nombre"] = " ".join(before.split()[-3:])

    if (
        current_state == "esperando_peso_y_articulos"
        and "peso_kg" not in data
        and (m_num := re.search(r"\b(\d+(?:[.,]\d+)?)\b", text))
        and not PHONE_BO_RE.search(text)
    ):
        val = float(m_num.group(1).replace(",", "."))
        if 0.1 <= val <= 100:
            data["peso_kg"] = val
            changed = True

    if m_dest := DEST_CENTER_RE.search(text):
        dest = re.split(r"[,;.\n]| y | por favor", m_dest.group(1), maxsplit=1)[0].strip(" -'")
        if dest and not PHONE_BO_RE.search(dest):
            data["paqueteria_destino"] = dest[:80]
            changed = True

    if "num_articulos" not in data and "peso_kg" in data:
        data["num_articulos"] = 1

    return data, changed


def extract_recipients(text: str) -> list[dict]:
    """Extrae una lista de destinatarios (nombre, teléfono, contenido, peso) de un mensaje libre.

    Soporta separadores `;`, saltos de línea, viñetas o varios teléfonos seguidos en la misma línea, p. ej.:
    "Clientes: Juan Pérez 71234567 polera; María 72223333 zapatos 2kg".
    """
    body = LIST_HEADER_RE.sub("", text or "", count=1)
    segments: list[str] = []
    for chunk in re.split(r"[;\n]+", body):
        phones = list(PHONE_BO_RE.finditer(chunk))
        if len(phones) <= 1:
            segments.append(chunk)
            continue
        # Varios teléfonos en un solo tramo: corta justo después del contenido de cada uno (antes del siguiente nombre)
        start = 0
        for nxt in phones[1:]:
            cut = chunk.rfind(",", start, nxt.start())
            if cut == -1:
                prev_words = chunk[start : nxt.start()].rstrip().rsplit(" ", 2)
                cut = nxt.start() - len(" ".join(prev_words[-2:])) - 1 if len(prev_words) >= 3 else nxt.start()
            segments.append(chunk[start:cut])
            start = cut + 1
        segments.append(chunk[start:])

    out: list[dict] = []
    seen: set[str] = set()
    for seg in segments:
        m = PHONE_BO_RE.search(seg)
        if not m:
            continue
        phone = "591" + m.group(1)
        if phone in seen:
            continue
        seen.add(phone)
        before = re.sub(r"^\s*(?:\d+[.)-]|[-*•])\s*", "", seg[: m.start()])
        before = re.sub(
            r"(?:^|\s)(?:para|a|comprador|destinatario|cliente)\s*[:\-]?\s*$", "", before.strip(" ,:-"), flags=re.I
        )
        name_words = re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]+", before)
        name = " ".join(name_words[-3:]) if name_words else "Comprador"
        after = seg[m.end() :]
        weight = None
        if m_w := WEIGHT_RE.search(after):
            weight = float(m_w.group(1).replace(",", "."))
            after = after[: m_w.start()] + after[m_w.end() :]
        after = DEST_CENTER_RE.split(after, maxsplit=1)[0] if DEST_CENTER_RE.search(after) else after
        content = " ".join(after.strip(" ,:-.").split())[:120] or "Paquete"
        item = {
            "comprador_nombre": name,
            "comprador_telefono": phone,
            "contenido": content,
            "comprador_zona": detect_zone(seg),
        }
        if weight and weight > 0:
            item["peso_kg"] = weight
        out.append(item)
        if len(out) >= MAX_ITEMS_PER_PICKUP:
            break
    return out


def extract_delivery_fields(text: str, current_state: str, existing: dict) -> tuple[dict, bool]:
    data = dict(existing or {})
    changed = False
    low = (text or "").lower()

    if re.search(r"\b(bici|bicicleta)\b", low):
        data["vehiculo"] = "bici"
        changed = True
    elif re.search(r"\bmoto\b", low):
        data["vehiculo"] = "moto"
        changed = True

    if z := detect_zone(text):
        data["zona"] = z
        changed = True

    if ADDRESS_HINT_RE.search(text) or (
        current_state == "esperando_direccion_entrega"
        and len(text.strip()) >= 5
        and not OFF_TOPIC_HINT_RE.search(text)
        and not PAUSE_RE.search(text)
    ):
        data["direccion_entrega"] = text.strip()[:220]
        if not data.get("zona"):
            data["zona"] = detect_zone(text) or "Centro"
        changed = True

    return data, changed


def missing_pickup_fields(data: dict) -> list[str]:
    missing: list[str] = []
    if not data.get("direccion_recojo") and not data.get("zona"):
        missing.append("direccion_recojo")
    if not data.get("tipo_vendedor"):
        missing.append("tipo_vendedor")
    if data.get("peso_kg") is None or float(data.get("peso_kg") or 0) <= 0:
        missing.append("peso_kg")
    if not data.get("num_articulos") or int(data.get("num_articulos") or 0) < 1:
        missing.append("num_articulos")
    if not data.get("comprador_nombre") or not data.get("comprador_telefono"):
        missing.append("comprador")
    return missing


def missing_delivery_fields(data: dict) -> list[str]:
    missing: list[str] = []
    if not data.get("direccion_entrega") and not data.get("zona"):
        missing.append("direccion_entrega")
    return missing


def pickup_missing_prompt(missing: list[str]) -> str:
    if not missing:
        return ""
    first = missing[0]
    if first == "direccion_recojo":
        return "Para cotizarte el recojo, me falta tu dirección y zona en La Paz (ej. Sopocachi, Av. Ecuador 123)."
    if first == "tipo_vendedor":
        return "Me falta saber si el recojo es desde un local comercial o domicilio particular."
    if first == "peso_kg":
        return "Me falta el peso del paquete para cotizarte, ¿cuánto pesa más o menos (en kilos)?"
    if first == "num_articulos":
        return "Me falta saber cuántos paquetes o artículos vamos a recoger."
    if first == "comprador":
        return "Me faltan los datos del comprador (nombre y número de teléfono) para armar el envío."
    return "Me faltan algunos datos para cotizarte el recojo."


def delivery_missing_prompt(missing: list[str]) -> str:
    if not missing:
        return ""
    return "Me falta tu dirección y zona en La Paz para cotizarte la entrega a domicilio, ¿a dónde te lo llevamos?"


def next_pickup_state(data: dict) -> str:
    missing = missing_pickup_fields(data)
    if not missing:
        return "esperando_confirmacion_cotizacion"
    return {
        "direccion_recojo": "esperando_direccion_recojo",
        "tipo_vendedor": "esperando_tipo_local",
        "peso_kg": "esperando_peso_y_articulos",
        "num_articulos": "esperando_peso_y_articulos",
        "comprador": "esperando_comprador",
    }[missing[0]]


def next_delivery_state(data: dict) -> str:
    return "esperando_direccion_entrega" if missing_delivery_fields(data) else "esperando_confirmacion_cotizacion"


def describe_state_for_prompt(flow: ChatFlowState | None, just_paused: bool = False) -> str:
    """Inyecta el estado explícito y datos recopilados al prompt del LLM para evitar perder el hilo."""
    if flow is None:
        return ""
    missing = (
        missing_pickup_fields(flow.data or {})
        if flow.flow_type == "recojo"
        else missing_delivery_fields(flow.data or {})
    )
    label = STATE_LABELS.get(flow.state, flow.state)
    pause_note = (
        "ATENCIÓN: este flujo lleva más de 2 horas inactivo y está PAUSADO; pregunta primero: "
        f"'¿Seguimos con tu {flow.flow_type} pendiente o empezamos algo nuevo?'\n"
        if (just_paused or flow.status == "pausado")
        else ""
    )
    return (
        f"\nEstado actual de la máquina de estados para este chat_id:\n"
        f"- Flujo: {flow.flow_type} | Estado: {flow.state} ({label}) | Estatus: {flow.status}\n"
        f"- Datos ya recopilados (NO vuelvas a preguntar lo que ya está aquí): {flow.data}\n"
        f"- Datos faltantes antes de cotizar: {missing or 'ninguno (listo para cotizar/confirmar)'}\n"
        f"{pause_note}"
        "- Si el usuario pregunta otra cosa no relacionada, respóndele y al final recuérdale amablemente "
        f"que cuando quiera pueden seguir con su {flow.flow_type} ({label}).\n"
        "- Si faltan datos para cotizar, pregunta específicamente por el dato faltante "
        "(nunca digas 'no tengo datos para cotizar')."
    )


def reminder_suffix(flow: ChatFlowState) -> str:
    label = STATE_LABELS.get(flow.state, flow.state)
    return f" Cuando quieras seguimos con tu {flow.flow_type}, que estaba en el paso de {label}."


def sync_state_after_tool(
    db: Session,
    *,
    chat_id: str,
    phone: str,
    tool_name: str,
    tool_args: dict,
    tool_result: dict,
) -> None:
    """Sincroniza `chat_flow_states` cuando el LLM invoca herramientas de recojo o entrega."""
    if not get_settings().state_machine_enabled or not isinstance(tool_result, dict):
        return
    if tool_name == "cotizar_recojo" and tool_result.get("total_bs") is not None:
        cur = get_flow(db, chat_id, "recojo")
        data = dict(cur.data or {}) if cur else {}
        for k in ("tipo_vendedor", "zona", "peso_kg", "num_articulos"):
            if tool_args.get(k) not in (None, ""):
                data[k] = tool_args[k]
        data["total_cotizado_bs"] = tool_result["total_bs"]
        upsert_flow(
            db,
            chat_id=chat_id,
            phone=phone,
            flow_type="recojo",
            state="esperando_confirmacion_cotizacion",
            data=data,
            status="activo",
        )
    elif tool_name == "crear_pedido_recojo" and tool_result.get("ok"):
        cur = get_flow(db, chat_id, "recojo")
        data = dict(cur.data or {}) if cur else {}
        data["codigo"] = tool_result.get("codigo", "")
        data["pickup_id"] = tool_result.get("pickup_id")
        upsert_flow(
            db,
            chat_id=chat_id,
            phone=phone,
            flow_type="recojo",
            state="recojo_confirmado",
            data=data,
            status="completado",
        )
    elif tool_name == "cotizar_entrega" and tool_result.get("total_bs") is not None:
        cur = get_flow(db, chat_id, "entrega")
        data = dict(cur.data or {}) if cur else {}
        for k in ("vehiculo", "zona"):
            if tool_args.get(k) not in (None, ""):
                data[k] = tool_args[k]
        data["total_cotizado_bs"] = tool_result["total_bs"]
        upsert_flow(
            db,
            chat_id=chat_id,
            phone=phone,
            flow_type="entrega",
            state="esperando_confirmacion_cotizacion",
            data=data,
            status="activo",
        )
    elif tool_name == "crear_pedido_entrega" and tool_result.get("ok"):
        cur = get_flow(db, chat_id, "entrega")
        data = dict(cur.data or {}) if cur else {}
        data["codigo"] = tool_result.get("codigo", "")
        data["delivery_id"] = tool_result.get("delivery_id")
        upsert_flow(
            db,
            chat_id=chat_id,
            phone=phone,
            flow_type="entrega",
            state="entrega_confirmada",
            data=data,
            status="completado",
        )
