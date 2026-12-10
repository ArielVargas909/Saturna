import { useState, type FormEvent } from "react";
import { ErrorNote, Field } from "../../components/ui";
import { useAuth } from "./AuthProvider";

export default function LoginPage() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [f, setF] = useState({
    tenant_name: "",
    address: "",
    zone: "La Paz",
    name: "",
    email: "",
    password: "",
    phone: "",
  });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [showPass, setShowPass] = useState(false);
  const set = (k: string) => (e: { target: { value: string } }) =>
    setF({ ...f, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") await login(f.email, f.password);
      else await register({ ...f, phone: f.phone || null });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen bg-brand-900 lg:grid-cols-[1.15fr_1fr]">
      <section className="relative overflow-hidden p-6 text-white sm:p-10 lg:p-12">
        <div className="stars pointer-events-none absolute inset-0" />
        <div className="login-cosmos pointer-events-none absolute inset-0 opacity-40" />

        <div className="relative flex items-center gap-3">
          <img src={`${import.meta.env.BASE_URL}logo-icon.svg`} alt="Saturna" className="h-12 w-12 sm:h-14 sm:w-14" />
          <div>
            <h1 className="text-2xl font-black tracking-tight sm:text-3xl">Saturna</h1>
            <p className="text-xs font-semibold uppercase tracking-[0.2em] text-cyan-500">Paquetería inteligente</p>
          </div>
        </div>

        <div className="relative mt-8 grid items-center gap-8 lg:mt-10 xl:grid-cols-[1fr_auto]">
          <div className="rise max-w-xl">
            <span className="inline-flex items-center gap-2 rounded-full border border-cyan-500/40 bg-cyan-500/10 px-3 py-1 text-xs font-bold text-cyan-500">
              🪐 Tus paquetes en órbita, siempre ubicados
            </span>
            <p className="mt-4 text-3xl font-black leading-tight sm:text-5xl">
              Del vendedor al cliente,{" "}
              <span className="bg-gradient-to-r from-cyan-500 to-[#FF5C7A] bg-clip-text text-transparent">sin perder ni uno.</span>
            </p>
            <p className="mt-4 hidden text-base text-slate-300 sm:block">
              El vendedor pide por WhatsApp, el repartidor recoge con QR y tu paquetería guarda y entrega. Todo con un toque.
            </p>
          </div>

          {/* Planeta Saturna con paquetes orbitando */}
          <div className="relative mx-auto hidden h-64 w-64 sm:block" aria-hidden>
            <div className="orbit-track absolute inset-0">
              <span className="absolute left-1/2 top-0 -translate-x-1/2 text-3xl">📦</span>
              <span className="absolute bottom-6 left-0 text-2xl">📲</span>
              <span className="absolute bottom-6 right-0 text-2xl">🛵</span>
            </div>
            <div className="orbit-track slow absolute inset-8">
              <span className="absolute -right-2 top-1/2 text-xl">✨</span>
              <span className="absolute -left-2 top-1/3 text-xl">🔳</span>
            </div>
            <div className="planet absolute inset-[4.5rem] rounded-full" />
            <div className="absolute inset-0 flex items-center justify-center">
              <div className="planet-ring h-52 w-52" />
            </div>
          </div>
        </div>

        {/* Ruta animada */}
        <div className="relative mt-8 rounded-3xl border border-white/10 bg-white/5 p-5 backdrop-blur-sm">
          <p className="mb-3 text-xs font-bold uppercase tracking-widest text-slate-400">Así viaja un paquete</p>
          <div className="relative h-14">
            <div className="absolute inset-x-6 top-1/2 h-1 -translate-y-1/2 rounded-full bg-[repeating-linear-gradient(90deg,rgba(31,182,245,0.8)_0_12px,transparent_12px_22px)]" />
            <span className="route-rider absolute top-1/2 -translate-y-[85%] text-2xl">🛵</span>
            <div className="relative flex h-full items-center justify-between">
              {[
                ["🏠", "Vendedor"],
                ["🏪", "Paquetería"],
                ["🙋", "Cliente"],
              ].map(([icon, label]) => (
                <span key={label} className="flex flex-col items-center">
                  <span className="flex h-11 w-11 items-center justify-center rounded-full bg-white text-2xl shadow-lg">{icon}</span>
                </span>
              ))}
            </div>
          </div>
          <div className="mt-1 flex justify-between text-xs font-semibold text-slate-300">
            <span>Vendedor</span>
            <span>Paquetería</span>
            <span>Cliente</span>
          </div>
        </div>

        <div className="relative mt-6 hidden gap-3 sm:grid sm:grid-cols-2 xl:grid-cols-4">
          {[
            ["💬", "Pide por WhatsApp", "Texto o audio"],
            ["🔳", "QR de un solo uso", "Nadie se equivoca"],
            ["📍", "Ubicación GPS", "Llega a la puerta"],
            ["💵", "Efectivo o QR", "Cobro registrado"],
          ].map(([icon, t, d]) => (
            <div key={t} className="rounded-2xl border border-white/10 bg-white/5 p-3">
              <p className="text-2xl">{icon}</p>
              <p className="mt-1 text-sm font-bold">{t}</p>
              <p className="text-xs text-slate-400">{d}</p>
            </div>
          ))}
        </div>
        <p className="relative mt-6 hidden text-sm text-slate-400 lg:block">Hecho en Bolivia para paqueterías de La Paz y El Alto 🇧🇴</p>
      </section>

      <section className="flex items-start justify-center bg-gradient-to-b from-brand-900 to-brand-700 px-4 pb-10 pt-2 lg:items-center lg:bg-app-bg lg:from-app-bg lg:to-app-bg lg:p-10">
        <form onSubmit={submit} className="glass-card rise w-full max-w-md space-y-4 rounded-[2rem] border border-white/80 bg-white/95 p-6 shadow-2xl sm:p-8">
          <div className="grid grid-cols-2 gap-1 rounded-2xl bg-app-bg p-1 text-sm font-bold">
            {(["login", "register"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => {
                  setMode(m);
                  setError(null);
                }}
                className={`rounded-xl py-2.5 ${mode === m ? "bg-white text-brand-900 shadow" : "text-app-muted"}`}
              >
                {m === "login" ? "🔑 Ingresar" : "✨ Soy nuevo"}
              </button>
            ))}
          </div>
          <div>
            <h2 className="text-2xl font-black text-brand-900">
              {mode === "login" ? "¡Hola de nuevo! 👋" : "Crea tu cuenta gratis 🚀"}
            </h2>
            <p className="mt-1 text-sm text-app-muted">
              {mode === "login"
                ? "Escribe tu correo y contraseña para entrar a tu paquetería."
                : "Solo te tomará un minuto. Llena los datos de tu paquetería."}
            </p>
          </div>
          {mode === "register" && (
            <>
              <Field label="Nombre de la paquetería">
                <input
                  required
                  minLength={2}
                  className="input"
                  value={f.tenant_name}
                  onChange={set("tenant_name")}
                />
              </Field>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Zona">
                  <select className="input" value={f.zone} onChange={set("zone")}>
                    <option>La Paz</option>
                    <option>El Alto</option>
                  </select>
                </Field>
                <Field label="Tu celular" hint="Para el copiloto por WhatsApp">
                  <input
                    className="input"
                    inputMode="tel"
                    value={f.phone}
                    onChange={set("phone")}
                    placeholder="7xxxxxxx"
                  />
                </Field>
              </div>
              <Field label="Dirección">
                <input className="input" value={f.address} onChange={set("address")} />
              </Field>
              <Field label="Tu nombre">
                <input
                  required
                  minLength={2}
                  className="input"
                  value={f.name}
                  onChange={set("name")}
                />
              </Field>
            </>
          )}
          <Field label="Correo">
            <input
              required
              type="email"
              className="input"
              autoComplete="email"
              value={f.email}
              onChange={set("email")}
            />
          </Field>
          <Field label="Contraseña" hint={mode === "register" ? "Mínimo 8 caracteres" : undefined}>
            <div className="relative">
            <input
              required
              type={showPass ? "text" : "password"}
              minLength={mode === "register" ? 8 : 1}
              className="input"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={f.password}
              onChange={set("password")}
              style={{ paddingRight: "3.5rem" }}
            />
            <button
              type="button"
              onClick={() => setShowPass((v) => !v)}
              className="absolute inset-y-0 right-1 my-1 rounded-lg px-3 text-lg"
              aria-label={showPass ? "Ocultar contraseña" : "Mostrar contraseña"}
            >
              {showPass ? "🙈" : "👁️"}
            </button>
            </div>
          </Field>
          <ErrorNote error={error} />
          <button className="btn-accent w-full py-4 text-lg" disabled={busy}>
            {busy ? "Un momento…" : mode === "login" ? "Entrar a mi paquetería →" : "Crear mi cuenta →"}
          </button>
          <button
            type="button"
            className="w-full text-sm font-semibold text-cyan-600 underline-offset-4 hover:underline"
            onClick={() => {
              setMode(mode === "login" ? "register" : "login");
              setError(null);
            }}
          >
            {mode === "login" ? "¿Primera vez? Registra tu paquetería" : "Ya tengo cuenta"}
          </button>
        </form>
      </section>
    </div>
  );
}
