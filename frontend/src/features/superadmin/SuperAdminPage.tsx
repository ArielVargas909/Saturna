import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErrorNote, Field, Loading } from "../../components/ui";
import { superAdminApi, superToken, type ReportPeriod } from "./api";
import SettlementsPanel from "./SettlementsPanel";
import EconomicsPanel from "./EconomicsPanel";
import RevenueModelPanel from "./RevenueModelPanel";
import SellerCreditsPanel from "./SellerCreditsPanel";

type TabKey =
  "money" | "reports" | "viability" | "orders" | "couriers" | "partners" | "qrevents" | "incidents";

export default function SuperAdminPage() {
  const qc = useQueryClient();
  const [authed, setAuthed] = useState(() => Boolean(superToken.get()));
  const [email, setEmail] = useState("superadmin@saturna.com");
  const [password, setPassword] = useState("");
  const [totp, setTotp] = useState("");
  const [loginErr, setLoginErr] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>("money");
  const [period, setPeriod] = useState<ReportPeriod>("diario");
  const [assignSel, setAssignSel] = useState<Record<string, number>>({});
  const [demoSteps, setDemoSteps] = useState<string[] | null>(null);
  const [previewDoc, setPreviewDoc] = useState<{ title: string; src: string } | null>(null);
  const [partnerForm, setPartnerForm] = useState({
    name: "",
    zone: "Centro",
    address: "",
    opening_hours: "Lun-Sáb 09:00 a 19:00",
    phone: "",
  });

  const loginMut = useMutation({
    mutationFn: () => superAdminApi.login(email, password, totp),
    onSuccess: (res) => {
      superToken.set(res.access_token);
      setLoginErr(null);
      setPassword("");
      setTotp("");
      setAuthed(true);
    },
    onError: (err) => setLoginErr(err instanceof Error ? err.message : String(err)),
  });

  const ovQ = useQuery({
    queryKey: ["superadmin-overview"],
    queryFn: superAdminApi.overview,
    enabled: authed,
    refetchInterval: 15000,
  });

  const repQ = useQuery({
    queryKey: ["superadmin-report", period],
    queryFn: () => superAdminApi.report(period),
    enabled: authed,
  });

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ["superadmin-overview"] });
    qc.invalidateQueries({ queryKey: ["superadmin-report"] });
  };

  const assignPickupMut = useMutation({
    mutationFn: ({ id, courierId }: { id: number; courierId: number }) =>
      superAdminApi.assignPickup(id, courierId),
    onSuccess: refreshAll,
  });
  const assignDeliveryMut = useMutation({
    mutationFn: ({ id, courierId }: { id: number; courierId: number }) =>
      superAdminApi.assignDelivery(id, courierId),
    onSuccess: refreshAll,
  });
  const courierMut = useMutation({
    mutationFn: ({
      id,
      status,
      unblock,
    }: {
      id: number;
      status: "activo" | "suspendido";
      unblock?: boolean;
    }) => superAdminApi.updateCourier(id, { status, unblock }),
    onSuccess: refreshAll,
  });
  const togglePartnerMut = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      superAdminApi.togglePartner(id, active),
    onSuccess: refreshAll,
  });
  const createPartnerMut = useMutation({
    mutationFn: () =>
      superAdminApi.createPartner({
        ...partnerForm,
        prices: [
          { weight_tier: "1-2kg", min_price_bs: 5, max_price_bs: 8 },
          { weight_tier: "3-5kg", min_price_bs: 8, max_price_bs: 12 },
          { weight_tier: "+5kg", min_price_bs: 12, max_price_bs: 18 },
        ],
      }),
    onSuccess: () => {
      setPartnerForm({
        name: "",
        zone: "Centro",
        address: "",
        opening_hours: "Lun-Sáb 09:00 a 19:00",
        phone: "",
      });
      refreshAll();
    },
  });
  const resolveIncMut = useMutation({
    mutationFn: (id: number) => superAdminApi.resolveIncident(id),
    onSuccess: refreshAll,
  });
  const demoMut = useMutation({
    mutationFn: superAdminApi.runDemo60s,
    onSuccess: (r) => {
      setDemoSteps(r.pasos);
      refreshAll();
    },
  });

  if (!authed) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 p-4">
        <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-2xl">
          <p className="text-xs font-bold uppercase tracking-wider text-cyan-600">
            Acceso Exclusivo Plataforma
          </p>
          <h1 className="mt-1 text-2xl font-black text-slate-900">Super Usuario Saturna (2FA)</h1>
          <p className="mt-1 text-xs text-slate-500">
            Login separado con verificación de dos factores (TOTP) para informes económicos,
            comisiones y administración global.
          </p>
          <form
            className="mt-5 space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              loginMut.mutate();
            }}
          >
            {loginErr && <ErrorNote error={loginErr} />}
            <Field label="Correo Super Usuario">
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </Field>
            <Field label="Contraseña">
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </Field>
            <Field label="Código 2FA (6 dígitos de Authenticator)">
              <input
                type="text"
                inputMode="numeric"
                maxLength={6}
                required
                placeholder="123456"
                value={totp}
                onChange={(e) => setTotp(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 font-mono text-sm tracking-widest"
              />
            </Field>
            <button
              type="submit"
              disabled={loginMut.isPending}
              className="w-full rounded-xl bg-brand-900 py-2.5 text-sm font-bold text-white hover:bg-brand-700"
            >
              {loginMut.isPending ? "Verificando 2FA…" : "Ingresar como Super Usuario"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  if (ovQ.isLoading) return <Loading />;
  if (ovQ.isError) {
    return (
      <div className="mx-auto max-w-lg p-6">
        <ErrorNote error={ovQ.error} />
        <button
          onClick={() => {
            superToken.clear();
            setAuthed(false);
          }}
          className="mt-3 rounded-lg bg-brand-900 px-4 py-2 text-sm text-white"
        >
          Volver a iniciar sesión
        </button>
      </div>
    );
  }

  const data = ovQ.data!;
  const prepaid = data.summary.billing_mode !== "comision";
  const report = repQ.data;
  const eligible = data.couriers.filter((c) => c.eligible);

  return (
    <div className="min-h-screen bg-slate-50 p-4 sm:p-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-xs font-bold uppercase tracking-wider text-cyan-700">
              Panel Super Usuario · RBAC Global
            </p>
            <h1 className="text-2xl font-black text-slate-900">
              Saturna — Control Económico y Logístico
            </h1>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => demoMut.mutate()}
              disabled={demoMut.isPending}
              className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-bold text-white hover:bg-emerald-700"
            >
              {demoMut.isPending ? "Ejecutando…" : "▶ Demo 60s Feria"}
            </button>
            <button
              onClick={refreshAll}
              className="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700"
            >
              Actualizar
            </button>
            <button
              onClick={() => {
                superToken.clear();
                setAuthed(false);
              }}
              className="rounded-xl bg-slate-200 px-3.5 py-2 text-sm font-semibold text-slate-700"
            >
              Cerrar sesión
            </button>
          </div>
        </div>

        {demoSteps && (
          <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-950">
            <div className="mb-1 flex justify-between font-bold">
              <span>Demo 60s completada — comisión reflejada en el informe diario</span>
              <button onClick={() => setDemoSteps(null)} className="underline">
                Ocultar
              </button>
            </div>
            {demoSteps.map((s) => (
              <p key={s}>{s}</p>
            ))}
          </div>
        )}

        {data.transit_alerts.length > 0 && (
          <div className="rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
            <strong>Alerta ({data.transit_alerts.length}):</strong> pedidos en tránsito a paquetería
            sin QR de ingreso escaneado:{" "}
            {data.transit_alerts.map((a) => `${a.code} (${a.destination})`).join(", ")}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            {prepaid ? (
              <>
                <p className="text-xs text-slate-500">Ingresos Saturna (créditos + entregas)</p>
                <p className="mt-1 text-2xl font-black text-emerald-700">
                  Bs{" "}
                  {((data.summary.credit_sales_bs ?? 0) + data.summary.total_commission_bs).toFixed(
                    2,
                  )}
                </p>
                <p className="text-[11px] text-slate-400">
                  Créditos Bs {(data.summary.credit_sales_bs ?? 0).toFixed(2)} · Comisión entrega Bs{" "}
                  {data.summary.total_commission_bs.toFixed(2)}
                </p>
              </>
            ) : (
              <>
                <p className="text-xs text-slate-500">Comisiones acumuladas</p>
                <p className="mt-1 text-2xl font-black text-emerald-700">
                  Bs {data.summary.total_commission_bs.toFixed(2)}
                </p>
              </>
            )}
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            <p className="text-xs text-slate-500">Recojos / Entregas</p>
            <p className="mt-1 text-2xl font-black text-slate-900">
              {data.summary.pickups_total} / {data.summary.deliveries_total}
            </p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            <p className="text-xs text-slate-500">Repartidores activos (pend.)</p>
            <p className="mt-1 text-2xl font-black text-slate-900">
              {data.summary.couriers_active} ({data.summary.couriers_pending})
            </p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4">
            <p className="text-xs text-slate-500">Incidentes / Alertas tránsito</p>
            <p className="mt-1 text-2xl font-black text-rose-600">
              {data.summary.open_incidents} / {data.summary.transit_alerts}
            </p>
          </div>
        </div>

        {data.cobros && (
          <div className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
            <p className="text-xs text-slate-500">
              Cobrado por repartidores (vendedores y clientes)
            </p>
            <p className="mt-1 text-xl font-black text-slate-900">
              Bs {data.cobros.total_bs.toFixed(2)}{" "}
              <span className="text-sm font-semibold text-slate-500">
                · 💵 efectivo Bs {data.cobros.efectivo_bs.toFixed(2)} · 📱 QR Bs{" "}
                {data.cobros.qr_bs.toFixed(2)} · {data.cobros.cantidad} cobros
              </span>
            </p>
            {data.cobros.ultimos.length > 0 && (
              <p className="mt-1 text-xs text-slate-500">
                Últimos:{" "}
                {data.cobros.ultimos
                  .slice(0, 5)
                  .map((c) => `${c.codigo} ${c.pagador} Bs ${c.monto_bs.toFixed(2)} (${c.metodo})`)
                  .join(" · ")}
              </p>
            )}
          </div>
        )}

        <SellerCreditsPanel />

        <SettlementsPanel prepaid={prepaid} />

        <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
          {(
            [
              ["money", "💰 Cómo gana Saturna"],
              ["reports", "Informes económicos"],
              ["viability", "Viabilidad económica"],
              ["orders", "Pedidos y despacho"],
              ["couriers", "Repartidores"],
              ["partners", "Paqueterías aliadas"],
              ["qrevents", "Auditoría qr_events"],
              ["incidents", "Incidentes"],
            ] as [TabKey, string][]
          ).map(([k, label]) => (
            <button
              key={k}
              onClick={() => setTab(k)}
              className={`rounded-xl px-3.5 py-2 text-sm font-semibold ${
                tab === k ? "bg-brand-900 text-white" : "bg-white text-slate-600 hover:bg-slate-100"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === "reports" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white p-4">
              <div className="flex gap-1.5">
                {(["diario", "semanal", "mensual", "anual"] as ReportPeriod[]).map((p) => (
                  <button
                    key={p}
                    onClick={() => setPeriod(p)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-bold uppercase ${
                      period === p ? "bg-cyan-500 text-brand-900" : "bg-slate-100 text-slate-600"
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
              <div className="flex gap-2">
                <button
                  onClick={() => superAdminApi.downloadReport(period, "csv")}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-bold text-slate-700 hover:bg-slate-50"
                >
                  ⬇ Exportar CSV
                </button>
                <button
                  onClick={() => superAdminApi.downloadReport(period, "pdf")}
                  className="rounded-lg bg-brand-900 px-3 py-1.5 text-xs font-bold text-white hover:bg-brand-700"
                >
                  ⬇ Exportar PDF
                </button>
              </div>
            </div>

            {report && (
              <>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <div className="rounded-2xl border border-slate-200 bg-white p-4">
                    {report.resumen.modo_cobro === "prepago" ? (
                      <>
                        <p className="text-xs text-slate-500">
                          Ingresos Saturna ({report.periodo})
                        </p>
                        <p className="text-xl font-black text-emerald-700">
                          Bs {(report.resumen.ingresos_saturna_bs ?? 0).toFixed(2)}
                        </p>
                        <p className="text-[11px] text-slate-400">
                          Créditos vendidos Bs{" "}
                          {(report.resumen.creditos_vendidos_bs ?? 0).toFixed(2)} + comisión entrega
                          Bs {report.resumen.comisiones_entrega_bs.toFixed(2)}
                          {report.resumen.comisiones_recojo_bs > 0 &&
                            ` + comisión recojo Bs ${report.resumen.comisiones_recojo_bs.toFixed(2)} (pedidos del modelo anterior)`}
                        </p>
                        <p className="text-[11px] text-slate-400">
                          {report.resumen.creditos_usados ?? 0} créditos usados ·{" "}
                          {report.resumen.creditos_regalados ?? 0} de regalo entregados (no son
                          ingreso)
                        </p>
                      </>
                    ) : (
                      <>
                        <p className="text-xs text-slate-500">Comisiones ({report.periodo})</p>
                        <p className="text-xl font-black text-emerald-700">
                          Bs {report.resumen.comisiones_total_bs.toFixed(2)}
                        </p>
                        <p className="text-[11px] text-slate-400">
                          Recojo Bs {report.resumen.comisiones_recojo_bs.toFixed(2)} · Entrega Bs{" "}
                          {report.resumen.comisiones_entrega_bs.toFixed(2)}
                        </p>
                      </>
                    )}
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-white p-4">
                    <p className="text-xs text-slate-500">Volumen pedidos</p>
                    <p className="text-xl font-black text-slate-900">
                      {report.resumen.volumen_total_pedidos}
                    </p>
                    <p className="text-[11px] text-slate-400">
                      Ticket prom.: Bs {report.resumen.ticket_promedio_bs.toFixed(2)}
                    </p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-white p-4">
                    <p className="text-xs text-slate-500">Facturación bruta</p>
                    <p className="text-xl font-black text-slate-900">
                      Bs {report.resumen.facturacion_bruta_bs.toFixed(2)}
                    </p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-white p-4">
                    <p className="text-xs text-slate-500">
                      Ref. interna USD ({report.resumen.tipo_cambio_interno_ref})
                    </p>
                    <p className="text-xl font-black text-slate-700">
                      USD{" "}
                      {(report.resumen.modo_cobro === "prepago"
                        ? (report.resumen.ingresos_saturna_usd_ref ?? 0)
                        : report.resumen.comisiones_total_usd_ref
                      ).toFixed(2)}
                    </p>
                  </div>
                </div>

                <div className="grid gap-4 lg:grid-cols-2">
                  <div className="rounded-2xl border border-slate-200 bg-white p-4">
                    <h3 className="mb-2 text-sm font-bold text-slate-900">
                      Facturación por paquetería aliada
                    </h3>
                    {report.por_paqueteria_aliada.length === 0 ? (
                      <p className="text-xs text-slate-500">Sin movimientos en este periodo.</p>
                    ) : (
                      <table className="w-full text-left text-xs">
                        <thead className="border-b text-slate-500">
                          <tr>
                            <th className="py-1.5">Paquetería</th>
                            <th className="py-1.5">Ped.</th>
                            <th className="py-1.5">Volumen</th>
                            <th className="py-1.5">Comisión</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y">
                          {report.por_paqueteria_aliada.map((p) => (
                            <tr key={p.paqueteria}>
                              <td className="py-1.5 font-medium">{p.paqueteria}</td>
                              <td className="py-1.5">{p.pedidos}</td>
                              <td className="py-1.5">Bs {p.volumen_total_bs.toFixed(2)}</td>
                              <td className="py-1.5 font-bold text-emerald-700">
                                Bs {p.comision_plataforma_bs.toFixed(2)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>

                  <div className="rounded-2xl border border-slate-200 bg-white p-4">
                    <h3 className="mb-2 text-sm font-bold text-slate-900">
                      Margen por zona (La Paz)
                    </h3>
                    {report.por_zona.length === 0 ? (
                      <p className="text-xs text-slate-500">Sin datos por zona en este periodo.</p>
                    ) : (
                      <table className="w-full text-left text-xs">
                        <thead className="border-b text-slate-500">
                          <tr>
                            <th className="py-1.5">Zona</th>
                            <th className="py-1.5">Ped.</th>
                            <th className="py-1.5">Volumen</th>
                            <th className="py-1.5">Margen</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y">
                          {report.por_zona.map((z) => (
                            <tr key={z.zona}>
                              <td className="py-1.5 font-medium">{z.zona}</td>
                              <td className="py-1.5">{z.pedidos}</td>
                              <td className="py-1.5">Bs {z.volumen_bs.toFixed(2)}</td>
                              <td className="py-1.5 font-bold text-cyan-700">
                                {z.margen_pct.toFixed(1)}%
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {tab === "viability" && <EconomicsPanel />}
        {tab === "money" && <RevenueModelPanel />}

        {tab === "orders" && (
          <div className="space-y-4">
            <section className="rounded-2xl border border-slate-200 bg-white p-4">
              <h2 className="mb-3 text-base font-bold">Entregas ({data.deliveries.length})</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b text-slate-500">
                    <tr>
                      <th className="py-2 pr-2">Código</th>
                      <th className="py-2 pr-2">Cliente / Zona</th>
                      <th className="py-2 pr-2">Estado</th>
                      <th className="py-2 pr-2">Total / Com.</th>
                      <th className="py-2">Despacho</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {data.deliveries.map((d) => {
                      const k = `d-${d.id}`;
                      const chosen = assignSel[k] ?? eligible[0]?.id ?? 0;
                      return (
                        <tr key={d.id}>
                          <td className="py-2 pr-2 font-mono font-bold">{d.code}</td>
                          <td className="py-2 pr-2">
                            {d.buyer_name} ({d.delivery_zone})
                          </td>
                          <td className="py-2 pr-2">{d.status}</td>
                          <td className="py-2 pr-2">
                            Bs {d.total_bs.toFixed(2)} (Com Bs {d.platform_commission_bs.toFixed(2)}
                            )
                          </td>
                          <td className="py-2">
                            {d.courier_name ? (
                              d.courier_name
                            ) : eligible.length > 0 ? (
                              <div className="flex gap-1">
                                <select
                                  value={chosen}
                                  onChange={(e) =>
                                    setAssignSel((s) => ({ ...s, [k]: Number(e.target.value) }))
                                  }
                                  className="rounded border px-1.5 py-1"
                                >
                                  {eligible.map((c) => (
                                    <option key={c.id} value={c.id}>
                                      {c.name}
                                    </option>
                                  ))}
                                </select>
                                <button
                                  onClick={() =>
                                    assignDeliveryMut.mutate({ id: d.id, courierId: chosen })
                                  }
                                  className="rounded bg-cyan-500 px-2 py-1 font-bold text-brand-900"
                                >
                                  Asignar
                                </button>
                              </div>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="rounded-2xl border border-slate-200 bg-white p-4">
              <h2 className="mb-3 text-base font-bold">Recojos ({data.pickups.length})</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b text-slate-500">
                    <tr>
                      <th className="py-2 pr-2">Código</th>
                      <th className="py-2 pr-2">Vendedor → Comprador / Contenido</th>
                      <th className="py-2 pr-2">Estado / QR Ingreso</th>
                      <th className="py-2 pr-2">Total / Com.</th>
                      <th className="py-2">Despacho</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {data.pickups.map((p) => {
                      const k = `p-${p.id}`;
                      const chosen = assignSel[k] ?? eligible[0]?.id ?? 0;
                      return (
                        <tr key={p.id}>
                          <td className="py-2 pr-2 font-mono font-bold">{p.code}</td>
                          <td className="py-2 pr-2">
                            {p.seller_name} → {p.buyer_name || "—"} (
                            {p.declared_content || "sin detalle"})
                          </td>
                          <td className="py-2 pr-2">
                            {p.status} · {p.intake_qr_validated ? "QR ingreso OK" : "Sin escanear"}
                          </td>
                          <td className="py-2 pr-2">
                            Bs {p.total_bs.toFixed(2)} (Com Bs {p.platform_commission_bs.toFixed(2)}
                            )
                          </td>
                          <td className="py-2">
                            {p.courier_name ? (
                              p.courier_name
                            ) : eligible.length > 0 ? (
                              <div className="flex gap-1">
                                <select
                                  value={chosen}
                                  onChange={(e) =>
                                    setAssignSel((s) => ({ ...s, [k]: Number(e.target.value) }))
                                  }
                                  className="rounded border px-1.5 py-1"
                                >
                                  {eligible.map((c) => (
                                    <option key={c.id} value={c.id}>
                                      {c.name}
                                    </option>
                                  ))}
                                </select>
                                <button
                                  onClick={() =>
                                    assignPickupMut.mutate({ id: p.id, courierId: chosen })
                                  }
                                  className="rounded bg-cyan-500 px-2 py-1 font-bold text-brand-900"
                                >
                                  Asignar
                                </button>
                              </div>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        )}

        {tab === "couriers" && (
          <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-bold">Repartidores ({data.couriers.length})</h2>
            {previewDoc && (
              <div
                onClick={() => setPreviewDoc(null)}
                className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4"
              >
                <div
                  onClick={(e) => e.stopPropagation()}
                  className="max-h-[90vh] max-w-2xl overflow-auto rounded-2xl bg-white p-4 shadow-2xl"
                >
                  <div className="mb-2 flex items-center justify-between gap-4">
                    <strong className="text-sm text-slate-900">{previewDoc.title}</strong>
                    <button
                      onClick={() => setPreviewDoc(null)}
                      className="rounded-lg bg-slate-100 px-2.5 py-1 text-xs font-bold text-slate-700"
                    >
                      Cerrar ×
                    </button>
                  </div>
                  <img
                    src={previewDoc.src}
                    alt={previewDoc.title}
                    className="max-h-[75vh] w-auto rounded-xl"
                  />
                </div>
              </div>
            )}
            {data.couriers.map((c) => (
              <div key={c.id} className="space-y-2 rounded-xl border p-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-bold text-slate-900">
                      {c.name} · {c.status} · ★ {c.avg_rating.toFixed(1)} ({c.rating_count})
                    </p>
                    <p className="text-slate-500">
                      Tel: {c.phone} · {c.vehicle_type} · Zonas: {c.zones.join(", ")} · Docs:{" "}
                      {c.documents.length}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    {c.status !== "activo" && (
                      <button
                        onClick={() =>
                          courierMut.mutate({ id: c.id, status: "activo", unblock: true })
                        }
                        className="rounded-lg bg-emerald-600 px-3 py-1 font-bold text-white"
                      >
                        Aprobar
                      </button>
                    )}
                    {c.status !== "suspendido" && (
                      <button
                        onClick={() => courierMut.mutate({ id: c.id, status: "suspendido" })}
                        className="rounded-lg bg-rose-100 px-3 py-1 font-bold text-rose-700"
                      >
                        Suspender
                      </button>
                    )}
                  </div>
                </div>
                {c.documents.length > 0 && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    {c.documents.map((doc) =>
                      doc.media_ref.startsWith("data:image/") ? (
                        <button
                          key={doc.id}
                          type="button"
                          onClick={() =>
                            setPreviewDoc({
                              title: `${c.name} — ${doc.doc_type.replace("_", " ").toUpperCase()}`,
                              src: doc.media_ref,
                            })
                          }
                          className="group flex flex-col items-center rounded-lg border border-slate-200 bg-slate-50 p-1 hover:border-cyan-500"
                        >
                          <img
                            src={doc.media_ref}
                            alt={doc.doc_type}
                            className="h-14 w-20 rounded object-cover"
                          />
                          <span className="mt-1 text-[10px] font-bold uppercase text-slate-600 group-hover:text-cyan-700">
                            {doc.doc_type.replace("_", " ")}
                          </span>
                        </button>
                      ) : (
                        <span
                          key={doc.id}
                          className="rounded bg-slate-100 px-2 py-1 text-[11px] text-slate-600"
                        >
                          {doc.doc_type.replace("_", " ").toUpperCase()}:{" "}
                          {doc.media_ref.slice(0, 28)}
                        </span>
                      ),
                    )}
                  </div>
                )}
              </div>
            ))}
          </section>
        )}

        {tab === "partners" && (
          <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
            <section className="space-y-2 rounded-2xl border border-slate-200 bg-white p-4">
              <h2 className="text-base font-bold">
                Directorio de paqueterías aliadas ({data.partners.length})
              </h2>
              {data.partners.map((p) => (
                <div
                  key={p.id}
                  className="flex items-center justify-between rounded-xl border p-3 text-xs"
                >
                  <div>
                    <p className="font-bold">
                      {p.name} ({p.zone})
                    </p>
                    <p className="text-slate-500">{p.opening_hours}</p>
                  </div>
                  <button
                    onClick={() => togglePartnerMut.mutate({ id: p.id, active: !p.active })}
                    className={`rounded-lg px-2.5 py-1 font-bold ${
                      p.active ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {p.active ? "Activa" : "Suspendida"}
                  </button>
                </div>
              ))}
            </section>
            <section className="rounded-2xl border border-slate-200 bg-white p-4">
              <h2 className="mb-3 text-base font-bold">Nueva aliada</h2>
              <form
                className="space-y-2.5"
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
                    className="w-full rounded-lg border px-2.5 py-1.5 text-sm"
                  />
                </Field>
                <Field label="Zona">
                  <input
                    required
                    value={partnerForm.zone}
                    onChange={(e) => setPartnerForm((f) => ({ ...f, zone: e.target.value }))}
                    className="w-full rounded-lg border px-2.5 py-1.5 text-sm"
                  />
                </Field>
                <button
                  type="submit"
                  className="w-full rounded-xl bg-brand-900 py-2 text-sm font-bold text-white"
                >
                  Registrar aliada
                </button>
              </form>
            </section>
          </div>
        )}

        {tab === "qrevents" && (
          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-base font-bold">
              Bitácora de escaneos `qr_events` ({data.qr_events.length})
            </h2>
            <table className="w-full text-left text-xs">
              <thead className="border-b text-slate-500">
                <tr>
                  <th className="py-1.5">Tipo QR</th>
                  <th className="py-1.5">Escaneado por</th>
                  <th className="py-1.5">Resultado</th>
                  <th className="py-1.5">Motivo</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.qr_events.map((q) => (
                  <tr key={q.id}>
                    <td className="py-1.5 font-mono">{q.qr_type}</td>
                    <td className="py-1.5">
                      {q.scanned_by_role} {q.scanned_by_phone}
                    </td>
                    <td
                      className={`py-1.5 font-bold ${q.result === "valido" ? "text-emerald-700" : "text-rose-600"}`}
                    >
                      {q.result}
                    </td>
                    <td className="py-1.5">{q.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        {tab === "incidents" && (
          <section className="space-y-2 rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-bold">Incidentes ({data.incidents.length})</h2>
            {data.incidents.map((inc) => (
              <div
                key={inc.id}
                className="flex items-center justify-between rounded-xl border p-3 text-xs"
              >
                <div>
                  <p className="font-bold">
                    {inc.incident_type} ({inc.status})
                  </p>
                  <p className="text-slate-600">{inc.detail}</p>
                </div>
                {inc.status === "abierto" && (
                  <button
                    onClick={() => resolveIncMut.mutate(inc.id)}
                    className="rounded-lg bg-emerald-100 px-2.5 py-1 font-bold text-emerald-800"
                  >
                    Resolver
                  </button>
                )}
              </div>
            ))}
          </section>
        )}
      </div>
    </div>
  );
}
