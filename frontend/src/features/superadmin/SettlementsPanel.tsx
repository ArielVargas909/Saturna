import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ErrorNote } from "../../components/ui";
import { superAdminApi } from "./api";

// Liquidación con repartidores: el repartidor se queda con el efectivo y debe la comisión de Saturna;
// lo cobrado por QR entra a Saturna, que le debe su parte. Aquí se registran los pagos recibidos.
export default function SettlementsPanel({ prepaid = false }: { prepaid?: boolean }) {
  const qc = useQueryClient();
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const q = useQuery({
    queryKey: ["courier-balances"],
    queryFn: superAdminApi.courierBalances,
    refetchInterval: 20000,
  });
  const pay = useMutation({
    mutationFn: ({ id, amount }: { id: number; amount: number }) =>
      superAdminApi.registerSettlement(id, amount, amount > 0 ? "qr" : "transferencia"),
    onSuccess: (_r, v) => {
      setAmounts((s) => ({ ...s, [v.id]: "" }));
      void qc.invalidateQueries({ queryKey: ["courier-balances"] });
    },
  });
  const rows = q.data?.repartidores ?? [];
  // En prepago el repartidor cobra solo su tarifa: no debe comisión. El panel solo aparece si queda
  // algún saldo pendiente (pagos por QR que Saturna debe pasarle, o deudas del modelo anterior).
  const pending = rows.filter((r) => Math.abs(r.deuda_bs) > 0.009);
  if (prepaid && pending.length === 0) return null;

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 text-sm">
      <p className="text-xs text-slate-500">
        {prepaid
          ? "Saldos pendientes con repartidores (cobros por QR que Saturna debe pasarles o deudas anteriores)"
          : `Liquidación con repartidores · límite de deuda Bs ${(q.data?.limite_bs ?? 0).toFixed(2)} (si lo pasan, no reciben pedidos)`}
      </p>
      <ErrorNote error={q.error || pay.error} />
      {rows.length === 0 ? (
        <p className="mt-2 text-xs text-slate-500">Aún no hay cobros de repartidores.</p>
      ) : (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b text-slate-500">
              <tr>
                <th className="py-1.5 pr-2">Repartidor</th>
                <th className="py-1.5 pr-2">Comisión en efectivo</th>
                <th className="py-1.5 pr-2">Su parte cobrada por QR</th>
                <th className="py-1.5 pr-2">Pagado</th>
                <th className="py-1.5 pr-2">Saldo</th>
                <th className="py-1.5">Registrar pago</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {(prepaid ? pending : rows).map((r) => (
                <tr key={r.courier_id}>
                  <td className="py-1.5 pr-2 font-semibold">
                    {r.nombre} <span className="font-normal text-slate-400">{r.telefono}</span>
                  </td>
                  <td className="py-1.5 pr-2">Bs {r.comisiones_en_efectivo_bs.toFixed(2)}</td>
                  <td className="py-1.5 pr-2">
                    Bs {r.cobrado_por_qr_para_repartidor_bs.toFixed(2)}
                  </td>
                  <td className="py-1.5 pr-2">Bs {r.liquidado_bs.toFixed(2)}</td>
                  <td
                    className={`py-1.5 pr-2 font-bold ${r.bloqueado_por_deuda ? "text-rose-600" : "text-slate-900"}`}
                  >
                    {r.deuda_bs >= 0
                      ? `Debe Bs ${r.deuda_bs.toFixed(2)}`
                      : `Saturna le debe Bs ${(-r.deuda_bs).toFixed(2)}`}
                    {r.bloqueado_por_deuda && " · bloqueado"}
                  </td>
                  <td className="py-1.5">
                    <div className="flex gap-1">
                      <input
                        value={amounts[r.courier_id] ?? ""}
                        onChange={(e) =>
                          setAmounts((s) => ({ ...s, [r.courier_id]: e.target.value }))
                        }
                        placeholder={Math.abs(r.deuda_bs).toFixed(2)}
                        className="w-20 rounded border px-1.5 py-0.5"
                      />
                      <button
                        disabled={pay.isPending || r.deuda_bs === 0}
                        onClick={() => {
                          const raw = Number(amounts[r.courier_id] || Math.abs(r.deuda_bs));
                          if (raw > 0)
                            pay.mutate({ id: r.courier_id, amount: r.deuda_bs >= 0 ? raw : -raw });
                        }}
                        className="rounded bg-brand-900 px-2 py-0.5 font-bold text-white"
                      >
                        {r.deuda_bs >= 0 ? "Recibí pago" : "Le pagué"}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
