import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.phone import normalize_phone
from app.core.text import title_name
from app.core.timeutil import utcnow
from app.models import AIConversation, Package, Tenant, User
from app.modules.ai_agent import llm, logistics_tools, offline, session_store, state_machine, tools
from app.modules.logistics import service as log_svc
from app.modules.logistics.models import Courier, Seller
from app.modules.tenants import service as tenants

log = logging.getLogger("saturna.agent")
LIMIT_MSG = "Por ahora no puedo atender más consultas automáticas este mes. Acércate a ventanilla, por favor."
NO_PKG_MSG = "No encuentro paquetes asociados a tu número. Revisa que sea el mismo que dejaste en la paquetería."
MEMORY_TURNS = 6
# Vendedores y repartidores son clientes de la plataforma Saturna (no de una paquetería): sus mensajes
# no consumen el cupo de IA del plan de ninguna paquetería, sino un cupo global de la plataforma.
PLATFORM_ROLES = ("seller", "courier")
PLATFORM_LIMIT_MSG = (
    "Estamos con mucha demanda en este momento. Un asesor de Saturna te escribirá en breve para coordinar tu envío."
)


def _month_start():
    now = utcnow()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def platform_ai_limit_reached(db: Session) -> bool:
    limit = int(get_settings().platform_ai_monthly_limit or 0)
    if limit <= 0:
        return False
    used = db.scalar(
        select(func.count(AIConversation.id)).where(
            AIConversation.role.in_(PLATFORM_ROLES), AIConversation.created_at >= _month_start()
        )
    )
    return int(used or 0) >= limit


def resolve_context(
    db: Session,
    phone: str,
    tenant_scope: int | None,
    text: str = "",
    *,
    active_flow=None,
) -> tuple[tools.Ctx, Tenant | None]:
    """Identifica quién escribe: personal de una paquetería, repartidor, vendedor o comprador."""
    user = db.scalar(select(User).where(User.phone == phone, User.active.is_(True)))
    if user and (tenant_scope is None or user.tenant_id == tenant_scope):
        ctx = tools.Ctx(db=db, phone=phone, role=user.role, tenant_id=user.tenant_id, user_id=user.id)
        return ctx, db.get(Tenant, user.tenant_id)

    s = get_settings()
    if s.feature_couriers:
        courier = db.scalar(select(Courier).where(Courier.phone == phone))
        if courier is not None:
            default_t = (
                db.get(Tenant, tenant_scope)
                if tenant_scope
                else db.scalar(select(Tenant).where(Tenant.status == "active").order_by(Tenant.id))
            )
            ctx = tools.Ctx(db=db, phone=phone, role="courier", tenant_scope=default_t.id if default_t else None)
            return ctx, default_t

    tid: int | None = None
    match = offline.CODE.search(text or "")
    if match:
        code = match.group(0).upper()
        code_stmt = select(Package.tenant_id).where(Package.buyer_phone == phone, Package.code == code)
        if tenant_scope:
            code_stmt = code_stmt.where(Package.tenant_id == tenant_scope)
        tid = db.scalar(code_stmt)

    if tid is None:
        stmt = select(Package.tenant_id).where(Package.buyer_phone == phone).order_by(Package.id.desc())
        if tenant_scope:
            stmt = stmt.where(Package.tenant_id == tenant_scope)
        tid = db.scalar(stmt)

    if tid is None and logistics_tools.any_logistics_enabled():
        seller = db.scalar(select(Seller).where(Seller.phone == phone))
        has_active_flow = active_flow is not None
        wants_logistics = bool(logistics_tools.LOGISTICS_INTENT_RE.search(text or ""))
        if seller is not None or has_active_flow or wants_logistics:
            default_t = (
                db.get(Tenant, tenant_scope)
                if tenant_scope
                else (
                    db.get(Tenant, seller.tenant_id)
                    if (seller and seller.tenant_id)
                    else db.scalar(select(Tenant).where(Tenant.status == "active").order_by(Tenant.id))
                )
            )
            role = "buyer" if (active_flow is not None and active_flow.flow_type == "entrega") else "seller"
            ctx = tools.Ctx(db=db, phone=phone, role=role, tenant_scope=default_t.id if default_t else None)
            return ctx, default_t

    effective_scope = tenant_scope or tid
    ctx = tools.Ctx(db=db, phone=phone, role="buyer", tenant_scope=effective_scope)
    return ctx, (db.get(Tenant, tid) if tid else None)


