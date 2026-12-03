import { Suspense, lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "../components/Layout";
import { Loading } from "../components/ui";
import AgentPage from "../features/agent/AgentPage";
import { useAuth } from "../features/auth/AuthProvider";
import LoginPage from "../features/auth/LoginPage";
import PackageDetailPage from "../features/packages/PackageDetailPage";
import PackagesPage from "../features/packages/PackagesPage";
import SettingsPage from "../features/settings/SettingsPage";
import TeamPage from "../features/team/TeamPage";

// Carga diferida: gráficas, escáner y portales independientes RBAC.
const DashboardPage = lazy(() => import("../features/dashboard/DashboardPage"));
const ScannerPage = lazy(() => import("../features/scanner/ScannerPage"));
const PartnerOpsPage = lazy(() => import("../features/partnerOps/PartnerOpsPage"));
const SuperAdminPage = lazy(() => import("../features/superadmin/SuperAdminPage"));
const CourierPortalPage = lazy(() => import("../features/courierPortal/CourierPortalPage"));
const CourierApplyPage = lazy(() => import("../features/courierPortal/CourierApplyPage"));

function TenantRoutes() {
  const { user, loading } = useAuth();
  if (loading) return <Loading />;
  if (!user) return <LoginPage />;
  const owner = user.role === "owner";
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="packages" element={<PackagesPage />} />
        <Route path="packages/:id" element={<PackageDetailPage />} />
        <Route path="scanner" element={<ScannerPage />} />
        <Route path="agent" element={<AgentPage />} />
        <Route path="partner-ops" element={<PartnerOpsPage />} />
        {owner && <Route path="team" element={<TeamPage />} />}
        {owner && <Route path="settings" element={<SettingsPage />} />}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route path="/superadmin" element={<SuperAdminPage />} />
        <Route path="/courier" element={<CourierPortalPage />} />
        <Route path="/postular-repartidor" element={<CourierApplyPage />} />
        <Route path="/*" element={<TenantRoutes />} />
      </Routes>
    </Suspense>
  );
}
