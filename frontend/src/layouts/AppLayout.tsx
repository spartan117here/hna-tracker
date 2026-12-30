import React, { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Gem, LayoutDashboard, LogOut, RefreshCw, Users } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { LiveSyncWatcher, resetClientSyncEtag } from "../components/LiveSyncWatcher";
import { ConfirmLogoutModal } from "../components/UI";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";

interface NavItem {
  label: string;
  to: string;
  icon: React.ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  { label: "Dashboard", to: "/", icon: <LayoutDashboard className="w-5 h-5 md:w-4 md:h-4" /> },
  { label: "Customers", to: "/customers", icon: <Users className="w-5 h-5 md:w-4 md:h-4" /> },
];

const PULL_TRIGGER_THRESHOLD = 54;
const MAX_PULL_DISTANCE = 76;

export const AppLayout: React.FC = () => {
  const { logout } = useAuth();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const touchStartYRef = useRef<number | null>(null);
  const touchStartXRef = useRef<number | null>(null);
  const pullingActiveRef = useRef(false);
  const pullDistanceRef = useRef(0);
  const [pullDistance, setPullDistance] = useState(0);
  const [isRefreshingPull, setIsRefreshingPull] = useState(false);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const [isLoggingOut, setIsLoggingOut] = useState(false);

  useEffect(() => {
    if (!showLogoutConfirm) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !isLoggingOut) setShowLogoutConfirm(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showLogoutConfirm, isLoggingOut]);

  const executeLogout = async () => {
    setIsLoggingOut(true);
    try {
      await logout();
      setShowLogoutConfirm(false);
      navigate("/login");
    } finally {
      setIsLoggingOut(false);
    }
  };

  const handleTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    if (isRefreshingPull || showLogoutConfirm || e.touches.length !== 1) return;
    if (document.querySelector('[role="dialog"]')) return;
    const scrollTop = window.scrollY || document.documentElement.scrollTop || 0;
    if (scrollTop > 1) return;
    touchStartYRef.current = e.touches[0].clientY;
    touchStartXRef.current = e.touches[0].clientX;
    pullingActiveRef.current = false;
  };

  const handleTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    if (isRefreshingPull || showLogoutConfirm || touchStartYRef.current === null || touchStartXRef.current === null) {
      return;
    }
    const touch = e.touches[0];
    const dy = touch.clientY - touchStartYRef.current;
    const dx = Math.abs(touch.clientX - touchStartXRef.current);

    if (!pullingActiveRef.current) {
      if (dy > 16 && dy > dx * 1.4 && (window.scrollY || 0) <= 1) {
        pullingActiveRef.current = true;
      } else if (dx > 12 || dy < -6) {
        touchStartYRef.current = null;
        touchStartXRef.current = null;
        return;
      } else {
        return;
      }
    }

    if (dy <= 0) {
      pullingActiveRef.current = false;
      pullDistanceRef.current = 0;
      setPullDistance(0);
      return;
    }

    const nextPull = Math.min(MAX_PULL_DISTANCE, Math.round(dy * 0.45));
    pullDistanceRef.current = nextPull;
    setPullDistance(nextPull);
  };

  const handleTouchEnd = async () => {
    const reachedThreshold = pullingActiveRef.current && pullDistanceRef.current >= PULL_TRIGGER_THRESHOLD;
    touchStartYRef.current = null;
    touchStartXRef.current = null;
    pullingActiveRef.current = false;

    if (!reachedThreshold) {
      if (pullDistanceRef.current !== 0) {
        pullDistanceRef.current = 0;
        setPullDistance(0);
      }
      return;
    }

    setIsRefreshingPull(true);
    pullDistanceRef.current = 44;
    setPullDistance(44);
    try {
      resetClientSyncEtag(qc);
      invalidateHnaOperationalQueries(qc);
      await Promise.allSettled([
        qc.refetchQueries({ queryKey: ["sheets-live-revision"] }),
        qc.refetchQueries({ type: "active" }),
      ]);
    } finally {
      window.setTimeout(() => {
        pullDistanceRef.current = 0;
        setIsRefreshingPull(false);
        setPullDistance(0);
      }, 280);
    }
  };

  return (
    <div
      className="min-h-screen flex flex-col md:flex-row bg-slate-50"
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={handleTouchEnd}
      onTouchCancel={handleTouchEnd}
    >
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
            onClick={() => setShowLogoutConfirm(true)}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium text-slate-200 bg-navy-800 hover:bg-navy-700 hover:text-white rounded-md border border-navy-700 min-h-[40px]"
          >
            <LogOut className="w-3.5 h-3.5 text-gold-400" />
            Logout
          </button>
        </div>
      </aside>

      {/* Main Content Shell */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Clean Minimal Sticky Mobile Header */}
        <header className="md:hidden sticky top-0 z-30 min-h-[52px] py-2.5 bg-navy-900 text-white px-4 flex items-center justify-between border-b border-navy-800">
          <div className="text-base font-semibold tracking-tight leading-tight truncate">
            HNA Tracker
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <LiveSyncWatcher headless />
            <button
              type="button"
              onClick={() => setShowLogoutConfirm(true)}
              aria-label="Logout"
              className="w-9 h-9 flex items-center justify-center rounded-md text-slate-200 hover:bg-navy-800 shrink-0"
            >
              <LogOut className="w-4 h-4 text-gold-400" />
            </button>
          </div>
        </header>

        {/* Desktop Compact Top Bar (headless background live sync watcher) */}
        <header className="hidden md:flex bg-white border-b border-slate-200 px-6 py-2.5 items-center justify-between">
          <div className="text-xs font-medium text-navy-900">
            Pothys Swarna Mahal — Guest Tracker
          </div>
          <LiveSyncWatcher headless />
        </header>

        {/* Pull-to-Refresh Visual Indicator */}
        {(pullDistance > 0 || isRefreshingPull) && (
          <div
            aria-live="polite"
            style={{ height: `${pullDistance}px` }}
            className="flex items-center justify-center overflow-hidden bg-slate-50"
          >
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white border border-slate-200 shadow-sm text-xs font-medium text-navy-900">
              <RefreshCw
                className={`w-3.5 h-3.5 text-gold-600 ${isRefreshingPull ? "animate-spin" : ""}`}
              />
              <span>
                {isRefreshingPull
                  ? "Refreshing..."
                  : pullDistance >= PULL_TRIGGER_THRESHOLD
                  ? "Release to refresh"
                  : "Pull down to refresh"}
              </span>
            </div>
          </div>
        )}

        {/* Page Container */}
        <main className="flex-1 p-3.5 sm:p-5 md:p-6 pb-24 md:pb-6 max-w-[1280px] w-full mx-auto min-w-0">
          <Outlet />
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar */}
      <nav
        aria-label="Mobile Bottom Navigation"
        className="md:hidden fixed bottom-0 inset-x-0 z-30 bg-white border-t border-slate-200"
      >
        <div className="grid grid-cols-2 h-16">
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

      <ConfirmLogoutModal
        open={showLogoutConfirm}
        isPending={isLoggingOut}
        onCancel={() => setShowLogoutConfirm(false)}
        onConfirm={executeLogout}
      />
    </div>
  );
};