def _recent_history(db: Session, tenant_id: int, phone: str) -> list[dict]:
    """Recupera los últimos turnos del chat (solo de ese tenant y teléfono) para memoria multi-turno."""
    rows = db.scalars(
        select(AIConversation)
        .where(AIConversation.tenant_id == tenant_id, AIConversation.phone == phone)
        .order_by(AIConversation.id.desc())
        .limit(MEMORY_TURNS)
    ).all()
    history: list[dict] = []
    for row in reversed(rows):
        if row.user_message:
            history.append({"role": "user", "content": row.user_message})
        if row.reply:
            history.append({"role": "assistant", "content": row.reply})
    return history


def _fallback_params(db: Session, ctx: tools.Ctx, tenant: Tenant) -> list[str] | None:
    if ctx.role != "buyer":
        return None
    pkg = db.get(Package, ctx.last_package_id) if ctx.last_package_id else None
    if pkg is None:
        pkg = db.scalar(
            select(Package)
            .where(Package.buyer_phone == ctx.phone, Package.tenant_id == tenant.id)
            .order_by(Package.id.desc())
        )
    if pkg is None:
        return None
    return [title_name(pkg.buyer_name) or "Cliente", pkg.code, tenant.name]


YES_RE = re.compile(r"^\W*(s[ií]|si+|ok|dale|confirmo|acepto|de acuerdo|claro|listo)\b", re.I)
NO_RE = re.compile(r"^\W*(no|cancela\w*|rechazo|no gracias)\b", re.I)


def _direct_reply(db: Session, phone: str, text: str, reply: str, role: str, tenant_scope, session_id) -> dict:
    s = get_settings()
    if s.session_isolation_enabled:
        session_store.append_turn(db, session_id, phone, text, reply)
    default_t = (
        db.get(Tenant, tenant_scope)
        if tenant_scope
        else db.scalar(select(Tenant).where(Tenant.status == "active").order_by(Tenant.id))
    )
    db.add(
        AIConversation(
            tenant_id=default_t.id if default_t else None,
            phone=phone,
            role=role,
            user_message=text,
            reply=reply,
            tools_used=[],
        )
    )
    db.commit()
    return {
        "reply": reply,
        "outbox": [],
        "role": role,
        "tools": [],
        "mode": "offline",
        "tenant_id": default_t.id if default_t else None,
        "package_id": None,
        "fallback_params": None,
        "limit_reached": False,
        "session_id": session_id,
    }


