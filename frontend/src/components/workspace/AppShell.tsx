import { useState, type ReactNode } from "react";
import {
  Activity,
  BarChart3,
  Clock,
  FolderOpen,
  HardDrive,
  Home,
  Layers,
  LogOut,
  Menu,
  Pause, Play, ArrowUpRight,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Shield,
  Star,
  Trash2,
  UploadCloud,
  Users,
  X,
} from "lucide-react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { useUploads } from "../../context/UploadContext";

import { WorkspaceArt } from "./WorkspaceArt";
import "./workspace.css";

interface NavItem {
  to: string;
  label: string;
  icon: typeof Home;
  end?: boolean;
  badge?: number;
}

interface NavGroup {
  title: string;
  items: NavItem[];
}

export function AppShell({
  title,
  subtitle,
  actions,
  children,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const { user, signOut } = useAuth();
  const { tasks } = useUploads();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [collapsed, setCollapsed] = useState(() => sessionStorage.getItem("dfms-rail") === "compact");
  const [paused, setPaused] = useState(() => sessionStorage.getItem("dfms-motion") === "paused");
  const [mobileOpen, setMobileOpen] = useState(false);

  const activeUploads = tasks.filter((t) => t.status === "uploading").length;

  const groups: NavGroup[] = [
    {
      title: "WORKSPACE",
      items: [
        { to: "/app", label: "Overview", icon: Home, end: true },
        { to: "/app/files", label: "My Files", icon: FolderOpen },
        { to: "/app/recent", label: "Recent Files", icon: Clock },
        { to: "/app/starred", label: "Starred", icon: Star },
        { to: "/app/shared", label: "Shared With Me", icon: Users },
      ],
    },
    {
      title: "FILE OPERATIONS",
      items: [
        {
          to: "/app/uploads",
          label: "Uploads",
          icon: UploadCloud,
          badge: activeUploads > 0 ? activeUploads : undefined,
        },
        { to: "/app/trash", label: "Trash", icon: Trash2 },
      ],
    },
    {
      title: "INSIGHTS",
      items: [
        { to: "/app/analytics", label: "Storage Analytics", icon: BarChart3 },
        { to: "/app/activity", label: "Activity History", icon: Activity },
      ],
    },
    {
      title: "ACCOUNT",
      items: [{ to: "/app/settings", label: "Profile & Settings", icon: Settings }],
    },
  ];

  if (user?.role === "admin") {
    groups.push({
      title: "ADMINISTRATION",
      items: [{ to: "/admin", label: "Admin Console", icon: Shield, end: true }],
    });
  }

  const destinations = groups.flatMap(group => group.items);
  const current = destinations.findIndex(item => item.to === pathname);
  const overview = pathname === "/app";
  const active = destinations[current];

  const handleSignOut = async () => {
    await signOut();
    navigate("/login", { replace: true });
  };

  const renderNav = (isMobile = false) => (
    <div className="dfms-sidebar flex h-full flex-col justify-between bg-white text-slate-700">
      <div>
        {/* Brand */}
        <div className="flex h-16 items-center justify-between border-b border-slate-200/80 px-4">
          <Link to="/app" className="flex items-center gap-2.5 overflow-hidden">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
              <Layers className="h-4 w-4" />
            </div>
            {(!collapsed || isMobile) && (
              <div className="truncate">
                <span className="text-sm font-bold tracking-wider text-slate-900">
                  DFMS
                </span>
                <p className="text-[10px] font-medium text-slate-400">
                  Distributed Storage
                </p>
              </div>
            )}
          </Link>
          {!isMobile ? (
            <button
              type="button"
              onClick={() => {
                sessionStorage.setItem("dfms-rail", collapsed ? "full" : "compact");
                setCollapsed(!collapsed);
              }}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="hidden rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600 lg:inline-flex"
            >
              {collapsed ? (
                <PanelLeftOpen className="h-4 w-4" />
              ) : (
                <PanelLeftClose className="h-4 w-4" />
              )}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              aria-label="Close navigation"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Navigation Groups */}
        <nav aria-label="Workspace navigation" className="space-y-5 px-3 py-4">
          {groups.map((group) => (
            <div key={group.title}>
              {(!collapsed || isMobile) && (
                <p className="mb-1.5 px-2.5 text-[10px] font-semibold tracking-wider text-slate-400">
                  {group.title}
                </p>
              )}
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  return (
                    <NavLink
                      key={item.to}
                      to={item.to}
                      end={item.end}
                      onClick={() => setMobileOpen(false)}
                      title={collapsed && !isMobile ? item.label : undefined}
                      className={({ isActive }) =>
                        `flex items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium transition-colors ${
                          isActive
                            ? "bg-indigo-50 text-indigo-700"
                            : "text-slate-600 hover:bg-slate-100/80 hover:text-slate-900"
                        }`
                      }
                    >
                      <span className="flex items-center gap-2.5 truncate">
                        <Icon className="h-4 w-4 shrink-0" />
                        {(!collapsed || isMobile) && (
                          <span className="truncate">{item.label}</span>
                        )}
                      </span>
                      {item.badge != null && (!collapsed || isMobile) && (
                        <span className="rounded-full bg-indigo-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                          {item.badge}
                        </span>
                      )}
                    </NavLink>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>
      </div>

      {/* Bottom User Card */}
      <div className="border-t border-slate-200/80 p-3">
        <div
          className={`flex items-center ${
            collapsed && !isMobile ? "justify-center" : "justify-between gap-2"
          } rounded-xl bg-slate-50 p-2.5`}
        >
          {(!collapsed || isMobile) && (
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold text-slate-900">
                {user?.username}
              </p>
              <p className="truncate text-[11px] text-slate-500">{user?.email}</p>
            </div>
          )}
          <button
            type="button"
            onClick={handleSignOut}
            title="Sign Out"
            aria-label="Sign Out"
            className="rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-slate-200/70 hover:text-slate-900"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div data-paused={paused} data-page={pathname} className="dfms-workspace flex min-h-screen bg-slate-50 text-slate-900">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden shrink-0 border-r border-slate-200/80 bg-white transition-all duration-200 lg:block ${
          collapsed ? "w-[92px]" : "w-64"
        }`}
      >
        <div className="sticky top-0 h-screen overflow-y-auto">{renderNav(false)}</div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/40 backdrop-blur-xs"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-10 h-full w-64 overflow-y-auto shadow-xl">{renderNav(true)}</div>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-slate-200/80 bg-white/90 px-4 backdrop-blur-md sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            <span className="workspace-crumb">{active?.label ?? title}</span>
          </div>
          <div className="workspace-actions flex items-center gap-2.5">
            <button
              type="button"
              className="motion-toggle"
              aria-label={paused ? "Resume decorative motion" : "Pause decorative motion"}
              title={paused ? "Resume animation" : "Pause animation"}
              onClick={() => {
                sessionStorage.setItem("dfms-motion", paused ? "running" : "paused");
                setPaused(!paused);
              }}
            >
              {paused ? <Play size={15} /> : <Pause size={15} />}
            </button>
            {actions}
            <Link
              to="/app/uploads"
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-indigo-700"
            >
              <UploadCloud className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">Upload</span>
            </Link>
            <span className="hidden items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-600 md:inline-flex">
              <HardDrive className="h-3 w-3 text-teal-600" />
              {user?.role}
            </span>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6 lg:p-8">
          <section className="workspace-banner" aria-labelledby="page-title">
            <WorkspaceArt icon={active?.icon ?? Layers} index={current} paused={paused} />
            <div className="workspace-copy">
              <p className="workspace-eyebrow">
                {overview ? "Workspace overview" : groups.find(group => group.items.some(item => item.to === pathname))?.title}
              </p>
              <h1 id="page-title">{overview ? <>Welcome back, <em>{user?.username}</em></> : title}</h1>
              {subtitle && <p>{subtitle}</p>}
              {overview && (
                <Link to="/app/files">Browse files <ArrowUpRight size={16} /></Link>
              )}
            </div>
          </section>
          {children}
        </main>
      </div>
    </div>
  );
}
