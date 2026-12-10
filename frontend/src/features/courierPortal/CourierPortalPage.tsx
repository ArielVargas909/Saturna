import { useEffect, useState } from "react";
import { Scanner } from "@yudiel/react-qr-scanner";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { ErrorNote, Field, Loading } from "../../components/ui";
import { ApiError } from "../../lib/api";
import { courierPortalApi, courierToken, type CourierOffer } from "./api";
import { pickupLabel } from "../../lib/format";

const PICKUP_STEPS = ["repartidor_asignado", "recogido", "en_transito_a_paqueteria", "entregado_en_paqueteria"];
const STEP_TEXT = ["Ir a recoger", "Recogido", "En camino", "Entregado"];

function StepBar({ estado }: { estado: string }) {
  const idx = Math.max(PICKUP_STEPS.indexOf(estado), estado.startsWith("entregado") || estado === "notificado_al_comprador" ? 3 : -1);
  return (
    <ol className="mt-3 grid grid-cols-4 gap-1" aria-label="Avance del recojo">
      {STEP_TEXT.map((t, i) => (
        <li key={t} className="text-center">
          <span className={`block h-2 rounded-full ${i <= idx ? "bg-emerald-500" : "bg-slate-200"}`} />
          <span className={`mt-1 block text-[10px] font-semibold ${i <= idx ? "text-emerald-700" : "text-slate-400"}`}>{t}</span>
        </li>
      ))}
    </ol>
  );
}

