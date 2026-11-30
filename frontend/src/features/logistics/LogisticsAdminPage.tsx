import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErrorNote, Field, Loading } from "../../components/ui";
import { logisticsApi, type Demo60sResult } from "./api";

type TabKey = "orders" | "couriers" | "partners" | "commissions" | "incidents";

const STATUS_PILL: Record<string, string> = {
  pendiente_asignacion: "bg-amber-100 text-amber-800",
  repartidor_asignado: "bg-sky-100 text-sky-800",
  asignado: "bg-sky-100 text-sky-800",
  recogido: "bg-indigo-100 text-indigo-800",
  en_camino: "bg-indigo-100 text-indigo-800",
  entregado_en_paqueteria: "bg-emerald-100 text-emerald-800",
  entregado: "bg-emerald-100 text-emerald-800",
  pendiente_verificacion: "bg-amber-100 text-amber-800",
  activo: "bg-emerald-100 text-emerald-800",
  suspendido: "bg-rose-100 text-rose-800",
  abierto: "bg-rose-100 text-rose-800",
  resuelto: "bg-emerald-100 text-emerald-800",
};

function Badge({ value }: { value: string }) {
  return (
    <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold ${STATUS_PILL[value] ?? "bg-slate-100 text-slate-700"}`}>
      {value.replace(/_/g, " ")}
    </span>
  );
}

export default function LogisticsAdminPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<TabKey>("orders");
  const [assignSel, setAssignSel] = useState<Record<string, number>>({});
  const [demoResult, setDemoResult] = useState<Demo60sResult | null>(null);
  const [partnerForm, setPartnerForm] = useState({
    name: "",
    zone: "Centro",
    address: "",
    opening_hours: "Lun-Sáb 09:00 a 19:00",
    phone: "",
    p1Min: "5",
    p1Max: "8",
    p2Min: "8",
    p2Max: "12",
    p3Min: "12",
    p3Max: "18",
  });
  const [incForm, setIncForm] = useState({
    order_kind: "delivery" as "pickup" | "delivery" | "general",
    incident_type: "paquete_perdido" as "qr_invalido" | "pin_invalido" | "entrega_rechazada" | "paquete_perdido",
    detail: "",
  });

  const q = useQuery({
    queryKey: ["admin-logistics-overview"],
    queryFn: logisticsApi.overview,
    refetchInterval: 15000,
  });

  const refresh = () => qc.invalidateQueries({ queryKey: ["admin-logistics-overview"] });

  const assignPickupMut = useMutation({
    mutationFn: ({ id, courierId }: { id: number; courierId: number }) =>
      logisticsApi.assignPickup(id, courierId),
    onSuccess: refresh,
  });

  const assignDeliveryMut = useMutation({
    mutationFn: ({ id, courierId }: { id: number; courierId: number }) =>
      logisticsApi.assignDelivery(id, courierId),
    onSuccess: refresh,
  });

  const courierMut = useMutation({
    mutationFn: ({
      id,
      status,
      unblock,
    }: {
      id: number;
      status: "pendiente_verificacion" | "activo" | "suspendido";
      unblock?: boolean;
    }) => logisticsApi.updateCourier(id, { status, unblock }),
    onSuccess: refresh,
  });

  const createPartnerMut = useMutation({
    mutationFn: () =>
      logisticsApi.createPartner({
        name: partnerForm.name,
        zone: partnerForm.zone,
        address: partnerForm.address,
        opening_hours: partnerForm.opening_hours,
        phone: partnerForm.phone,
        notes: "",
        prices: [
          { weight_tier: "1-2kg", min_price_bs: Number(partnerForm.p1Min), max_price_bs: Number(partnerForm.p1Max) },
          { weight_tier: "3-5kg", min_price_bs: Number(partnerForm.p2Min), max_price_bs: Number(partnerForm.p2Max) },
          { weight_tier: "+5kg", min_price_bs: Number(partnerForm.p3Min), max_price_bs: Number(partnerForm.p3Max) },
        ],
      }),
    onSuccess: () => {
      setPartnerForm((f) => ({ ...f, name: "", address: "", phone: "" }));
      refresh();
    },
  });

  const togglePartnerMut = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) => logisticsApi.togglePartner(id, active),
    onSuccess: refresh,
  });

  const createIncidentMut = useMutation({
    mutationFn: () => logisticsApi.createIncident(incForm),
    onSuccess: () => {
      setIncForm((f) => ({ ...f, detail: "" }));
      refresh();
    },
  });

  const resolveIncidentMut = useMutation({
    mutationFn: (id: number) => logisticsApi.resolveIncident(id),
    onSuccess: refresh,
  });

  const demoMut = useMutation({
    mutationFn: logisticsApi.runDemo60s,
    onSuccess: (res) => {
      setDemoResult(res);
      refresh();
    },
  });

  if (q.isLoading) return <Loading />;
  if (q.isError) return <ErrorNote error={q.error} />;
  const data = q.data!;
  const eligibleCouriers = data.couriers.filter((c) => c.eligible);
  const mutError =
    assignPickupMut.error ||
    assignDeliveryMut.error ||
    courierMut.error ||
    createPartnerMut.error ||
    createIncidentMut.error ||
    demoMut.error;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-black tracking-tight text-slate-900">
            Logística (Primera y Última Milla)
          </h1>
          <p className="text-sm text-slate-500">
            Despacho manual de repartidores, directorio de aliadas, comisiones (Bs 3) e incidentes en La Paz.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => q.refetch()}
            className="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            Actualizar
          </button>
          <button
            onClick={() => demoMut.mutate()}
            disabled={demoMut.isPending}
            className="rounded-xl bg-brand-900 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {demoMut.isPending ? "Ejecutando demo…" : "▶ Probar Demo 60s"}
          </button>
        </div>
      </div>

      <ErrorNote error={mutError} />

      {demoResult && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
          <div className="mb-2 flex items-center justify-between">
            <strong className="font-bold">
              Demo 60s completada ({demoResult.package_code} → {demoResult.delivery_code})
            </strong>
            <button onClick={() => setDemoResult(null)} className="text-xs underline">
              Ocultar
            </button>
          </div>
          <ul className="space-y-1 text-xs">
            {demoResult.pasos.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Recojos / Entregas</p>
          <p className="mt-1 text-2xl font-black text-slate-900">
            {data.summary.pickups_total} / {data.summary.deliveries_total}
          </p>
        </div>
        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Repartidores activos (pendientes)</p>
          <p className="mt-1 text-2xl font-black text-slate-900">
            {data.summary.couriers_active}{" "}
            <span className="text-sm font-semibold text-amber-600">({data.summary.couriers_pending})</span>
          </p>
        </div>
        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Comisiones plataforma</p>
          <p className="mt-1 text-2xl font-black text-emerald-700">
            Bs {data.summary.total_commission_bs.toFixed(2)}
          </p>
        </div>
        <div className="rounded-2xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Aliadas / Incidentes abiertos</p>
          <p className="mt-1 text-2xl font-black text-slate-900">
            {data.summary.partners_active} /{" "}
            <span className={data.summary.open_incidents > 0 ? "text-rose-600" : "text-slate-900"}>
              {data.summary.open_incidents}
            </span>
          </p>
        </div>
      </div>

      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        {(
          [
            ["orders", "Pedidos y despacho"],
            ["couriers", "Repartidores"],
            ["partners", "Paqueterías aliadas"],
            ["commissions", "Comisiones"],
            ["incidents", "Incidentes"],
          ] as [TabKey, string][]
        ).map(([k, label]) => (
          <button
            key={k}
            onClick={() => setTab(k)}
            className={`rounded-xl px-3.5 py-2 text-sm font-semibold transition ${
              tab === k ? "bg-cyan-500 text-brand-900" : "bg-white text-slate-600 hover:bg-slate-100"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "orders" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold text-slate-900">
              Entregas a domicilio — Última milla ({data.deliveries.length})
            </h2>
            {data.deliveries.length === 0 ? (
              <p className="text-sm text-slate-500">Sin entregas a domicilio registradas aún.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-100 text-xs text-slate-500">
                    <tr>
                      <th className="py-2 pr-3">Código</th>
                      <th className="py-2 pr-3">Cliente / Zona</th>
                      <th className="py-2 pr-3">Estado</th>
                      <th className="py-2 pr-3">Validación</th>
                      <th className="py-2 pr-3">Total (Bs)</th>
                      <th className="py-2">Repartidor</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.deliveries.map((d) => {
                      const key = `d-${d.id}`;
                      const chosen = assignSel[key] ?? eligibleCouriers[0]?.id ?? 0;
                      return (
                        <tr key={d.id}>
                          <td className="py-2.5 pr-3 font-mono text-xs font-bold">{d.code}</td>
                          <td className="py-2.5 pr-3">
                            <p className="font-medium text-slate-800">{d.buyer_name || d.buyer_phone}</p>
                            <p className="text-xs text-slate-500">
                              {d.delivery_address} ({d.delivery_zone}, {d.vehicle_type})
                            </p>
                          </td>
                          <td className="py-2.5 pr-3">
                            <Badge value={d.status} />
                          </td>
                          <td className="py-2.5 pr-3 text-xs text-slate-600">
                            {d.validation_method ? d.validation_method.toUpperCase() : "—"}
                          </td>
                          <td className="py-2.5 pr-3 font-semibold">
                            Bs {d.total_bs.toFixed(2)}
                            <span className="block text-[11px] font-normal text-slate-500">
                              Comisión Bs {d.platform_commission_bs.toFixed(2)}
                            </span>
                          </td>
                          <td className="py-2.5">
                            {d.courier_name ? (
                              <span className="text-xs font-medium text-slate-700">{d.courier_name}</span>
                            ) : d.status !== "entregado" && eligibleCouriers.length > 0 ? (
                              <div className="flex items-center gap-1.5">
                                <select
                                  value={chosen}
                                  onChange={(e) => setAssignSel((s) => ({ ...s, [key]: Number(e.target.value) }))}
                                  className="rounded-lg border border-slate-200 px-2 py-1 text-xs"
                                >
                                  {eligibleCouriers.map((c) => (
                                    <option key={c.id} value={c.id}>
                                      {c.name} ({c.vehicle_type})
                                    </option>
                                  ))}
                                </select>
                                <button
                                  onClick={() => assignDeliveryMut.mutate({ id: d.id, courierId: chosen })}
                                  className="rounded-lg bg-cyan-500 px-2.5 py-1 text-xs font-semibold text-brand-900"
                                >
                                  Asignar
                                </button>
                              </div>
                            ) : (
                              <span className="text-xs text-slate-400">Sin repartidor elegible</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold text-slate-900">
              Recojos a domicilio del vendedor — Primera milla ({data.pickups.length})
            </h2>
            {data.pickups.length === 0 ? (
              <p className="text-sm text-slate-500">Sin recojos registrados aún.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-100 text-xs text-slate-500">
                    <tr>
                      <th className="py-2 pr-3">Código</th>
                      <th className="py-2 pr-3">Vendedor / Destino</th>
                      <th className="py-2 pr-3">Estado</th>
                      <th className="py-2 pr-3">Total (Bs)</th>
                      <th className="py-2">Repartidor</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.pickups.map((p) => {
                      const key = `p-${p.id}`;
                      const chosen = assignSel[key] ?? eligibleCouriers[0]?.id ?? 0;
                      return (
                        <tr key={p.id}>
                          <td className="py-2.5 pr-3 font-mono text-xs font-bold">{p.code}</td>
                          <td className="py-2.5 pr-3">
                            <p className="font-medium text-slate-800">
                              {p.seller_name} ({p.pickup_zone})
                            </p>
                            <p className="text-xs text-slate-500">
                              {p.pickup_address} → {p.destination_center_name} ({p.num_items} art., {p.weight_kg} kg)
                            </p>
                          </td>
                          <td className="py-2.5 pr-3">
                            <Badge value={p.status} />
                          </td>
                          <td className="py-2.5 pr-3 font-semibold">
                            Bs {p.total_bs.toFixed(2)}
                            <span className="block text-[11px] font-normal text-slate-500">
                              Comisión Bs {p.platform_commission_bs.toFixed(2)}
                            </span>
                          </td>
                          <td className="py-2.5">
                            {p.courier_name ? (
                              <span className="text-xs font-medium text-slate-700">{p.courier_name}</span>
                            ) : p.status !== "entregado_en_paqueteria" && eligibleCouriers.length > 0 ? (
                              <div className="flex items-center gap-1.5">
                                <select
                                  value={chosen}
                                  onChange={(e) => setAssignSel((s) => ({ ...s, [key]: Number(e.target.value) }))}
                                  className="rounded-lg border border-slate-200 px-2 py-1 text-xs"
                                >
                                  {eligibleCouriers.map((c) => (
                                    <option key={c.id} value={c.id}>
                                      {c.name} ({c.vehicle_type})
                                    </option>
                                  ))}
                                </select>
                                <button
                                  onClick={() => assignPickupMut.mutate({ id: p.id, courierId: chosen })}
                                  className="rounded-lg bg-cyan-500 px-2.5 py-1 text-xs font-semibold text-brand-900"
                                >
                                  Asignar
                                </button>
                              </div>
                            ) : (
                              <span className="text-xs text-slate-400">Sin repartidor elegible</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === "couriers" && (
        <section className="rounded-2xl border border-slate-200 bg-white p-4">
          <h2 className="mb-3 text-base font-bold text-slate-900">
            Repartidores ({data.couriers.length}) — Verificación manual CI / REJAP / Vehículo
          </h2>
          {data.couriers.length === 0 ? (
            <p className="text-sm text-slate-500">Aún no hay repartidores registrados.</p>
          ) : (
            <div className="space-y-3">
              {data.couriers.map((c) => (
                <div
                  key={c.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-100 p-3"
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-slate-900">{c.name}</span>
                      <Badge value={c.status} />
                      <span className="text-xs font-semibold text-amber-600">
                        ★ {c.avg_rating.toFixed(1)} ({c.rating_count})
                      </span>
                    </div>
                    <p className="text-xs text-slate-600">
                      Tel: {c.phone} · Vehículo: {c.vehicle_type} · Zonas: {c.zones.join(", ")} · Responsabilidad:{" "}
                      {c.accepted_liability ? "Aceptada" : "Pendiente"}
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {c.documents.map((doc) => (
                        <span
                          key={doc.id}
                          className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-700"
                        >
                          {doc.doc_type.toUpperCase()}: {doc.media_ref.slice(0, 24)}
                        </span>
                      ))}
                      {c.blocked_until && (
                        <span className="rounded bg-rose-100 px-2 py-0.5 text-[11px] font-semibold text-rose-700">
                          Bloqueado 7d por rating &lt; 4.0
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    {c.status !== "activo" && (
                      <button
                        onClick={() => courierMut.mutate({ id: c.id, status: "activo", unblock: true })}
                        className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
                      >
                        Aprobar
                      </button>
                    )}
                    {c.blocked_until && c.status === "activo" && (
                      <button
                        onClick={() => courierMut.mutate({ id: c.id, status: "activo", unblock: true })}
                        className="rounded-lg bg-cyan-500 px-3 py-1.5 text-xs font-semibold text-brand-900"
                      >
                        Desbloquear
                      </button>
                    )}
                    {c.status !== "suspendido" && (
                      <button
                        onClick={() => courierMut.mutate({ id: c.id, status: "suspendido" })}
                        className="rounded-lg bg-rose-100 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-200"
                      >
                        Suspender
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {tab === "partners" && (
        <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold text-slate-900">
              Directorio de paqueterías aliadas ({data.partners.length})
            </h2>
            <p className="mb-3 text-xs text-slate-500">
              La IA solo recomienda paqueterías activas de esta tabla. Referencia comparativa ligera: Correos de Bolivia Bs 5 hasta 2 kg en ventanilla.
            </p>
            <div className="space-y-2.5">
              {data.partners.map((p) => (
                <div key={p.id} className="flex flex-wrap items-start justify-between gap-2 rounded-xl border border-slate-100 p-3">
                  <div>
                    <p className="font-bold text-slate-900">
                      {p.name} <span className="text-xs font-normal text-slate-500">({p.zone})</span>
                    </p>
                    <p className="text-xs text-slate-500">
                      {p.address} · {p.opening_hours}
                    </p>
                    <div className="mt-1.5 flex flex-wrap gap-2 text-xs">
                      {p.prices.map((pr) => (
                        <span key={pr.weight_tier} className="rounded bg-slate-100 px-2 py-0.5 font-medium text-slate-700">
                          {pr.weight_tier}: Bs {pr.min_price_bs}-{pr.max_price_bs}
                        </span>
                      ))}
                    </div>
                  </div>
                  <button
                    onClick={() => togglePartnerMut.mutate({ id: p.id, active: !p.active })}
                    className={`rounded-lg px-2.5 py-1 text-xs font-semibold ${
                      p.active ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {p.active ? "Activa" : "Inactiva"}
                  </button>
                </div>
              ))}
            </div>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold text-slate-900">Agregar paquetería aliada</h2>
            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                createPartnerMut.mutate();
              }}
            >
              <Field label="Nombre">
                <input
                  required
                  value={partnerForm.name}
                  onChange={(e) => setPartnerForm((f) => ({ ...f, name: e.target.value }))}
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm"
                />
              </Field>
              <Field label="Zona (La Paz)">
                <input
                  required
                  value={partnerForm.zone}
                  onChange={(e) => setPartnerForm((f) => ({ ...f, zone: e.target.value }))}
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm"
                />
              </Field>
              <Field label="Dirección">
                <input
                  value={partnerForm.address}
                  onChange={(e) => setPartnerForm((f) => ({ ...f, address: e.target.value }))}
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm"
                />
              </Field>
              <Field label="Horario">
                <input
                  value={partnerForm.opening_hours}
                  onChange={(e) => setPartnerForm((f) => ({ ...f, opening_hours: e.target.value }))}
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm"
                />
              </Field>
              <div className="grid grid-cols-2 gap-2 text-xs">
                <Field label="1-2kg mín (Bs)">
                  <input
                    type="number"
                    value={partnerForm.p1Min}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, p1Min: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 px-2 py-1"
                  />
                </Field>
                <Field label="1-2kg máx (Bs)">
                  <input
                    type="number"
                    value={partnerForm.p1Max}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, p1Max: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 px-2 py-1"
                  />
                </Field>
                <Field label="3-5kg mín (Bs)">
                  <input
                    type="number"
                    value={partnerForm.p2Min}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, p2Min: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 px-2 py-1"
                  />
                </Field>
                <Field label="3-5kg máx (Bs)">
                  <input
                    type="number"
                    value={partnerForm.p2Max}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, p2Max: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 px-2 py-1"
                  />
                </Field>
                <Field label="+5kg mín (Bs)">
                  <input
                    type="number"
                    value={partnerForm.p3Min}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, p3Min: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 px-2 py-1"
                  />
                </Field>
                <Field label="+5kg máx (Bs)">
                  <input
                    type="number"
                    value={partnerForm.p3Max}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, p3Max: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 px-2 py-1"
                  />
                </Field>
              </div>
              <button
                type="submit"
                disabled={createPartnerMut.isPending}
                className="w-full rounded-xl bg-brand-900 py-2 text-sm font-semibold text-white hover:bg-brand-700"
              >
                Guardar aliada
              </button>
            </form>
          </section>
        </div>
      )}

      {tab === "commissions" && (
        <section className="rounded-2xl border border-slate-200 bg-white p-4">
          <h2 className="mb-3 text-base font-bold text-slate-900">
            Comisiones de plataforma (Bs 3 recojo · Bs 3 entrega · Bs 0 recepción en paquetería)
          </h2>
          {data.commissions.length === 0 ? (
            <p className="text-sm text-slate-500">Sin comisiones registradas aún.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-100 text-xs text-slate-500">
                  <tr>
                    <th className="py-2 pr-3">Pedido</th>
                    <th className="py-2 pr-3">Tipo</th>
                    <th className="py-2 pr-3">Comisión Saturna</th>
                    <th className="py-2 pr-3">Tarifa repartidor</th>
                    <th className="py-2">Tarifa paquetería</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.commissions.map((c) => (
                    <tr key={c.id}>
                      <td className="py-2 pr-3 font-mono text-xs font-bold">{c.order_code || `#${c.order_id}`}</td>
                      <td className="py-2 pr-3 capitalize">{c.order_kind}</td>
                      <td className="py-2 pr-3 font-bold text-emerald-700">Bs {c.commission_bs.toFixed(2)}</td>
                      <td className="py-2 pr-3">Bs {c.courier_fee_bs.toFixed(2)}</td>
                      <td className="py-2">Bs {c.center_fee_bs.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === "incidents" && (
        <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold text-slate-900">
              Incidentes ({data.incidents.length})
            </h2>
            {data.incidents.length === 0 ? (
              <p className="text-sm text-slate-500">Sin incidentes registrados.</p>
            ) : (
              <div className="space-y-2.5">
                {data.incidents.map((inc) => (
                  <div key={inc.id} className="flex items-start justify-between gap-3 rounded-xl border border-slate-100 p-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-slate-900">{inc.incident_type.replace(/_/g, " ")}</span>
                        <Badge value={inc.status} />
                      </div>
                      <p className="mt-1 text-xs text-slate-600">{inc.detail}</p>
                    </div>
                    {inc.status === "abierto" && (
                      <button
                        onClick={() => resolveIncidentMut.mutate(inc.id)}
                        className="rounded-lg bg-emerald-100 px-2.5 py-1 text-xs font-semibold text-emerald-800"
                      >
                        Resolver
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold text-slate-900">Registrar incidente</h2>
            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                createIncidentMut.mutate();
              }}
            >
              <Field label="Tipo">
                <select
                  value={incForm.incident_type}
                  onChange={(e) =>
                    setIncForm((f) => ({
                      ...f,
                      incident_type: e.target.value as typeof f.incident_type,
                    }))
                  }
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm"
                >
                  <option value="paquete_perdido">Paquete perdido</option>
                  <option value="qr_invalido">QR inválido</option>
                  <option value="pin_invalido">PIN inválido</option>
                  <option value="entrega_rechazada">Entrega rechazada</option>
                </select>
              </Field>
              <Field label="Detalle">
                <textarea
                  required
                  rows={3}
                  value={incForm.detail}
                  onChange={(e) => setIncForm((f) => ({ ...f, detail: e.target.value }))}
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm"
                />
              </Field>
              <button
                type="submit"
                disabled={createIncidentMut.isPending}
                className="w-full rounded-xl bg-rose-600 py-2 text-sm font-semibold text-white hover:bg-rose-700"
              >
                Registrar
              </button>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
