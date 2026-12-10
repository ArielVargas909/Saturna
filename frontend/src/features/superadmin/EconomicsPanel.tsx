import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ErrorNote, Field, Loading } from "../../components/ui";
import { superAdminApi, type EconomicsParams } from "./api";

const bs = (n: number) =>
  `Bs ${n.toLocaleString("es-BO", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const FIELDS: {
  key: Exclude<keyof EconomicsParams, "modo_cobro">;
  label: string;
  step: number;
  hint?: string;
}[] = [
  { key: "recojos_mes", label: "Recojos por mes", step: 10 },
  {
    key: "paquetes_por_recojo",
    label: "Paquetes por recojo",
    step: 0.5,
    hint: "Promedio de clientes por vendedor",
  },
  {
    key: "porcentaje_entrega",
    label: "% que pide envío a domicilio",
    step: 0.05,
    hint: "0 a 1 (0,3 = 30 %)",
  },
  {
    key: "suscripciones_basico",
    label: "Paqueterías en plan Básico",
    step: 1,
    hint: "Recomendado: 0 el primer año (gratis para atraerlas)",
  },
  { key: "suscripciones_premium", label: "Paqueterías en plan Premium", step: 1 },
  {
    key: "costo_equipo_bs",
    label: "Pago al equipo (Bs/mes)",
    step: 500,
    hint: "0 si solo cubres infraestructura",
  },
];

export default function EconomicsPanel() {
  const [params, setParams] = useState<EconomicsParams>({
    recojos_mes: 300,
    paquetes_por_recojo: 2,
    porcentaje_entrega: 0.3,
    suscripciones_basico: 0,
    suscripciones_premium: 0,
    costo_equipo_bs: 0,
    modo_cobro: "",
  });
  const q = useQuery({
    queryKey: ["superadmin-economics", params],
    queryFn: () => superAdminApi.economics(params),
    placeholderData: (prev) => prev,
  });
  const p = q.data?.proyeccion;
  const m = q.data?.mes_actual;

  return (
    <div className="space-y-4">
      <section className="grid gap-3 rounded-2xl border border-slate-200 bg-white p-4 sm:grid-cols-3">
        {FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint}>
            <input
              className="input"
              type="number"
              min={0}
              step={f.step}
              value={params[f.key]}
              onChange={(e) =>
                setParams((cur) => ({ ...cur, [f.key]: Number(e.target.value) || 0 }))
              }
            />
          </Field>
        ))}
        <Field label="Modelo de cobro" hint="Vacío = el configurado en el servidor">
          <select
            className="input"
            value={params.modo_cobro}
            onChange={(e) =>
              setParams((cur) => ({
                ...cur,
                modo_cobro: e.target.value as EconomicsParams["modo_cobro"],
              }))
            }
          >
            <option value="">Configurado ({q.data?.proyeccion.modo_cobro ?? "…"})</option>
            <option value="prepago">Prepago por paquete (recomendado)</option>
            <option value="comision">Comisión Bs 3 cobrada por el repartidor</option>
          </select>
        </Field>
      </section>
      <ErrorNote error={q.error} />
      {!p ? (
        <Loading />
      ) : (
        <>
          <section className="grid gap-3 sm:grid-cols-4">
            {[
              [
                `Ingresos (${p.modo_cobro})`,
                bs(p.mensual.ingreso_servicio_bs + p.mensual.ingreso_suscripciones_bs),
              ],
              ["Impuestos (IVA + IT)", bs(p.mensual.impuestos_bs)],
              [
                "Costos (variables + fijos)",
                bs(p.mensual.costo_variable_bs + p.mensual.costo_fijo_bs),
              ],
              ["Utilidad mensual", bs(p.mensual.utilidad_bs)],
            ].map(([label, value], i) => (
              <div
                key={label}
                className={`rounded-2xl border p-4 ${
                  i === 3
                    ? p.viable
                      ? "border-green-300 bg-green-50"
                      : "border-red-300 bg-red-50"
                    : "border-slate-200 bg-white"
                }`}
              >
                <p className="text-xs font-semibold text-slate-500">{label}</p>
                <p className="mt-1 text-xl font-bold">{value}</p>
              </div>
            ))}
          </section>
          <section className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
            <h2 className="mb-2 text-base font-bold">Un recojo, en bolivianos</h2>
            <table className="w-full max-w-md text-left text-xs">
              <tbody>
                {[
                  ["Ingreso de Saturna", p.por_pedido.ingreso_bruto_por_recojo_bs],
                  ["Impuestos (IVA 13 % + IT 3 %)", -p.por_pedido.impuestos_bs],
                  [
                    `WhatsApp (${p.por_pedido.mensajes_whatsapp} mensajes)`,
                    -p.por_pedido.whatsapp_bs,
                  ],
                  ["IA (Gemini)", -p.por_pedido.ia_bs],
                  ["Cobranza perdida (efectivo)", -p.por_pedido.cobranza_perdida_bs],
                ].map(([label, v]) => (
                  <tr key={String(label)} className="border-b border-slate-100">
                    <td className="py-1">{label}</td>
                    <td className="py-1 text-right font-mono">{bs(Number(v))}</td>
                  </tr>
                ))}
                <tr className="font-bold">
                  <td className="py-1">Contribución por recojo</td>
                  <td className="py-1 text-right font-mono">
                    {bs(p.por_pedido.contribucion_por_recojo_bs)}
                  </td>
                </tr>
              </tbody>
            </table>
            <p className="mt-3">
              Punto de equilibrio: <b>{p.punto_equilibrio_recojos_mes ?? "—"}</b> recojos al mes
              {params.costo_equipo_bs > 0 ? " (incluye el pago al equipo)" : ""}.
            </p>
          </section>
          <section className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
            <h2 className="mb-2 text-base font-bold">Comparación de modelos de cobro</h2>
            <table className="w-full text-left text-xs">
              <thead className="border-b text-slate-500">
                <tr>
                  <th className="py-1.5 pr-2">Modelo</th>
                  <th className="py-1.5 pr-2 text-right">Ingreso por recojo</th>
                  <th className="py-1.5 pr-2 text-right">Contribución por recojo</th>
                  <th className="py-1.5 pr-2 text-right">Equilibrio (recojos/mes)</th>
                  <th className="py-1.5 pr-2">Riesgo de cobranza</th>
                </tr>
              </thead>
              <tbody>
                {p.comparacion_modelos.map((c) => (
                  <tr key={c.modo} className="border-b border-slate-100">
                    <td className="py-1.5 pr-2 font-semibold">
                      {c.modo === "prepago" ? "Prepago por paquete" : "Comisión en efectivo"}
                    </td>
                    <td className="py-1.5 pr-2 text-right">{bs(c.ingreso_bruto_por_recojo_bs)}</td>
                    <td className="py-1.5 pr-2 text-right font-bold">
                      {bs(c.contribucion_por_recojo_bs)}
                    </td>
                    <td className="py-1.5 pr-2 text-right">
                      {c.punto_equilibrio_recojos_mes ?? "—"}
                    </td>
                    <td className="py-1.5 pr-2">
                      {c.riesgo_cobranza ? "Sí (el repartidor debe la comisión)" : "No"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-500">
              Desde el 1-oct-2026 WhatsApp cobra también las respuestas del bot (USD 0,0113 c/u tras
              1.000 gratis al mes), por eso cada mensaje cuenta.
            </p>
          </section>
          {m && (
            <section className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
              <h2 className="mb-2 text-base font-bold">Mes real ({m.mes})</h2>
              <p>
                {m.recojos} recojos y {m.entregas} entregas · créditos usados{" "}
                {bs(m.ingreso_creditos_consumidos_bs)} (vendidos {bs(m.creditos_vendidos_bs)}) ·
                comisiones {bs(m.ingreso_comisiones_bs)} · suscripciones{" "}
                {bs(m.ingreso_suscripciones_bs)} · utilidad estimada {bs(m.utilidad_estimada_bs)}
              </p>
            </section>
          )}
          <details className="rounded-2xl border border-slate-200 bg-white p-4 text-xs text-slate-600">
            <summary className="cursor-pointer font-semibold">
              Supuestos (se cambian en .env)
            </summary>
            <ul className="mt-2 grid gap-1 sm:grid-cols-2">
              {Object.entries(p.supuestos).map(([k, v]) => (
                <li key={k}>
                  {k.replace(/_/g, " ")}: <b>{v}</b>
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
    </div>
  );
}
