# Saturna — Viabilidad económica

Este documento explica cómo gana dinero Saturna, cuánto le cuesta cada pedido y cuántos pedidos necesita para ser rentable.
Los números se calculan en el código (`backend/app/modules/logistics/economics.py`) y se pueden mover en vivo en la pestaña
**Viabilidad económica** del panel del Super Usuario (`/#/superadmin`), ideal para la demo de la feria.

> Todos los costos son **supuestos** configurables en `.env`. Verifica las tarifas vigentes de Meta (WhatsApp) y de Gemini
> antes de presentar cifras definitivas.

## 1. De dónde vienen los ingresos

| Fuente | Monto actual | Dónde se cambia |
|---|---:|---|
| Comisión por recojo (vendedor → paquetería) | Bs 3,00 | `COMMISSION_PICKUP_BS` |
| Comisión por entrega a domicilio (paquetería → cliente final) | Bs 3,00 | `COMMISSION_DELIVERY_BS` |
| Suscripción paquetería plan Básico | Bs 99/mes | `backend/app/core/plans.py` |
| Suscripción paquetería plan Premium | Bs 199/mes | `backend/app/core/plans.py` |

La comisión va **dentro del total** que paga el vendedor o el cliente; el chatbot nunca la muestra por separado.
El pago del repartidor (tarifa base, distancia, peso, lote) va directo al repartidor y **no** es ingreso de Saturna.

## 2. Cuánto cuesta cada pedido (costo variable)

| Concepto | Supuesto | Costo |
|---|---|---:|
| Plantilla de WhatsApp iniciada por Saturna | USD 0,012 × 12,10 | Bs 0,15 c/u |
| Recojo: 3 plantillas + 1 por cada paquete (aviso al comprador) | 2 paquetes por recojo | Bs 0,75 |
| Mensajes procesados por la IA (Gemini Flash-Lite) | 8 mensajes por pedido × USD 0,0005 | Bs 0,05 |
| **Costo variable por recojo** | | **Bs 0,80** |
| **Margen por recojo** (Bs 3 − 0,80) | | **Bs 2,20** |
| Margen por entrega a domicilio | 2 plantillas | Bs 2,68 |

Las respuestas del bot dentro de la ventana de 24 horas que abre el cliente **no se cobran** en WhatsApp; por eso
el costo se concentra en los avisos que inicia Saturna.

Costos fijos supuestos: **Bs 300/mes** (servidor, base de datos y dominio; para la feria pueden ser Bs 0 con planes gratuitos).

## 3. Escenarios (2 paquetes por recojo, 30 % piden envío a domicilio)

| Escenario | Recojos/mes | Suscripciones | Pago al equipo | Ingresos | Costos | Utilidad/mes | Equilibrio |
|---|---:|---|---:|---:|---:|---:|---:|
| Piloto feria | 100 | ninguna | Bs 0 | Bs 480 | Bs 399 | **Bs 81** | 79 recojos |
| Arranque | 300 | 2 Básico + 1 Premium | Bs 0 | Bs 1.837 | Bs 598 | **Bs 1.239** | cubierto por suscripciones |
| Arranque pagando a 2 personas | 300 | 2 Básico + 1 Premium | Bs 5.500 | Bs 1.837 | Bs 6.098 | **−Bs 4.261** | 1.419 recojos |
| Crecimiento pagando a 2 personas | 1.500 | 5 Básico + 3 Premium | Bs 5.500 | Bs 8.292 | Bs 7.288 | **Bs 1.004** | 1.237 recojos |

**Conclusión:** cada pedido deja margen positivo (unos Bs 3,80 por recojo contando las entregas a domicilio), así que el
modelo **es viable**: con ~80 recojos al mes ya cubre la infraestructura. Para pagar sueldos necesita **~1.200–1.400 recojos
al mes** (≈ 50 por día hábil en La Paz y El Alto), o subir la comisión / sumar más paqueterías suscritas.

## 4. Palancas para mejorar la rentabilidad

1. **Comisión por paquete y no solo por recojo** (un vendedor con 5 clientes paga 5 × comisión): con Bs 1 extra por paquete
   el margen por recojo sube de Bs 3,80 a ~Bs 5,80.
2. **Suscripción para vendedores frecuentes** (p. ej. Bs 49/mes con recojos con descuento).
3. **Consolidar avisos**: un solo mensaje al vendedor con el resumen del recojo en lugar de varios.
4. **Cupo de IA de la plataforma** (`PLATFORM_AI_MONTHLY_LIMIT`): limita el gasto máximo en IA si hay abuso.

## 5. Qué cambió en el código para que esto funcione

- Los mensajes de vendedores y repartidores **ya no consumen el cupo de IA del plan de una paquetería** (antes, con el plan
  gratuito, el bot se bloqueaba para todos los vendedores al mensaje 11). Ahora usan un cupo global de la plataforma.
- La comisión y los costos son configurables sin tocar código, y cada comisión se registra con el valor que se cotizó.
- Nuevo endpoint `GET /superadmin/economics` y pestaña **Viabilidad económica** con la proyección y el resultado real del mes.
