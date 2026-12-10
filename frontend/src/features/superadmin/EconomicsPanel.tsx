import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ErrorNote, Field, Loading } from "../../components/ui";
import { superAdminApi, type EconomicsParams } from "./api";

const bs = (n: number) =>
  `Bs ${n.toLocaleString("es-BO", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const FIELDS: { key: keyof EconomicsParams; label: string; step: number; hint?: string }[] = [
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
  { key: "suscripciones_basico", label: "Paqueterías en plan Básico", step: 1 },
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
    suscripciones_basico: 2,
    suscripciones_premium: 1,
    costo_equipo_bs: 0,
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
      </section>
      <ErrorNote error={q.error} />
      {!p ? (
        <Loading />
      ) : (
        <>
          <section className="grid gap-3 sm:grid-cols-4">
            {[
              ["Ingresos por comisiones", bs(p.mensual.ingreso_comisiones_bs)],
              ["Ingresos por suscripciones", bs(p.mensual.ingreso_suscripciones_bs)],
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
            <h2 className="mb-2 text-base font-bold">Punto de equilibrio</h2>
            <p>
              Con estas suscripciones necesitas <b>{p.punto_equilibrio_recojos_mes ?? "—"}</b>{" "}
              recojos al mes para cubrir los costos fijos
              {params.costo_equipo_bs > 0 ? " y el pago al equipo" : ""}. Sin ninguna suscripción
              harían falta <b>{p.punto_equilibrio_sin_suscripciones ?? "—"}</b>.
            </p>
            <p className="mt-2 text-slate-600">
              Margen por recojo: {bs(p.por_pedido.margen_recojo_bs)} · por entrega a domicilio:{" "}
              {bs(p.por_pedido.margen_entrega_bs)} · costo variable por recojo:{" "}
              {bs(p.por_pedido.costo_variable_recojo_bs)} (WhatsApp + IA).
            </p>
          </section>
          {m && (
            <section className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
              <h2 className="mb-2 text-base font-bold">Mes real ({m.mes})</h2>
              <p>
                {m.recojos} recojos y {m.entregas} entregas registradas · comisiones{" "}
                {bs(m.ingreso_comisiones_bs)} · suscripciones {bs(m.ingreso_suscripciones_bs)} ·
                utilidad estimada {bs(m.utilidad_estimada_bs)}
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
