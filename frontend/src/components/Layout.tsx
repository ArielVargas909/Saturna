import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../features/auth/AuthProvider";

const NAV = [
  { to: "/", label: "Panel", hint: "Resumen del día", icon: "📊", end: true },
  { to: "/packages", label: "Paquetes", hint: "Todo lo que guardas", icon: "📦" },
  { to: "/scanner", label: "Escanear QR", hint: "Entregar al cliente", icon: "📷" },
  { to: "/agent", label: "Agente IA", hint: "Pregúntale lo que sea", icon: "🤖" },
  { to: "/partner-ops", label: "Operación", hint: "Recojos y QR de ingreso", icon: "🚚" },
  { to: "/team", label: "Equipo", hint: "Tus operadores", icon: "👥", owner: true },
  { to: "/settings", label: "Ajustes", hint: "Datos de tu paquetería", icon: "⚙️", owner: true },
];

function greeting() {
  const h = new Date().getHours();
  if (h < 12) return "Buenos días";
  if (h < 19) return "Buenas tardes";
  return "Buenas noches";
}

export default function Layout() {
  const { user, logout } = useAuth();
  const items = NAV.filter((n) => !n.owner || user?.role === "owner");
  return (
    <div className="relative min-h-screen overflow-hidden lg:grid lg:grid-cols-[17rem_1fr]">
      <div className="pointer-events-none fixed -right-40 top-20 h-80 w-80 rounded-full bg-cyan-500/10 blur-3xl" />
      <aside className="relative hidden flex-col overflow-hidden bg-brand-900 p-4 text-slate-200 shadow-[12px_0_36px_rgba(11,20,69,0.16)] lg:flex">
        <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_110%_-10%,rgba(31,182,245,0.18),transparent_45%),radial-gradient(circle_at_-20%_110%,rgba(247,37,75,0.12),transparent_38%)]" />
        <div className="relative flex items-center gap-3 px-3 py-4">
          <img src={`${import.meta.env.BASE_URL}logo-icon.svg`} alt="Saturna" className="h-11 w-11 rounded-xl" />
          <p className="text-2xl font-black tracking-tight text-white">Saturna</p>
        </div>
        <nav className="relative mt-2 flex flex-1 flex-col gap-1">
          {items.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.end}
              className={({ isActive }) =>
                `group flex items-center gap-3 rounded-2xl px-3 py-2.5 transition-all duration-200 ${isActive ? "bg-cyan-500 text-brand-900 shadow-[0_8px_22px_rgba(31,182,245,0.28)]" : "text-slate-200 hover:translate-x-1 hover:bg-white/10"}`
              }
            >
              {({ isActive }) => (
                <>
                  <span
                    aria-hidden
                    className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-xl ${isActive ? "bg-white/70" : "bg-white/10"}`}
                  >
                    {n.icon}
                  </span>
                  <span className="min-w-0">
                    <span className="block text-[15px] font-bold leading-tight">{n.label}</span>
                    <span className={`block truncate text-[11px] ${isActive ? "text-brand-900/70" : "text-slate-400"}`}>
                      {n.hint}
                    </span>
                  </span>
                </>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="relative mt-3 rounded-2xl bg-white/5 p-3 text-xs">
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-gradient-to-br from-cyan-500 to-crimson-600 text-base font-black text-white">
              {(user?.name ?? "?").slice(0, 1).toUpperCase()}
            </span>
            <div className="min-w-0">
              <p className="truncate font-semibold text-white">{user?.name}</p>
              <p className="text-slate-400">{user?.role === "owner" ? "Propietario" : "Operador"}</p>
            </div>
          </div>
          <button onClick={logout} className="mt-3 w-full rounded-xl border border-white/15 py-2 font-semibold text-slate-200 hover:bg-white/10">
            🚪 Cerrar sesión
          </button>
        </div>
      </aside>

      <main className="min-w-0 p-4 pb-28 sm:p-8 lg:pb-8">
        <div className="mb-5 flex items-center gap-3 rounded-2xl border border-app-border bg-white/80 px-4 py-3 shadow-sm backdrop-blur">
          <span className="text-2xl" aria-hidden>
            🪐
          </span>
          <p className="text-sm text-app-muted">
            <span className="font-bold text-ink">
              {greeting()}, {user?.name?.split(" ")[0] ?? ""}
            </span>{" "}
            · Elige una opción del menú. Todo se hace con un toque.
          </p>
        </div>
        <Outlet />
      </main>

      <nav
        className="fixed inset-x-2 bottom-2 z-40 grid rounded-2xl border border-slate-200 bg-white/95 pb-[env(safe-area-inset-bottom)] shadow-[0_10px_30px_rgba(11,20,69,0.18)] backdrop-blur lg:hidden"
        style={{ gridTemplateColumns: `repeat(${items.length + 1}, minmax(0, 1fr))` }}
      >
        {items.map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.end}
            className={({ isActive }) =>
              `m-1 flex flex-col items-center gap-0.5 rounded-xl py-1.5 text-[11px] font-semibold transition-all duration-200 ${isActive ? "bg-cyan-500/15 text-brand-900" : "text-slate-500"}`
            }
          >
            <span aria-hidden className="text-xl leading-none">
              {n.icon}
            </span>
            {n.label.split(" ")[0]}
          </NavLink>
        ))}
        <button
          onClick={logout}
          className="m-1 flex flex-col items-center gap-0.5 rounded-xl py-1.5 text-[11px] font-semibold text-slate-500"
        >
          <span aria-hidden className="text-xl leading-none">
            🚪
          </span>
          Salir
        </button>
      </nav>
    </div>
  );
}