export default function CourierPortalPage() {
  const qc = useQueryClient();
  const [authed, setAuthed] = useState(() => Boolean(courierToken.get()));
  const [params] = useSearchParams();
  // El enlace que manda el bot trae ?tel=7xxxxxxx para que el repartidor solo pida su código
  const [phone, setPhone] = useState(() => (params.get("tel") ?? "").replace(/\D/g, "").slice(-8));
  const [code, setCode] = useState("");
  const [step, setStep] = useState<"phone" | "code">("phone");
  const [hint, setHint] = useState("");
  const [qrInputs, setQrInputs] = useState<Record<number, string>>({});
  const [scanDeliveryId, setScanDeliveryId] = useState<number | null>(null);
  const [handoverOpen, setHandoverOpen] = useState(false);
  const [handoverInput, setHandoverInput] = useState("");
  const [handoverMsg, setHandoverMsg] = useState("");
  const [payMethod, setPayMethod] = useState<"efectivo" | "qr">("efectivo");
  const [payQr, setPayQr] = useState<{ titulo: string; imagen: string; monto: number; nota?: string } | null>(null);
  const payQrMut = useMutation({
    mutationFn: ({ monto, concepto }: { monto: number; concepto: string; titulo: string }) =>
      courierPortalApi.paymentQR(monto, concepto),
    onSuccess: (r, v) => setPayQr({ titulo: v.titulo, imagen: r.imagen, monto: r.monto_bs, nota: r.nota }),
  });

  const reqMut = useMutation({
    mutationFn: () => courierPortalApi.requestCode(phone),
    onSuccess: (res) => {
      setStep("code");
      setHint(res.demo_code ? `${res.mensaje} (Demo: ${res.demo_code})` : res.mensaje);
    },
  });

  const verMut = useMutation({
    mutationFn: () => courierPortalApi.verifyCode(phone, code),
    onSuccess: (res) => {
      courierToken.set(res.access_token);
      setAuthed(true);
    },
  });

  const dashQ = useQuery({
    queryKey: ["courier-dashboard"],
    queryFn: courierPortalApi.dashboard,
    enabled: authed,
    refetchInterval: 15000,
  });

  const qrMut = useMutation({
    mutationFn: ({ id, val }: { id: number; val: string }) =>
      /^\d{6}$/.test(val.trim()) ? courierPortalApi.validatePIN(id, val.trim()) : courierPortalApi.validateQR(id, val.trim()),
    onSuccess: () => {
      setScanDeliveryId(null);
      qc.invalidateQueries({ queryKey: ["courier-dashboard"] });
    },
  });

  // Un solo escáner para los QR de traspaso: el del vendedor (recojo), el que genera la paquetería (ingreso)
  // y el del cliente (envío inmediato). Hasta que se escanea, el paso no queda registrado.
  const handoverMut = useMutation({
    mutationFn: (val: string) => courierPortalApi.scanHandover(val.trim(), payMethod),
    onSuccess: (res) => {
      setHandoverMsg(
        [res.mensaje_repartidor ?? res.mensaje ?? "QR validado", res.alerta_ubicacion].filter(Boolean).join(" "),
      );
      setHandoverInput("");
      setHandoverOpen(false);
      qc.invalidateQueries({ queryKey: ["courier-dashboard"] });
    },
  });

  // Sesión guardada vencida, de un repartidor que ya no existe o de otro número que el del enlace:
  // se borra y se vuelve a pedir el código, en vez de quedarse en "Sesión de repartidor inválida".
  const linkTel = (params.get("tel") ?? "").replace(/\D/g, "").slice(-8);
  const sessionPhone = dashQ.data?.repartidor.phone.replace(/\D/g, "") ?? "";
  const badSession =
    (dashQ.error instanceof ApiError && [401, 403].includes(dashQ.error.status)) ||
    (Boolean(linkTel) && Boolean(sessionPhone) && !sessionPhone.endsWith(linkTel));
  useEffect(() => {
    if (!badSession) return;
    courierToken.clear();
    qc.removeQueries({ queryKey: ["courier-dashboard"] });
    setStep("phone");
    setAuthed(false);
  }, [badSession, qc]);

  if (!authed) {
    return (
      <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-brand-900 p-4">
        <div className="stars pointer-events-none absolute inset-0" />
        <div className="login-cosmos pointer-events-none absolute inset-0 opacity-40" />
        <div className="relative w-full max-w-sm rounded-3xl bg-white p-6 shadow-2xl">
          <div className="-mt-14 mb-2 flex justify-center">
            <span className="flex h-20 w-20 items-center justify-center rounded-full bg-gradient-to-br from-cyan-500 to-brand-700 text-4xl shadow-lg ring-4 ring-white animate-[ride_2.4s_ease-in-out_infinite]" aria-hidden>
              🛵
            </span>
          </div>
          <p className="text-center text-xs font-bold uppercase tracking-widest text-cyan-600">Portal del repartidor</p>
          <h1 className="mt-1 text-center text-2xl font-black text-slate-900">¡Hola! 👋</h1>
          <p className="mt-1 text-center text-sm text-slate-500">
            {step === "phone" ? "Paso 1 de 2: escribe tu número y te mandamos un código por WhatsApp." : "Paso 2 de 2: escribe el código que te llegó por WhatsApp."}
          </p>
          <ErrorNote error={reqMut.error || verMut.error} />
          {hint && <p className="mt-2 rounded-lg bg-sky-50 p-2 text-xs text-sky-900">{hint}</p>}

          {step === "phone" ? (
            <form
              className="mt-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                reqMut.mutate();
              }}
            >
              <Field label="Tu teléfono registrado">
                <input
                  required
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="79990001"
                  inputMode="tel"
                  className="input text-lg"
                />
              </Field>
              <button type="submit" className="btn-primary w-full py-3.5 text-base">
                📲 Enviar código por WhatsApp
              </button>
            </form>
          ) : (
            <form
              className="mt-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                verMut.mutate();
              }}
            >
              <Field label="Código de 6 dígitos">
                <input
                  required
                  maxLength={6}
                  inputMode="numeric"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  className="input text-center font-mono text-2xl tracking-[0.5em]"
                />
              </Field>
              <button type="submit" className="btn-accent w-full py-3.5 text-base">
                ✅ Ingresar
              </button>
            </form>
          )}
        </div>
      </div>
    );
  }

  if (dashQ.isLoading || badSession) return <Loading />;
  if (dashQ.isError) return <ErrorNote error={dashQ.error} />;
  const data = dashQ.data!;

  return (
    <div className="min-h-screen bg-slate-50 p-4">
      <div className="mx-auto max-w-xl space-y-5">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-xl font-black text-slate-900">{data.repartidor.name}</h1>
            <p className="text-xs text-slate-500">
              {data.repartidor.vehicle_type} · ★ {data.repartidor.avg_rating.toFixed(1)} · {data.repartidor.status}
            </p>
          </div>
          <button
            onClick={() => {
              courierToken.clear();
              setAuthed(false);
            }}
            className="rounded-lg bg-slate-200 px-3 py-1.5 text-xs font-bold text-slate-700"
          >
            Salir
          </button>
        </div>

        <div className="rounded-2xl bg-brand-900 p-4 text-white">
          <p className="text-xs text-slate-300">Mis ganancias completadas</p>
          <p className="mt-1 text-2xl font-black">Bs {data.ganancias.total_ganado_bs.toFixed(2)}</p>
          <p className="text-[11px] text-slate-300">
            Recojos: Bs {data.ganancias.recojos_completados_bs.toFixed(2)} · Entregas: Bs{" "}
            {data.ganancias.entregas_completadas_bs.toFixed(2)}
          </p>
          {data.cobros && (
            <p className="mt-2 border-t border-white/20 pt-2 text-[11px] text-slate-200">
              Cobrado a clientes: Bs {data.cobros.total_bs.toFixed(2)} (💵 efectivo Bs {data.cobros.efectivo_bs.toFixed(2)}{" "}
              te lo quedas · 📱 QR Bs {data.cobros.qr_bs.toFixed(2)})
            </p>
          )}
        </div>

        <ErrorNote error={qrMut.error} />

        <OffersSection />

        {data.saldo && (data.modo_cobro !== "prepago" || data.saldo.deuda_bs !== 0) && (
          <div
            className={`rounded-2xl border p-4 text-xs ${
              data.saldo.bloqueado_por_deuda ? "border-rose-300 bg-rose-50" : "border-slate-200 bg-white"
            }`}
          >
            <p className="font-bold text-slate-900">Mi saldo con Saturna</p>
            <p className="mt-1 text-lg font-black">
              {data.saldo.deuda_bs >= 0
                ? `Debes Bs ${data.saldo.deuda_bs.toFixed(2)}`
                : `Saturna te debe Bs ${(-data.saldo.deuda_bs).toFixed(2)}`}
            </p>
            <p className="text-slate-500">
              Te quedas con el efectivo que cobras y le debes a Saturna su comisión. Lo que te pagan por QR entra a
              Saturna y te devolvemos tu parte. Límite de deuda: Bs {data.saldo.limite_bs.toFixed(2)}.
            </p>
            {data.saldo.bloqueado_por_deuda && (
              <p className="mt-1 font-semibold text-rose-700">Pasaste el límite: no recibirás pedidos hasta pagar.</p>
            )}
            {data.saldo.deuda_bs > 0 && (
              <button
                onClick={() =>
                  payQrMut.mutate({ monto: data.saldo!.deuda_bs, concepto: "Deuda repartidor", titulo: "Pagar mi deuda" })
                }
                className="mt-2 rounded-lg bg-brand-900 px-3 py-1.5 font-bold text-white"
              >
                📱 Pagar mi deuda con QR
              </button>
            )}
          </div>
        )}

        {payQr && (
          <div className="rounded-2xl border-2 border-emerald-500 bg-white p-4 text-center shadow-md">
            <div className="flex items-center justify-between text-xs font-bold text-slate-700">
              <span>{payQr.titulo}</span>
              <button onClick={() => setPayQr(null)} className="text-slate-500 underline">
                Cerrar
              </button>
            </div>
            <p className="mt-1 text-2xl font-black text-slate-900">Bs {payQr.monto.toFixed(2)}</p>
            <img src={payQr.imagen} alt="QR de pago" className="mx-auto my-2 h-56 w-56 rounded-lg border bg-white p-2" />
            {payQr.nota && <p className="text-[11px] text-slate-400">{payQr.nota}</p>}
          </div>
        )}
        <ErrorNote error={payQrMut.error} />

        <section className="rounded-2xl border-2 border-cyan-500 bg-white p-4 shadow-md">
          <h2 className="text-sm font-bold text-slate-900">Escanear QR de traspaso</h2>
          <p className="mt-1 text-xs text-slate-500">
            Al recoger: QR que te muestra el vendedor. En la paquetería: QR que genera el encargado. En envío
            inmediato: QR del cliente.
          </p>
          <div className="mt-3 rounded-xl bg-slate-50 p-2.5 text-xs">
            <p className="font-semibold text-slate-700">¿Cómo te pagaron? (al recoger o entregar)</p>
            <div className="mt-1.5 flex gap-2">
              {(["efectivo", "qr"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setPayMethod(m)}
                  className={`rounded-lg px-3 py-1.5 font-bold ${
                    payMethod === m ? "bg-brand-900 text-white" : "border border-slate-200 bg-white text-slate-700"
                  }`}
                >
                  {m === "efectivo" ? "💵 Efectivo" : "📱 QR"}
                </button>
              ))}
            </div>
            <p className="mt-1 text-[11px] text-slate-500">En la paquetería no se cobra: solo escanea.</p>
          </div>
          {handoverOpen && (
            <div className="mt-3 overflow-hidden rounded-xl border bg-black">
              <Scanner
                onScan={(codes) => {
                  const val = codes[0]?.rawValue?.trim();
                  if (val && !handoverMut.isPending) handoverMut.mutate(val);
                }}
                formats={["qr_code"]}
                onError={() => undefined}
                components={{ finder: true }}
                styles={{ container: { width: "100%" } }}
              />
            </div>
          )}
          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={() => {
                setHandoverMsg("");
                setHandoverOpen((v) => !v);
              }}
              className="rounded-lg bg-cyan-500 px-3 py-2 text-xs font-bold text-brand-900"
            >
              {handoverOpen ? "Cerrar cámara" : "📷 Escanear QR"}
            </button>
            <input
              value={handoverInput}
              onChange={(e) => setHandoverInput(e.target.value)}
              placeholder="O escribe el código"
              className="flex-1 rounded-lg border px-2.5 py-1.5 font-mono text-xs"
            />
            <button
              onClick={() => handoverInput.trim() && handoverMut.mutate(handoverInput)}
              disabled={handoverMut.isPending}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white"
            >
              Validar
            </button>
          </div>
          <div className="mt-2">
            <ErrorNote error={handoverMut.error} />
          </div>
          {handoverMsg && (
            <p className="mt-2 rounded-lg bg-emerald-50 p-2 text-xs font-semibold text-emerald-900">{handoverMsg}</p>
          )}
        </section>

        <section className="space-y-2.5">
          <h2 className="text-sm font-bold text-slate-900">Mis entregas asignadas ({data.entregas.length})</h2>
          {data.entregas.map((d) => (
            <div key={d.id} className="rounded-2xl border bg-white p-4 text-xs shadow-sm">
              <div className="flex justify-between font-bold">
                <span>
                  {d.codigo} · {pickupLabel(d.estado)}
                </span>
                <span className="text-emerald-700">Pago: Bs {d.tarifa_repartidor_bs.toFixed(2)}</span>
              </div>
              <p className="mt-1 text-slate-600">
                Dirección: {d.direccion_entrega} ({d.zona})
              </p>
              <p className="text-slate-600">
                Contacto: {d.contacto_nombre} · {d.contacto_telefono}
              </p>
              {d.estado !== "entregado" && (
                <div className="mt-3 space-y-2">
                  {scanDeliveryId === d.id && (
                    <div className="overflow-hidden rounded-xl border bg-black">
                      <Scanner
                        onScan={(codes) => {
                          const val = codes[0]?.rawValue?.trim();
                          if (val && !qrMut.isPending) qrMut.mutate({ id: d.id, val });
                        }}
                        formats={["qr_code"]}
                        onError={() => undefined}
                        components={{ finder: true }}
                        styles={{ container: { width: "100%" } }}
                      />
                    </div>
                  )}
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => setScanDeliveryId((cur) => (cur === d.id ? null : d.id))}
                      className="rounded-lg bg-cyan-500 px-2.5 py-1.5 font-bold text-brand-900"
                    >
                      {scanDeliveryId === d.id ? "Cerrar" : "📷 QR"}
                    </button>
                    <input
                      value={qrInputs[d.id] ?? ""}
                      onChange={(e) => setQrInputs((s) => ({ ...s, [d.id]: e.target.value }))}
                      placeholder="Código QR o PIN 6 dígitos"
                      className="flex-1 rounded-lg border px-2.5 py-1.5 font-mono text-xs"
                    />
                    <button
                      onClick={() => qrMut.mutate({ id: d.id, val: qrInputs[d.id] ?? "" })}
                      className="rounded-lg bg-emerald-600 px-3 py-1.5 font-bold text-white"
                    >
                      Validar
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </section>

        <section className="space-y-2.5">
          <h2 className="text-sm font-bold text-slate-900">Mis recojos asignados ({data.recojos.length})</h2>
          {data.recojos.map((p) => (
            <div key={p.id} className="rounded-2xl border bg-white p-4 text-xs shadow-sm">
              <div className="flex justify-between font-bold">
                <span>
                  {p.codigo} · {pickupLabel(p.estado)}
                </span>
                <span className="text-emerald-700">Pago: Bs {p.tarifa_repartidor_bs.toFixed(2)}</span>
              </div>
              <p className="mt-1 text-slate-600">
                Recoger en: {p.direccion_recojo} ({p.zona}) → {p.destino_paqueteria}
              </p>
              <p className="text-slate-600">
                Vendedor: {p.contacto_nombre} · {p.contacto_telefono}
              </p>
              <StepBar estado={p.estado} />
              {["repartidor_asignado", "recogido", "en_transito_a_paqueteria"].includes(p.estado) &&
                (p.cobrar_vendedor_bs ?? 0) > 0 && (
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    <p className="font-semibold text-amber-700">
                      Cobrar al vendedor: Bs {(p.cobrar_vendedor_bs ?? 0).toFixed(2)}
                      {p.modo_servicio === "inmediato" && ` · al cliente: Bs ${(p.cobrar_cliente_bs ?? 0).toFixed(2)}`}
                    </p>
                    <button
                      onClick={() =>
                        payQrMut.mutate({
                          monto: p.cobrar_vendedor_bs ?? 0,
                          concepto: p.codigo,
                          titulo: `Cobro al vendedor · ${p.codigo}`,
                        })
                      }
                      className="rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white"
                    >
                      📱 QR de cobro
                    </button>
                    {p.modo_servicio === "inmediato" && (
                      <button
                        onClick={() =>
                          payQrMut.mutate({
                            monto: p.cobrar_cliente_bs ?? 0,
                            concepto: p.codigo,
                            titulo: `Cobro al cliente · ${p.codigo}`,
                          })
                        }
                        className="rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white"
                      >
                        📱 QR cliente
                      </button>
                    )}
                  </div>
                )}
              {(p.mapa_recojo || p.mapa_destino) && (
                <p className="mt-1 flex gap-3">
                  {p.mapa_recojo && (
                    <a href={p.mapa_recojo} target="_blank" rel="noreferrer" className="font-semibold text-cyan-700 underline">
                      📍 Mapa del recojo
                    </a>
                  )}
                  {p.mapa_destino && (
                    <a href={p.mapa_destino} target="_blank" rel="noreferrer" className="font-semibold text-cyan-700 underline">
                      📍 Mapa del destino
                    </a>
                  )}
                </p>
              )}
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}

/** Pedidos disponibles: el primero que los acepta se los lleva. Sin datos personales hasta tomarlos. */
function OffersSection() {
  const qc = useQueryClient();
  const [msg, setMsg] = useState("");
  const offersQ = useQuery({ queryKey: ["courier-offers"], queryFn: courierPortalApi.offers, refetchInterval: 15000 });
  const takeMut = useMutation({
    mutationFn: (o: CourierOffer) => courierPortalApi.takeOffer(o.tipo, o.id),
    onSuccess: (r) => {
      setMsg(r.mensaje);
      qc.invalidateQueries({ queryKey: ["courier-offers"] });
      qc.invalidateQueries({ queryKey: ["courier-dashboard"] });
    },
    onError: () => qc.invalidateQueries({ queryKey: ["courier-offers"] }),
  });
  const o = offersQ.data;
  return (
    <section className="rounded-2xl border-2 border-amber-400 bg-white p-4 shadow-md">
      <h2 className="text-sm font-bold text-slate-900">🛵 Pedidos disponibles ({o?.disponibles.length ?? 0})</h2>
      <p className="mt-1 text-xs text-slate-500">
        El primero que acepta se lo lleva. Verás la dirección y el teléfono al tomarlo.
      </p>
      {o && !o.puedo_tomar && o.motivo && (
        <p className="mt-2 rounded-lg bg-rose-50 p-2 text-xs font-semibold text-rose-700">{o.motivo}</p>
      )}
      {msg && <p className="mt-2 rounded-lg bg-emerald-50 p-2 text-xs font-semibold text-emerald-900">{msg}</p>}
      <ErrorNote error={takeMut.error || offersQ.error} />
      <div className="mt-2 space-y-2">
        {o?.disponibles.map((x) => (
          <div key={`${x.tipo}-${x.id}`} className="flex items-center justify-between gap-2 rounded-xl border p-2.5 text-xs">
            <div>
              <p className="font-bold">
                {x.tipo === "recojo" ? "Recojo" : "Entrega"} {x.codigo} ·{" "}
                <span className="text-emerald-700">ganas Bs {x.ganancia_bs.toFixed(2)}</span>
              </p>
              <p className="text-slate-600">
                {x.zona_recojo} → {x.destino} · {x.paquetes} paquete(s)
                {x.programado_para ? ` · 🗓️ ${x.programado_para}` : ""}
              </p>
            </div>
            <button
              onClick={() => takeMut.mutate(x)}
              disabled={takeMut.isPending || !o.puedo_tomar}
              className="rounded-lg bg-amber-400 px-3 py-2 font-bold text-brand-900 disabled:opacity-50"
            >
              Tomar
            </button>
          </div>
        ))}
        {o && o.disponibles.length === 0 && <p className="text-xs text-slate-400">No hay pedidos por ahora.</p>}
        {o && o.programados_proximos.length > 0 && (
          <p className="text-[11px] text-slate-500">
            Programados más adelante: {o.programados_proximos.map((x) => `${x.codigo} (${x.programado_para})`).join(", ")}.
            Aparecen para tomar 90 minutos antes.
          </p>
        )}
      </div>
    </section>
  );
}
