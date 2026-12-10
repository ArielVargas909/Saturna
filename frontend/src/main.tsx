import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { HashRouter } from "react-router-dom";
import App from "./app/App";
import { AuthProvider } from "./features/auth/AuthProvider";
import "./styles/index.css";

// Enlaces cortos sin "#" que manda el bot por WhatsApp (/r/repartidor/, /r/portal/?tel=...).
// Si un service worker antiguo sirvió esta app en esa ruta, redirigimos aquí mismo a la ruta con "#".
const SHORT_LINKS: Record<string, string> = { repartidor: "/postular-repartidor", portal: "/courier" };
const shortMatch = window.location.pathname.match(/\/r\/(repartidor|portal)\/?$/);
if (shortMatch) {
  const basePath = window.location.pathname.slice(0, shortMatch.index) + "/";
  window.location.replace(`${basePath}#${SHORT_LINKS[shortMatch[1]]}${window.location.search}`);
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 5000 } },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <HashRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </HashRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
