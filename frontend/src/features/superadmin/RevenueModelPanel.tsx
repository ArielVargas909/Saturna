import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ErrorNote } from "../../components/ui";
import { superAdminApi } from "./api";

const PERIODS: [string, string][] = [
  ["diario", "Hoy"],
  ["semanal", "7 días"],
  ["mensual", "30 días"],
  ["anual", "Año"],
];

// Explica en simple qué cobra Saturna, quién lo paga, a dónde va cada boliviano y cuánto entró en el periodo.
export default function RevenueModelPanel() {
  const [period, setPeriod] = useState("mensual");
  const q = useQuery({
    queryKey: ["revenue-model", period],
    queryFn: () => superAdminApi.revenueModel(period),
  });
  const d = q.data;

  return (
    <div className="space-y-4">
      <ErrorNote error={q.error} />
      {d && (
        <>
          <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4">
            <p className="text-xs font-bold uppercase text-emerald-700">
              Modelo de cobro:{" "}
              {d.modo_cobro === "prepago" ? "prepago por paquete" : "comisión por pedido"}
            </p>
            <p className="mt-1 text-sm text-emerald-900">{d.resumen_simple}</p>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            <h3 className="mb-2 text-sm font-bold text-slate-900">💵 Lo que cobra Saturna</h3>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b text-slate-500">
                  <tr>
                    <th className="py-1.5 pr-2">Qué se cobra</th>
                    <th className="py-1.5 pr-2">Cuánto</th>
                    <th className="py-1.5 pr-2">Quién paga</th>
                    <th className="py-1.5 pr-2">Cómo se cobra</th>
                    <th className="py-1.5">A dónde va</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {d.cobros_saturna.map((c) => (
                    <tr key={c.concepto}>
                      <td className="py-1.5 pr-2 font-semibold">{c.concepto}</td>
                      <td className="py-1.5 pr-2">{c.monto}</td>
                      <td className="py-1.5 pr-2">{c.quien_paga}</td>
                      <td className="py-1.5 pr-2 text-slate-500">{c.como}</td>
                      <td className="py-1.5 font-semibold text-emerald-700">{c.va_a}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            <h3 className="mb-2 text-sm font-bold text-slate-900">
              🛵 Dinero que se mueve pero NO es de Saturna
            </h3>
            <table className="w-full text-left text-xs">
              <tbody className="divide-y">
                {d.dinero_que_no_es_de_saturna.map((c) => (
                  <tr key={c.concepto}>
                    <td className="py-1.5 pr-2 font-semibold">{c.concepto}</td>
                    <td className="py-1.5 pr-2">{c.monto}</td>
                    <td className="py-1.5 pr-2">Paga: {c.quien_paga}</td>
                    <td className="py-1.5 font-semibold text-slate-700">Va a: {c.va_a}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-slate-900">📈 Lo que ganó Saturna</h3>
              <div className="flex gap-1">
                {PERIODS.map(([k, label]) => (
                  <button
                    key={k}
                    onClick={() => setPeriod(k)}
                    className={`rounded-lg px-2.5 py-1 text-xs font-bold ${
                      period === k ? "bg-brand-900 text-white" : "bg-slate-100 text-slate-600"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <p className="text-[11px] text-slate-400">
              Del {d.desde_bo} al {d.hasta_bo} (hora Bolivia)
            </p>
            <table className="mt-2 w-full text-left text-sm">
              <tbody className="divide-y">
                {d.ingresos_periodo.map((i) => (
                  <tr key={i.concepto}>
                    <td className="py-1.5">{i.concepto}</td>
                    <td className="py-1.5 text-right font-semibold">Bs {i.monto_bs.toFixed(2)}</td>
                  </tr>
                ))}
                <tr className="border-t-2 border-slate-300">
                  <td className="py-2 font-black">Total ingresos Saturna</td>
                  <td className="py-2 text-right text-lg font-black text-emerald-700">
                    Bs {d.ingresos_total_bs.toFixed(2)}
                  </td>
                </tr>
              </tbody>
            </table>
            <div className="mt-3 grid gap-2 text-xs text-slate-600 sm:grid-cols-3">
              <p className="rounded-lg bg-slate-50 p-2">
                📦 {d.creditos_usados} créditos usados en envíos (equivalen a Bs{" "}
                {d.creditos_usados_bs.toFixed(2)} de servicio)
              </p>
              <p className="rounded-lg bg-slate-50 p-2">
                🎁 {d.creditos_regalados} créditos de regalo entregados: no son ingreso, son la
                prueba gratis
              </p>
              <p className="rounded-lg bg-slate-50 p-2">
                🏢 Suscripciones activas: {d.suscripciones_activas.basico} básico ·{" "}
                {d.suscripciones_activas.premium} premium = Bs{" "}
                {d.suscripciones_activas.mensual_bs.toFixed(2)}/mes (aún no se cobran
                automáticamente)
              </p>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
