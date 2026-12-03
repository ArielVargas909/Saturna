"""Pruebas de aceptación para las 3 correcciones del Chat IA:
1) Aislamiento de memoria entre conversaciones (session_id = chat_id, ventana 50 mensajes).
2) TTL de 24h (o TTL reducido en prueba) limpia la memoria expirada.
3) Registro de repartidor vía formulario configurable (NO alta automática, sin duplicados).
4) Máquina de estados persistida por usuario/flujo (desvío de tema, 'sigamos' y pausa > 2h).
5) Verificación previa a cotizar (pregunta específicamente por el dato faltante, ej. peso).
"""
from datetime import timedelta

from sqlalchemy import select

from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.db.session import SessionLocal
from app.modules.ai_agent import service as agent_svc
from app.modules.ai_agent import session_store, state_machine
from app.modules.ai_agent.session_models import ChatFlowState, ChatSession
from app.modules.logistics.models import Courier


def _seed_tenant(client):
    r = client.post(
        "/auth/register",
        json={
            "tenant_name": "Paquetería Illimani Chat",
            "name": "Dueña Chat",
            "email": "chatadmin@saturna.com",
            "password": "password123",
            "phone": "59170003333",
            "zone": "La Paz",
        },
    )
    assert r.status_code == 201, r.text


