# Saturna — Aislamiento de Sesiones, Máquina de Estados y Formulario de Repartidor

Corrección aditiva (migración `0010`) de las tres fallas del Chat IA sin modificar el flujo base de paquetería, notificaciones ni QR de retiro.

## 1. Variables de entorno nuevas

| Variable | Valor por defecto | Qué controla |
|---|---|---|
| `SESSION_ISOLATION_ENABLED` | `true` | Activa memoria aislada por `session_id = chat_id` en la tabla `chat_sessions`. |
| `STATE_MACHINE_ENABLED` | `true` | Activa la máquina de estados persistida en `chat_flow_states` y la validación previa a cotizar. |
| `COURIER_FORM_ENABLED` | `true` | Desactiva el alta automática de repartidores desde el chat y envía solo el enlace del formulario. |
| `SESSION_TTL_HOURS` | `24` | Horas de inactividad tras las cuales la memoria de una sesión se limpia automáticamente. |
| `SESSION_MAX_MESSAGES` | `50` | Límite máximo de mensajes por sesión (ventana deslizante; descarta los más antiguos). |
| `STATE_PAUSE_HOURS` | `2` | Horas de inactividad tras las cuales un flujo abierto pasa a `pausado`. |
| `COURIER_FORM_URL` | `https://saturna-app.onrender.com/#/postular-repartidor` | Enlace configurable del formulario (puedes cambiarlo por Google Forms o Tally sin tocar código). |

## 2. Cómo funciona cada corrección

1. **Formulario de repartidor (`COURIER_FORM_ENABLED=true`):**
   - Si alguien escribe *"quiero ser deliveri"* o *"quiero ser repartidor"*, el bot **no crea ningún registro** en `couriers` y responde únicamente con `COURIER_FORM_URL`.
   - Si el teléfono ya tiene una postulación en estado `pendiente_verificacion`, responde *"Tu postulación está en revisión, te avisamos cuando esté aprobada"* sin reenviar el enlace ni duplicar registros.
2. **Máquina de estados por usuario y flujo (`chat_flow_states`):**
   - **Flujo recojo:** `inicio_recojo` → `esperando_direccion_recojo` → `esperando_tipo_local` → `esperando_peso_y_articulos` → `esperando_comprador` → `esperando_confirmacion_cotizacion` → `recojo_confirmado` → `recojo_en_curso` → `recojo_completado`.
   - **Flujo entrega:** `inicio_entrega` → `esperando_direccion_entrega` → `esperando_confirmacion_cotizacion` → `entrega_confirmada` → `entrega_en_curso` → `entrega_completada`.
   - Cambios de tema (*"mejor después"*, consulta de horarios, etc.) conservan el estado y el bot recuerda en qué paso estaba; con *"sigamos"* retoma exactamente donde quedó. Tras 2 horas pasa a `pausado` y pregunta si desea continuar o empezar algo nuevo.
3. **Aislamiento de sesión (`chat_sessions`):**
   - `session_id` = número normalizado en DM o JID en grupo (nunca compartido ni en memoria RAM).
   - TTL 24 h y ventana deslizante de 50 mensajes.
   - Antes de cotizar, valida todos los campos obligatorios y pregunta **específicamente por el dato faltante** (p. ej. el peso en kilos).

## 3. Pruebas de aceptación

Verificadas en `backend/tests/test_chat_fixes_acceptance.py`:
1. Dos teléfonos distintos enviando *"quiero enviar un paquete"* simultáneamente mantienen sesiones y estados completamente aislados.
2. Expiración TTL: tras superar `SESSION_TTL_HOURS`, el historial se vacía y la conversación empieza desde cero.
3. *"quiero ser deliveri"* devuelve solo el enlace del formulario, no crea fila en `couriers`, y tras postular no duplica ni reenvía el enlace.
4. Desvío de tema en medio de un recojo + *"sigamos"* retoma exactamente el paso pendiente (y tras >2h pregunta si seguir o empezar algo nuevo).
5. Recojo sin peso pregunta específicamente por el peso del paquete (nunca responde genéricamente *"no tengo datos para cotizar"*).
