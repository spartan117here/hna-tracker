import React from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { Gem, LayoutDashboard, LogOut, Settings, Users } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { LiveSyncWatcher } from "../components/LiveSyncWatcher";

interface NavItem {
  label: string;
  to: string;
  icon: React.ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  { label: "Dashboard", to: "/", icon: <LayoutDashboard className="w-5 h-5 md:w-4 md:h-4" /> },
  { label: "Customers", to: "/customers", icon: <Users className="w-5 h-5 md:w-4 md:h-4" /> },
  { label: "Settings", to: "/settings", icon: <Settings className="w-5 h-5 md:w-4 md:h-4" /> },
];

export const AppLayout: React.FC = () => {
  const { logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  return (
    <div className="min-h-screen flex flex-col md:flex-row bg-slate-50 overflow-x-hidden">
      {/* Desktop Sidebar */}
      <aside className="hidden md:flex md:w-56 bg-navy-900 text-slate-200 flex-col shrink-0 border-r border-navy-800">
        <div className="px-4 py-4 border-b border-navy-800 flex items-center gap-3">
          <div className="w-9 h-9 rounded bg-navy-800 border border-gold-500/40 flex items-center justify-center text-gold-400 shrink-0">
            <Gem className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-semibold text-white tracking-tight truncate">Pothys Swarna Mahal</div>
            <div className="text-[11px] text-gold-400 uppercase tracking-widest">HNA Tracker</div>
          </div>
        </div>

        <nav aria-label="Main Navigation" className="flex-1 px-3 py-4 space-y-1">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 px-3 py-2.5 rounded-md text-sm font-medium ${
                  isActive
                    ? "bg-navy-800 text-white border-l-2 border-gold-400"
                    : "text-slate-300 hover:bg-navy-800/60 hover:text-white"
                }`
              }
            >
              <span className="text-gold-400/90 shrink-0">{item.icon}</span>
              <span className="truncate">{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="p-3.5 border-t border-navy-800 bg-navy-950/40">
          <button
            type="button"
            onClick={handleLogout}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium text-slate-200 bg-navy-800 hover:bg-navy-700 hover:text-white rounded-md border border-navy-700 min-h-[40px]"
          >
            <LogOut className="w-3.5 h-3.5 text-gold-400" />
            Logout
          </button>
        </div>
      </aside>

      {/* Main Content Shell */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Sticky Mobile Top Header */}
        <header className="md:hidden sticky top-0 z-30 h-14 bg-navy-900 text-white px-3.5 flex items-center justify-between border-b border-navy-800">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded bg-navy-800 border border-gold-500/40 flex items-center justify-center text-gold-400 shrink-0">
              <Gem className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <div className="text-sm font-semibold tracking-tight leading-tight truncate">HNA Tracker</div>
              <div className="text-[10px] text-gold-400 uppercase tracking-wider truncate">Pothys Swarna Mahal</div>
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <LiveSyncWatcher compact />
            <button
              type="button"
              onClick={handleLogout}
              aria-label="Logout"
              className="w-9 h-9 flex items-center justify-center rounded-md text-slate-200 hover:bg-navy-800 shrink-0"
            >
              <LogOut className="w-4 h-4 text-gold-400" />
            </button>
          </div>
        </header>

        {/* Desktop Compact Top Bar */}
        <header className="hidden md:flex bg-white border-b border-slate-200 px-6 py-2.5 items-center justify-between">
          <div className="text-xs font-medium text-navy-900">
            Pothys Swarna Mahal — Guest Tracker
          </div>
          <LiveSyncWatcher />
        </header>

        {/* Page Container */}
        <main className="flex-1 p-3.5 sm:p-5 md:p-6 pb-safe md:pb-6 max-w-[1280px] w-full mx-auto min-w-0">
          <Outlet />
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar */}
      <nav
        aria-label="Mobile Bottom Navigation"
        className="md:hidden fixed bottom-0 inset-x-0 z-30 bg-white border-t border-slate-200"
      >
        <div className="grid grid-cols-3 h-16">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `flex flex-col items-center justify-center gap-1 px-2 text-xs font-medium ${
                  isActive ? "text-navy-900 border-t-2 border-gold-500 bg-gold-50/40" : "text-slate-500 hover:text-navy-900"
                }`
              }
            >
              {item.icon}
              <span>{item.label}</span>
            </NavLink>
          ))}
        </div>
      </nav>
    </div>
  );
};