def handle_message(
    db: Session,
    raw_phone: str,
    text: str,
    tenant_scope: int | None = None,
    *,
    chat_id: str | None = None,
) -> dict:
    try:
        phone = normalize_phone(raw_phone)
    except ValueError:
        return {
            "reply": "Número inválido.",
            "outbox": [],
            "role": "buyer",
            "tools": [],
            "mode": "offline",
            "tenant_id": None,
            "package_id": None,
            "fallback_params": None,
            "limit_reached": False,
        }

    s = get_settings()
    session_id = session_store.resolve_session_id(phone, chat_id)

    # Envío inmediato: el cliente responde SÍ/NO al precio de entrega que le ofrecimos
    if s.feature_first_mile_pickup:
        pending = log_svc.find_pending_immediate_for_buyer(db, phone)
        answer = YES_RE.search(text or "") and "sí" or (NO_RE.search(text or "") and "no")
        if pending is not None and answer:
            buyer_reply = log_svc.buyer_answer_immediate(db, pending, accepted=answer == "sí")
            return _direct_reply(db, phone, text, buyer_reply, "buyer", tenant_scope, session_id)

    # Falla 1: si está habilitado el formulario de repartidor, el bot SIEMPRE guía al formulario sin dar de alta
    is_courier = (
        db.scalar(select(Courier.id).where(Courier.phone == phone, Courier.status == "activo")) is not None
    )
    if (
        s.courier_form_enabled
        and s.feature_couriers
        and not is_courier
        and logistics_tools.COURIER_APPLY_RE.search(text or "")
        and not logistics_tools.ORDER_CODE_RE.search(text or "")
        and "calific" not in (text or "").lower()
    ):
        form_reply = logistics_tools.courier_application_reply(db, phone)
        if s.session_isolation_enabled:
            session_store.append_turn(db, session_id, phone, text, form_reply)
        default_t = (
            db.get(Tenant, tenant_scope)
            if tenant_scope
            else db.scalar(select(Tenant).where(Tenant.status == "active").order_by(Tenant.id))
        )
        db.add(
            AIConversation(
                tenant_id=default_t.id if default_t else None,
                phone=phone,
                role="seller",
                user_message=text,
                reply=form_reply,
                tools_used=[],
            )
        )
        db.commit()
        return {
            "reply": form_reply,
            "outbox": [],
            "role": "seller",
            "tools": [],
            "mode": "offline",
            "tenant_id": default_t.id if default_t else None,
            "package_id": None,
            "fallback_params": None,
            "limit_reached": False,
            "session_id": session_id,
        }

    active_flow = None
    just_paused = False
    if s.state_machine_enabled:
        active_flow, just_paused = state_machine.get_active_flow(db, session_id)

    ctx, tenant = resolve_context(db, phone, tenant_scope, text, active_flow=active_flow)
    ctx.chat_id = session_id
    if s.state_machine_enabled and active_flow is not None:
        ctx.flow_prompt_note = state_machine.describe_state_for_prompt(active_flow, just_paused=just_paused)

    if tenant is None:
        return {
            "reply": NO_PKG_MSG,
            "outbox": [],
            "role": ctx.role,
            "tools": [],
            "mode": "offline",
            "tenant_id": None,
            "package_id": None,
            "fallback_params": None,
            "limit_reached": False,
            "session_id": session_id,
        }

    is_platform_chat = ctx.role in PLATFORM_ROLES
    limit_hit = platform_ai_limit_reached(db) if is_platform_chat else tenants.limit_reached(db, tenant, "ai_queries")
    if limit_hit:
        limit_reply = PLATFORM_LIMIT_MSG if is_platform_chat else LIMIT_MSG
        db.add(
            AIConversation(
                tenant_id=tenant.id,
                phone=phone,
                role=ctx.role,
                user_message=text,
                reply=limit_reply,
                tools_used=[],
            )
        )
        db.commit()
        return {
            "reply": limit_reply,
            "outbox": [],
            "role": ctx.role,
            "tools": [],
            "mode": "offline",
            "tenant_id": tenant.id,
            "package_id": None,
            "fallback_params": _fallback_params(db, ctx, tenant),
            "limit_reached": True,
            "session_id": session_id,
        }

    if s.session_isolation_enabled:
        history, _expired = session_store.load_history(db, session_id)
    else:
        history = _recent_history(db, tenant.id, phone)

    flow_before_ts = active_flow.updated_at if (active_flow and active_flow.status == "activo") else None
    used: list[str] = []
    mode = "offline"
    try:
        if s.active_llm_api_key:
            ctx.llm_mode = True
            reply, used = llm.run(ctx, text, history=history)
            mode = "llm"
        else:
            reply, used = offline.respond(ctx, text, history=history)
    except Exception as exc:  # si el LLM falla (red, 429/límite externo, etc.), responde el agente por reglas
        log.error("Fallo del LLM; usando agente offline: %s", str(exc)[:300])
        ctx.outbox.clear()
        ctx.llm_mode = False
        reply, used = offline.respond(ctx, text, history=history)
        mode = "offline"

    reply = reply or "No pude entender tu consulta. ¿Me envías el código de tu paquete (SAT-XXXXXX)?"

    # Si había un flujo activo y este turno fue fuera de tema (el estado no cambió), recuerda el paso pendiente
    if s.state_machine_enabled and active_flow is not None and flow_before_ts is not None and not just_paused:
        db.refresh(active_flow)
        if active_flow.status == "activo" and active_flow.updated_at == flow_before_ts:
            reminder = state_machine.reminder_suffix(active_flow)
            if "seguimos con tu" not in reply.lower():
                reply = f"{reply}{reminder}"

    if s.session_isolation_enabled:
        session_store.append_turn(db, session_id, phone, text, reply)

    if not is_platform_chat:
        tenants.increment(db, tenant.id, "ai_queries")
    db.add(
        AIConversation(
            tenant_id=tenant.id,
            phone=phone,
            role=ctx.role,
            user_message=text,
            reply=reply,
            tools_used=used,
        )
    )
    db.commit()
    return {
        "reply": reply,
        "outbox": ctx.outbox,
        "role": ctx.role,
        "tools": used,
        "mode": mode,
        "tenant_id": tenant.id,
        "package_id": ctx.last_package_id,
        "fallback_params": _fallback_params(db, ctx, tenant),
        "limit_reached": False,
        "session_id": session_id,
    }
