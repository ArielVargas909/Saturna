import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErrorNote, Loading } from "../../components/ui";
import { api } from "../../lib/api";
import { pickupLabel } from "../../lib/format";
import { partnerOpsApi, type IntakeIssueResult, type PartnerOpsOverview } from "./api";

export default function PartnerOpsPage() {
  const qc = useQueryClient();
  const [issued, setIssued] = useState<IntakeIssueResult | null>(null);

  const q = useQuery({
    queryKey: ["partner-ops-overview"],
    queryFn: partnerOpsApi.overview,
    refetchInterval: issued ? 4000 : 15000,
  });

  const issueMut = useMutation({
    mutationFn: (pickupId?: number) => partnerOpsApi.issueIntakeQR(pickupId),
    onSuccess: (res) => {
      setIssued(res);
      qc.invalidateQueries({ queryKey: ["partner-ops-overview"] });
    },
  });

  const shelfMut = useMutation({
    mutationFn: ({ id, value }: { id: number; value: string }) =>
      api.patch(`/packages/${id}`, { shelf_location: value }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["partner-ops-overview"] }),
  });

  if (q.isLoading) return <Loading />;
  if (q.isError) return <ErrorNote error={q.error} />;
  const data = q.data!;
  const pending = data.recojos_entrantes.filter((r) => !r.intake_qr_validated && r.status !== "cancelado");
  const received = data.recojos_entrantes.filter((r) => r.intake_qr_validated).slice(0, 5);

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <p className="text-xs font-bold uppercase tracking-wider text-cyan-700">Panel Operativo · Paquetería Aliada</p>
        <h1 className="text-2xl font-black text-slate-900">{data.paqueteria.name}</h1>
        <p className="text-sm text-slate-500">
          Cuando llegue un repartidor, genera el QR de ingreso y pídele que lo escanee desde su portal. Así queda
          certificado que el paquete llegó, se registra sin captura manual y se avisa al comprador.
        </p>
      </div>

      <section className="rounded-2xl border border-cyan-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-slate-900">1. Recibir paquete: generar QR de ingreso</h2>
          <button
            type="button"
            onClick={() => issueMut.mutate(undefined)}
            disabled={issueMut.isPending}
            className="rounded-xl bg-cyan-500 px-3.5 py-1.5 text-xs font-bold text-brand-900 hover:bg-cyan-400"
          >
            {issueMut.isPending ? "Generando…" : "🔳 Generar QR de ingreso"}
          </button>
        </div>
        <div className="mt-2">
          <ErrorNote error={issueMut.error} />
        </div>
        {issued && (
          <div className="mt-4 flex flex-wrap items-center gap-4 rounded-xl border border-cyan-100 bg-cyan-50 p-4">
            <img src={issued.qr_data_uri} alt="QR de ingreso" className="h-56 w-56 rounded-lg bg-white p-2" />
            <div className="min-w-[14rem] flex-1 text-sm text-slate-700">
              <p className="font-bold text-slate-900">
                {issued.codigo ? `QR de ingreso para ${issued.codigo}` : "QR de ingreso de mostrador"}
              </p>
              <p className="mt-1">{issued.mensaje}</p>
              <p className="mt-1 text-xs text-slate-500">
                Uso único · vence a las {issued.vence} ({issued.vence_minutos} min)
              </p>
              <p className="mt-2 break-all font-mono text-[11px] text-slate-500">{issued.token}</p>
              <button onClick={() => setIssued(null)} className="mt-2 text-xs text-slate-500 underline">
                Cerrar
              </button>
            </div>
          </div>
        )}
        {received.length > 0 && (
          <div className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-950">
            <p className="font-bold">Últimos ingresos confirmados</p>
            {received.map((r) => (
              <p key={r.id}>
                ✔ {r.code} · {r.seller_name} · {r.num_items} paquete(s) · repartidor {r.courier_name ?? "—"}
              </p>
            ))}
          </div>
        )}
        <h3 className="mt-5 text-sm font-bold text-slate-900">Repartidores en camino a tu paquetería ({pending.length})</h3>
        {pending.length === 0 ? (
          <p className="text-xs text-slate-500">No hay recojos pendientes de ingreso.</p>
        ) : (
          <div className="mt-2 space-y-2">
            {pending.map((r) => (
              <div key={r.id} className="rounded-lg border border-slate-100 p-2.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    <strong className="font-mono">{r.code}</strong> · {r.seller_name} · {r.num_items} paquete(s) ·{" "}
                    {r.courier_name ? `repartidor ${r.courier_name}` : "sin repartidor"} · {pickupLabel(r.status)}
                    {r.programado_para && (
                      <span className="ml-1 rounded-full bg-violet-100 px-2 py-0.5 font-bold text-violet-800">
                        🗓️ {r.programado_para}
                      </span>
                    )}
                  </span>
                  <button
                    onClick={() => issueMut.mutate(r.id)}
                    disabled={issueMut.isPending}
                    className="rounded-lg bg-brand-900 px-3 py-1 text-[11px] font-bold text-white"
                  >
                    QR para este recojo
                  </button>
                </div>
                {r.verificacion && <VerificationBox v={r.verificacion} />}
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-4">
        <h2 className="mb-3 text-base font-bold text-slate-900">
          Repartidores asignados a tus paquetes ({data.repartidores_asignados.length})
        </h2>
        {data.repartidores_asignados.length === 0 ? (
          <p className="text-sm text-slate-500">Ningún repartidor asignado aún a paquetes de esta paquetería.</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {data.repartidores_asignados.map((c) => (
              <div key={c.id} className="rounded-xl border border-slate-100 p-3 text-xs">
                <p className="font-bold text-slate-900">{c.name}</p>
                <p className="text-slate-600">
                  Tel: {c.phone} · {c.vehicle_type}
                </p>
                <p className="mt-1 font-semibold text-amber-600">
                  ★ {c.avg_rating.toFixed(1)} ({c.rating_count} calificaciones)
                </p>
                {c.photo_ref && <p className="mt-1 truncate text-[11px] text-slate-400">Foto ref: {c.photo_ref}</p>}
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-4">
        <h2 className="mb-3 text-base font-bold text-slate-900">
          Recojos entrantes y paquetes propios ({data.paquetes_propios.length})
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b text-slate-500">
              <tr>
                <th className="py-2 pr-2">Código</th>
                <th className="py-2 pr-2">Comprador</th>
                <th className="py-2 pr-2">Contenido declarado</th>
                <th className="py-2 pr-2">Vendedor</th>
                <th className="py-2 pr-2">Estado</th>
                <th className="py-2">Estante</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.paquetes_propios.map((p) => (
                <tr key={p.id}>
                  <td className="py-2 pr-2 font-mono font-bold">{p.code}</td>
                  <td className="py-2 pr-2">
                    {p.buyer_name} ({p.buyer_phone})
                  </td>
                  <td className="py-2 pr-2">{p.declared_content || "—"}</td>
                  <td className="py-2 pr-2">{p.sender || "—"}</td>
                  <td className="py-2 pr-2 font-semibold">{p.state}</td>
                  <td className="py-2">
                    <input
                      defaultValue={p.shelf_location ?? ""}
                      maxLength={40}
                      placeholder="—"
                      onBlur={(e) => {
                        const v = e.target.value.trim();
                        if (v !== (p.shelf_location ?? "")) shelfMut.mutate({ id: p.id, value: v });
                      }}
                      className="w-20 rounded border border-slate-200 px-1.5 py-0.5 text-xs"
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

const TRUST_STYLE: Record<string, string> = {
  nuevo: "bg-amber-100 text-amber-800",
  con_historial: "bg-sky-100 text-sky-800",
  confiable: "bg-emerald-100 text-emerald-800",
  revisar: "bg-rose-100 text-rose-800",
};

const TRUST_TEXT: Record<string, string> = {
  nuevo: "Vendedor nuevo",
  con_historial: "Con historial",
  confiable: "Vendedor confiable",
  revisar: "Revisar: tiene incidentes",
};

/** Antifraude: lo que la paquetería revisa antes de recibir un paquete. */
function VerificationBox({ v }: { v: NonNullable<PartnerOpsOverview["recojos_entrantes"][number]["verificacion"]> }) {
  const c = v.repartidor;
  return (
    <div className="mt-2 grid gap-2 rounded-lg bg-slate-50 p-2 text-[11px] text-slate-600 sm:grid-cols-2">
      <p>
        <span className={`rounded-full px-2 py-0.5 font-bold ${TRUST_STYLE[v.vendedor.nivel] ?? ""}`}>
          {TRUST_TEXT[v.vendedor.nivel] ?? v.vendedor.nivel}
        </span>{" "}
        {v.vendedor.recojos_completados} recojos completados · {v.vendedor.incidentes} incidentes · WhatsApp verificado
      </p>
      <p>
        {c ? (
          <>
            {c.aprobado && c.documentos_completos ? "✅" : "⚠️"} {c.nombre} ({c.telefono}) · {c.vehiculo} · ★{" "}
            {c.calificacion.toFixed(1)} · docs: {c.documentos.join(", ") || "ninguno"}
            {v.tomado_por === "repartidor" ? " · tomó el pedido él mismo" : ""}
          </>
        ) : (
          "Aún ningún repartidor tomó este pedido."
        )}
      </p>
      <p className="sm:col-span-2 text-slate-500">{v.como_se_confirma}</p>
    </div>
  );
}
