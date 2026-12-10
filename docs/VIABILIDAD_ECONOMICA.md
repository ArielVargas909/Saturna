# Saturna — Viabilidad económica

Cómo gana dinero Saturna, cuánto le cuesta cada pedido y cuántos pedidos necesita para ser rentable.
Los números se calculan en `backend/app/modules/logistics/economics.py` y se mueven en vivo en la pestaña
**Viabilidad económica** del Super Usuario (`/#/superadmin`), con una tabla que compara los dos modelos de cobro.

> Todos los costos son supuestos configurables en `.env`. Fuentes y fecha en la sección 6.

## 1. Modelo de cobro: prepago por paquete (`BILLING_MODE=prepago`, por defecto)

| Quién paga | Qué paga | Cómo |
|---|---|---|
| Vendedor → Saturna | **Bs 2,50 por paquete** (1 crédito), +1 crédito si es envío inmediato | Compra créditos por adelantado con el QR de Saturna: 20 por Bs 50, 50 por Bs 115, 100 por Bs 210. Al registrarse recibe 10 de regalo. |
| Vendedor → repartidor | Solo la tarifa del recojo (Bs 8–12 base + distancia + lote) | Efectivo o QR del repartidor. Se la queda entera. |
| Cliente → repartidor | Solo la tarifa de entrega (envío inmediato o a domicilio) | Efectivo o QR del repartidor. |
| Paquetería → Saturna | Bs 3 por cada entrega a domicilio que pide por Saturna | Se le factura a fin de mes (`COMMISSION_DELIVERY_BS`). |
| Paquetería → Saturna | Suscripción Bs 99/199 (opcional) | Recomendado: gratis el primer año para atraerlas. |

Por qué se cambió (antes `BILLING_MODE=comision`: Bs 3 escondidos dentro del total que cobraba el repartidor):

- **Sin cobranza ni deuda**: el dinero de Saturna entra antes del servicio. Ya no hay que perseguir al repartidor
  por la comisión que cobró en efectivo ni custodiar lo que le pagaban por QR (riesgo legal de manejar dinero ajeno).
- **Cobra por paquete, no por recojo**: cada paquete genera mensajes de WhatsApp; ahora cada paquete también genera ingreso.
- **Tarifa visible**: la Ley 1733 (2026) pide el IVA separado en la factura; un cargo escondido no se puede facturar bien.

El modo anterior sigue disponible con `BILLING_MODE=comision`.

## 2. Costo de un recojo (2 paquetes, 30 % con entrega a domicilio)

| Concepto | Prepago | Comisión (anterior) |
|---|---:|---:|
| Ingreso de Saturna | Bs 6,80 | Bs 4,80 |
| IVA 13 % + IT 3 % | −Bs 0,99 | −Bs 0,70 |
| WhatsApp: ~13,8 mensajes × Bs 0,135 | −Bs 1,86 | −Bs 1,86 |
| IA (Gemini Flash-Lite) | −Bs 0,05 | −Bs 0,05 |
| Comisión en efectivo que no se recupera (5 %) | Bs 0 | −Bs 0,24 |
| **Contribución por recojo** | **Bs 3,90** | **Bs 1,95** |

**Desde el 1-oct-2026 Meta cobra también las respuestas del bot** dentro de las 24 h (USD 0,0113 c/u en Bolivia,
después de 1.000 gratis al mes por número). Antes este documento las daba por gratis y sobreestimaba el margen.
Para ahorrar, ya no se manda el aviso "el repartidor recibió tu paquete" (el vendedor está presente cuando se
escanea su QR) y solo se avisa a 1 repartidor por pedido nuevo (`OFFER_NOTIFY_COURIERS`).

## 3. Punto de equilibrio (prepago)

Costos fijos: Bs 850/mes (Render y Neon de pago, dominio, contador y facturación).

| Escenario | Recojos/mes | Utilidad/mes | Equilibrio |
|---|---:|---:|---:|
| Solo infraestructura | 300 | Bs 456 | 218 recojos/mes |
| Pagando 2 personas (Bs 5.500) | 1.000 | −Bs 2.311 | 1.629 recojos/mes (~65 por día hábil) |
| Pagando 2 personas | 2.000 | Bs 1.593 | 1.629 recojos/mes |

Con el modelo anterior (comisión) el equilibrio pagando 2 personas era de ~3.260 recojos/mes, el doble.

## 4. Palancas

1. Subir el precio del crédito a Bs 3 en paquetes chicos (20 por Bs 60) y mantener el descuento por volumen.
2. Menos mensajes por pedido: un resumen único al vendedor y más uso del portal web (no cuesta mensajes).
3. Plan mensual para vendedores frecuentes (p. ej. Bs 79 con 40 paquetes incluidos).
4. Cobrar a la paquetería Bs 0,50 por paquete recibido por Saturna cuando reciba más de 300 al mes.

## 5. Dónde está en el código

- Créditos: `backend/app/modules/logistics/credits.py` (saldo, consumo, devolución si se cancela, compra).
- El pedido no se crea sin créditos (HTTP 402 con instrucciones para recargar): `service.create_pickup_order`.
- La central carga las compras verificadas en el panel del Super Usuario (sección *Créditos de vendedores*).
- El vendedor consulta su saldo escribiendo "créditos" al bot.

## 6. Fuentes (consultadas el 10-dic-2026)

- Meta, precios de WhatsApp Business Platform: https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing
- Tarifas por país (Resto de Latinoamérica, USD 0,0113): https://contactship.ai/en/blog/whatsapp-business-api-pricing-latin-america-2026
- Dólar oficial Bs 11,96 (2-dic-2026): https://correodelsur.com/economia/20261202/vuelve-a-subir-el-dolar-oficial-y-se-acerca-a-los-12-bolivianos.html
- Ley 1733 de alivio tributario (IVA separado): https://eju.tv/2026/06/alivio-tributario-cambia-las-reglas-despues-de-40-anos/
- Vigencia del IT 3 % tras las reformas de 2026: por confirmar con un contador (el cálculo lo incluye por prudencia).
