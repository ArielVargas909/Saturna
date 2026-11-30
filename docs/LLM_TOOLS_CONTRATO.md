# Saturna — Contrato de Tools del LLM y Matriz RBAC

Este documento define las herramientas (`tools`) expuestas al modelo de lenguaje y las reglas estrictas de aislamiento de información por rol.

## 1. Matriz RBAC de Visibilidad (5 Roles)

| Dato / Capacidad | Super Usuario (`super_admin`) | Paquetería Aliada (`owner`/`operator`) | Repartidor (`courier`) | Vendedor (`seller`) | Cliente Final (`buyer`) |
|---|---|---|---|---|---|
| Comisiones plataforma (`Bs 3` / `Bs 0`) | Sí (panel + informes CSV/PDF) | **NO** | **NO** | **NO** | **NO** |
| Informes económicos (diario/semanal/mensual/anual) | Sí (login separado + 2FA) | **NO** | **NO** | **NO** | **NO** |
| Directorio y precios de otras aliadas | Sí (CRUD completo) | **NO** | **NO** | Solo recomendación de aliadas sin desglose interno | **NO** |
| Paquetes propios + contenido declarado | Sí (todos) | Sí (solo los suyos) | Solo asignados activos | Solo sus envíos | Solo su pedido |
| Repartidores (nombre, foto, tel, vehículo, rating) | Todos (aprueba/suspende) | Solo los asignados a SUS paquetes | Solo su perfil | Nombre asignado | Nombre asignado |
| Dirección y teléfono de contacto | Siempre | De sus paquetes | **Solo mientras está activo** (se oculta al finalizar) | Propios | Propios |
| Total a pagar / ganancias propias | Desglose completo | Operativo (sin desglose plataforma) | Solo su ganancia por pedido | **Solo TOTAL** (sin desglose) | **Solo TOTAL** (o sin costo adicional en mostrador) |

---

## 2. Regla de Oro sobre Información Sensible en WhatsApp

La IA **jamás** recibe en sus herramientas de vendedor/cliente/repartidor la comisión de plataforma ni el desglose interno de paquetería (están filtrados en el servidor). Ante preguntas directas:
- **Si preguntan "¿cuánto gana la plataforma conmigo?":**
  > *"Esa información es interna, pero puedo ayudarte con el estado de tu envío o cotizar un nuevo recojo."*
- **Si preguntan "¿cuánto es de paquetería?":**
  > *"El total incluye todo el servicio puerta a puerta; el detalle interno lo maneja la paquetería directamente contigo si lo necesitas."*

---

## 3. Contratos de Entrada / Salida de Tools del LLM

### `cotizar_recojo` (roles: `seller`, `buyer`)
- **Entrada:** `{ tipo_vendedor: "local_comercial"|"domicilio_particular", zona, km_adicionales, peso_kg, voluminoso, num_articulos, ventana_restringida, tarifa_paqueteria_bs, entrega_opcional_bs }`
- **Salida expuesta al LLM:** `{ total_bs, moneda: "Bs", zona, tipo_vendedor, peso_kg, cantidad_articulos, nota }` *(desglose interno guardado solo en DB para Super Usuario)*.

### `cotizar_entrega` (roles: `buyer`)
- **Entrada:** `{ vehiculo: "moto"|"bici", zona, km_adicionales, nocturno, tarifa_paqueteria_bs }`
- **Salida expuesta al LLM:** `{ total_bs, moneda: "Bs", vehiculo, zona, horario_nocturno, nota }`.

### `recomendar_paqueteria` (roles: `seller`, `buyer`)
- **Entrada:** `{ zona, peso_kg, nombre_consulta }`
- **Salida:** `{ rango_peso, peso_kg, zona_buscada, aliadas: [...], es_aliada_encontrada, aviso_no_aliada?, referencia_comparativa? }` *(solo aliadas curadas; Correos de Bolivia `Bs 5 ≤ 2kg` solo como referencia ligera)*.

### `crear_pedido_recojo` (roles: `seller`, `buyer`)
- **Entrada:** `{ nombre_vendedor, direccion_recojo, zona, tipo_vendedor, km_adicionales, peso_kg, voluminoso, num_articulos, ventana_restringida, horario, paqueteria_destino, partner_center_id, comprador_nombre, comprador_telefono, comprador_zona, comprador_direccion, contenido, cobro_destino, monto_cobro_destino_bs }`
- **Salida:** `{ ok, pickup_id, codigo, estado, paqueteria_destino, total_bs, qr_ingreso_token, nota }`.

### `crear_pedido_entrega` (roles: `buyer`)
- **Entrada:** `{ direccion_entrega, zona, vehiculo, km_adicionales, nocturno, codigo_paquete, nombre_cliente }`
- **Salida:** `{ ok, delivery_id, codigo, estado, vehiculo, total_bs, nota }`.

### `validar_qr` (rol: `courier`)
- **Entrada:** `{ token, delivery_id? }`
- **Salida:** `{ ok, mensaje, delivery_id, codigo, estado, metodo_validacion: "qr", validado_en, repartidor_telefono }` *(sin campo de comisión)*.

### `generar_pin_respaldo` (rol: `buyer`) / `validar_pin` (rol: `courier`)
- **Salida `generar_pin_respaldo`:** `{ ok, delivery_id, codigo, pin: "6 dígitos", vence, nota }`.
- **Salida `validar_pin`:** `{ ok, mensaje, delivery_id, codigo, estado, metodo_validacion: "pin", validado_en }`.

### `registrar_evidencia` (rol: `courier`)
- **Entrada:** `{ tipo_pedido: "pickup"|"delivery", pedido_id?, etapa, media_ref, nota }`
- **Salida:** `{ ok, evidence_id, order_kind, order_id, codigo, estado, etapa, requiere_qr_ingreso?, mensaje? }`.

### `calificar_repartidor` (roles: `seller`, `buyer`)
- **Entrada:** `{ estrellas: 1..5, tipo_pedido, pedido_id?, comentario }`
- **Salida:** `{ ok, courier_id, repartidor, estrellas, promedio_actual, total_calificaciones, bloqueado_7_dias }`.

### `consultar_estado` (roles: `seller`, `buyer`, `courier`, `owner`)
- **Entrada:** `{ codigo? }`
- **Salida:** `{ tipo, id, codigo, estado, zona?, paqueteria_destino?, repartidor, total_bs }`.

### `ver_mi_pedido_asignado` (rol: `courier`)
- **Salida:** `{ repartidor, estado_cuenta, promedio, recojos: [...], entregas: [...] }` *(dirección y contacto aparecen como `"[oculto tras entrega]"` cuando el pedido ya cerró)*.