def _offline_mode(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_api_key", "")
    monkeypatch.setattr(s, "gemini_api_key", "")
    monkeypatch.setattr(s, "whatsapp_token", "")
    monkeypatch.setattr(s, "whatsapp_phone_id", "")
    monkeypatch.setattr(s, "session_isolation_enabled", True)
    monkeypatch.setattr(s, "state_machine_enabled", True)
    monkeypatch.setattr(s, "courier_form_enabled", True)
    return s


def test_acceptance_1_session_isolation_and_50_message_sliding_window(client, monkeypatch):
    """Dos teléfonos distintos envían 'quiero enviar un paquete' simultáneamente sin mezclar contextos."""
    _seed_tenant(client)
    s = _offline_mode(monkeypatch)
    monkeypatch.setattr(s, "session_max_messages", 50)

    with SessionLocal() as db:
        # Usuario A inicia recojo en Sopocachi, local comercial
        r_a1 = agent_svc.handle_message(db, "59171110001", "Quiero enviar un paquete desde Av. Ecuador 100, Sopocachi")
        # Usuario B inicia recojo en Miraflores, domicilio particular
        r_b1 = agent_svc.handle_message(db, "59172220002", "Quiero enviar un paquete desde Av. Saavedra 500, Miraflores")

        assert r_a1["session_id"] == "59171110001"
        assert r_b1["session_id"] == "59172220002"
        assert r_a1["session_id"] != r_b1["session_id"]

        # Usuario A indica local comercial y 2 kilos; Usuario B indica domicilio y 6 kilos
        agent_svc.handle_message(db, "59171110001", "Es un local comercial, pesa 2 kilos")
        agent_svc.handle_message(db, "59172220002", "Es domicilio particular, pesa 6 kilos")

        flow_a = state_machine.get_flow(db, "59171110001", "recojo")
        flow_b = state_machine.get_flow(db, "59172220002", "recojo")
        assert flow_a is not None and flow_b is not None
        assert flow_a.data["zona"] == "Sopocachi"
        assert flow_a.data["tipo_vendedor"] == "local_comercial"
        assert flow_a.data["peso_kg"] == 2.0
        assert flow_b.data["zona"] == "Miraflores"
        assert flow_b.data["tipo_vendedor"] == "domicilio_particular"
        assert flow_b.data["peso_kg"] == 6.0

        # Verificar ventana deslizante de 50 mensajes en una sesión (grupos también usan su propio JID)
        group_jid = "1203630111222333@g.us"
        for i in range(30):  # 30 turnos = 60 mensajes -> debe recortar a los últimos 50
            session_store.append_turn(db, group_jid, "59171110001", f"msg-{i}", f"rep-{i}")
        hist, expired = session_store.load_history(db, group_jid)
        assert expired is False
        assert len(hist) == 50
        assert hist[0]["content"] == "msg-5"
        assert hist[-1]["content"] == "rep-29"


def test_acceptance_2_session_ttl_expiration(client, monkeypatch):
    """Tras superar el TTL (25h con TTL=24h), la memoria de la sesión se limpia y empieza desde cero."""
    _seed_tenant(client)
    s = _offline_mode(monkeypatch)
    monkeypatch.setattr(s, "session_ttl_hours", 24.0)

    with SessionLocal() as db:
        session_store.append_turn(db, "59173330003", "59173330003", "Hola", "Hola, ¿en qué te ayudo?")
        hist_now, exp_now = session_store.load_history(db, "59173330003")
        assert exp_now is False and len(hist_now) == 2

        # Simula 25 horas de inactividad
        row = db.get(ChatSession, "59173330003")
        assert row is not None
        row.last_activity_at = utcnow() - timedelta(hours=25)
        db.commit()

        hist_after, exp_after = session_store.load_history(db, "59173330003")
        assert exp_after is True
        assert hist_after == []


def test_acceptance_3_courier_registration_sends_form_only_never_creates_db_row(client, monkeypatch):
    """'quiero ser deliveri' solo responde con enlace al formulario, sin crear fila en couriers ni duplicar."""
    _seed_tenant(client)
    s = _offline_mode(monkeypatch)
    monkeypatch.setattr(s, "courier_form_url", "https://forms.gle/saturna-repartidores-demo")

    with SessionLocal() as db:
        r1 = agent_svc.handle_message(db, "59174440004", "Hola, quiero ser deliveri")
        assert "https://forms.gle/saturna-repartidores-demo" in r1["reply"]
        assert "formulario" in r1["reply"].lower()
        assert db.scalar(select(Courier).where(Courier.phone == "59174440004")) is None

        # Si vuelve a escribir sin haber llenado el formulario, sigue sin crear registro
        r2 = agent_svc.handle_message(db, "59174440004", "quiero ser deliveri porfa")
        assert "https://forms.gle/saturna-repartidores-demo" in r2["reply"]
        assert db.scalar(select(Courier).where(Courier.phone == "59174440004")) is None

    # Ahora el postulante llena el formulario externo/web (POST /logistics/couriers/register)
    form_submit = client.post(
        "/logistics/couriers/register",
        json={
            "phone": "59174440004",
            "name": "Mario Apaza",
            "ci_number": "8372615 LP",
            "vehicle_type": "scooter",
            "zones": ["Centro", "Sopocachi", "Villa Fátima", "Cota Cota"],
            "accepted_liability": True,
            "ci_front_media_ref": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/front",
            "ci_back_media_ref": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/back",
            "rejap_media_ref": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/rejap",
            "vehicle_media_ref": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/scooter",
        },
    )
    assert form_submit.status_code == 201, form_submit.text
    assert form_submit.json()["status"] == "pendiente_verificacion"
    assert "Villa Fátima" in form_submit.json()["zones"]
    assert {d["doc_type"] for d in form_submit.json()["documents"]} == {
        "ci_anverso",
        "ci_reverso",
        "rejap",
        "vehiculo",
    }

    # Si vuelve a escribir mientras está en revisión -> avisa sin reenviar link ni duplicar
    with SessionLocal() as db:
        r3 = agent_svc.handle_message(db, "59174440004", "quiero ser repartidor")
        assert "en revisión" in r3["reply"].lower()
        assert "https://forms.gle/saturna-repartidores-demo" not in r3["reply"]
        all_rows = db.scalars(select(Courier).where(Courier.phone == "59174440004")).all()
        assert len(all_rows) == 1


def test_acceptance_4_state_machine_offtopic_resume_and_2h_pause(client, monkeypatch):
    """Iniciar recojo, responder a medias, cambiar de tema, decir 'sigamos' -> retoma el paso exacto; >2h pausa."""
    _seed_tenant(client)
    _offline_mode(monkeypatch)

    with SessionLocal() as db:
        # Paso 1: inicia recojo con dirección y tipo, falta peso
        r1 = agent_svc.handle_message(
            db, "59175550005", "Quiero enviar un paquete desde Av. Arce 200, San Jorge, local comercial"
        )
        assert "peso" in r1["reply"].lower()
        flow = state_machine.get_flow(db, "59175550005", "recojo")
        assert flow is not None and flow.state == "esperando_peso_y_articulos"

        # Paso 2: usuario se desvía con una pregunta de otro tema -> el bot responde y recuerda el paso
        r_off = agent_svc.handle_message(db, "59175550005", "¿Qué paqueterías aliadas recomiendan?")
        assert "seguimos con tu recojo" in r_off["reply"].lower()

        # Paso 3: usuario pausa explícitamente y luego dice "sigamos" -> retoma donde quedó (peso)
        r_pause = agent_svc.handle_message(db, "59175550005", "mejor después")
        assert "pausamos" in r_pause["reply"].lower()
        r_resume = agent_svc.handle_message(db, "59175550005", "sigamos")
        assert "peso" in r_resume["reply"].lower()

        # Paso 4: abandono por > 2 horas -> estado pasa a pausado y pregunta si seguir o empezar algo nuevo
        flow = db.scalar(select(ChatFlowState).where(ChatFlowState.chat_id == "59175550005"))
        assert flow is not None
        flow.updated_at = utcnow() - timedelta(hours=3)
        db.commit()

        r_stale = agent_svc.handle_message(db, "59175550005", "hola")
        assert "seguimos con tu recojo pendiente o empezamos algo nuevo" in r_stale["reply"].lower()


def test_acceptance_5_quote_with_missing_weight_asks_specifically_for_weight(client, monkeypatch):
    """Iniciar recojo sin peso pregunta específicamente por el peso, jamás 'no tengo datos para cotizar'."""
    _seed_tenant(client)
    _offline_mode(monkeypatch)

    with SessionLocal() as db:
        r1 = agent_svc.handle_message(
            db,
            "59176660006",
            "Quiero enviar un paquete desde Calle Murillo 450, Centro, domicilio particular, para Ana Quispe 71234567",
        )
        low = r1["reply"].lower()
        assert "peso" in low
        assert "no tengo datos para cotizar" not in low

        # Al dar el peso (3 kilos), ahora sí cotiza y pasa a esperando_confirmacion_cotizacion
        r2 = agent_svc.handle_message(db, "59176660006", "Pesa 3 kilos")
        assert "Bs 15.00" in r2["reply"]
        assert "agendamos" in r2["reply"].lower()
        flow = state_machine.get_flow(db, "59176660006", "recojo")
        assert flow is not None and flow.state == "esperando_confirmacion_cotizacion"
