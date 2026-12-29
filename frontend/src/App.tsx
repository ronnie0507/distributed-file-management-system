import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { PointerLight } from "./components/PointerLight";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider } from "./context/AuthContext";
import { ToastProvider } from "./context/ToastContext";
import { UploadProvider } from "./context/UploadContext";
import { LandingPage } from "./pages/LandingPage";
import { LoginPage } from "./pages/LoginPage";
import { AdminConsolePage } from "./pages/admin/AdminConsolePage";
import { ActivityHistoryPage } from "./pages/app/ActivityHistoryPage";
import { MyFilesPage } from "./pages/app/MyFilesPage";
import { OverviewPage } from "./pages/app/OverviewPage";
import { RecentFilesPage } from "./pages/app/RecentFilesPage";
import { SettingsPage } from "./pages/app/SettingsPage";
import { SharedWithMePage } from "./pages/app/SharedWithMePage";
import { StarredPage } from "./pages/app/StarredPage";
import { StorageAnalyticsPage } from "./pages/app/StorageAnalyticsPage";
import { TrashPage } from "./pages/app/TrashPage";
import { UploadCenterPage } from "./pages/app/UploadCenterPage";

export function App() {
  return (
    <ToastProvider>
      <AuthProvider>
        <UploadProvider>
          <BrowserRouter>
            <Routes>
              <Route path="/" element={<LandingPage />} />
              <Route path="/login" element={<LoginPage />} />
              <Route
                path="/app"
                element={
                  <ProtectedRoute>
                    <OverviewPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/files"
                element={
                  <ProtectedRoute>
                    <MyFilesPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/recent"
                element={
                  <ProtectedRoute>
                    <RecentFilesPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/starred"
                element={
                  <ProtectedRoute>
                    <StarredPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/shared"
                element={
                  <ProtectedRoute>
                    <SharedWithMePage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/uploads"
                element={
                  <ProtectedRoute>
                    <UploadCenterPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/trash"
                element={
                  <ProtectedRoute>
                    <TrashPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/analytics"
                element={
                  <ProtectedRoute>
                    <StorageAnalyticsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/activity"
                element={
                  <ProtectedRoute>
                    <ActivityHistoryPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/app/settings"
                element={
                  <ProtectedRoute>
                    <SettingsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/admin"
                element={
                  <ProtectedRoute requireAdmin>
                    <AdminConsolePage />
                  </ProtectedRoute>
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
            <PointerLight />
          </BrowserRouter>
        </UploadProvider>
      </AuthProvider>
    </ToastProvider>
  );
}

export default App;
