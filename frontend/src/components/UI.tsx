import React from "react";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";

export const PageHeader: React.FC<{
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
}> = ({ title, subtitle, actions }) => (
  <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-slate-200 pb-3.5 mb-4 sm:mb-6">
    <div className="min-w-0">
      <h1 className="text-lg sm:text-xl font-semibold tracking-tight text-navy-900 break-words">{title}</h1>
      {subtitle && <p className="text-xs sm:text-sm text-slate-500 mt-0.5 leading-relaxed">{subtitle}</p>}
    </div>
    {actions && <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 w-full sm:w-auto">{actions}</div>}
  </div>
);

export const Card: React.FC<{
  title?: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}> = ({ title, subtitle, actions, children, className = "" }) => (
  <div className={`bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden ${className}`}>
    {(title || actions) && (
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between px-4 sm:px-5 py-3 border-b border-slate-100">
        <div className="min-w-0">
          {title && <h2 className="text-sm font-semibold text-navy-900 break-words">{title}</h2>}
          {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    )}
    <div className="p-4 sm:p-5">{children}</div>
  </div>
);

export const KpiCard: React.FC<{
  label: string;
  value: string | number;
  sublabel?: string;
  icon?: React.ReactNode;
  accent?: "navy" | "gold" | "emerald" | "amber";
}> = ({ label, value, sublabel, icon }) => {
  return (
    <div className="bg-white border border-slate-200 rounded-lg p-3.5 sm:p-4 shadow-sm min-w-0">
      <div className="flex items-start justify-between gap-2">
        <p className="text-[11px] sm:text-xs font-medium uppercase tracking-wide text-slate-500 leading-tight">{label}</p>
        {icon && <div className="text-slate-400 shrink-0">{icon}</div>}
      </div>
      <div className="mt-1.5 text-lg sm:text-2xl font-semibold text-navy-900 tabular-nums truncate">{value}</div>
      {sublabel && <p className="mt-1 text-[11px] sm:text-xs text-slate-500 leading-snug">{sublabel}</p>}
    </div>
  );
};

export const StatusBadge: React.FC<{
  label: string;
  variant?: "neutral" | "success" | "warning" | "danger" | "gold" | "navy";
}> = ({ label, variant = "neutral" }) => {
  const styles = {
    neutral: "bg-slate-100 text-slate-700 border-slate-200",
    success: "bg-emerald-50 text-emerald-700 border-emerald-200",
    warning: "bg-amber-50 text-amber-800 border-amber-200",
    danger: "bg-rose-50 text-rose-700 border-rose-200",
    gold: "bg-gold-50 text-gold-700 border-gold-200",
    navy: "bg-navy-900 text-white border-navy-900",
  }[variant];
  return (
    <span className={`inline-flex items-center px-2 py-0.5 text-[11px] sm:text-xs font-medium rounded border whitespace-nowrap ${styles}`}>
      {label}
    </span>
  );
};

export const AlertBanner: React.FC<{
  type?: "info" | "warning" | "error" | "success";
  title: string;
  children?: React.ReactNode;
}> = ({ type = "info", title, children }) => {
  const map = {
    info: { box: "bg-slate-50 border-slate-300 text-slate-800", Icon: Info },
    warning: { box: "bg-amber-50 border-amber-300 text-amber-900", Icon: AlertCircle },
    error: { box: "bg-rose-50 border-rose-300 text-rose-900", Icon: AlertCircle },
    success: { box: "bg-emerald-50 border-emerald-300 text-emerald-900", Icon: CheckCircle2 },
  }[type];
  const Icon = map.Icon;
  return (
    <div className={`border rounded-lg p-3.5 sm:p-4 flex items-start gap-2.5 ${map.box}`}>
      <Icon className="w-4 h-4 mt-0.5 shrink-0" />
      <div className="text-xs sm:text-sm min-w-0">
        <div className="font-semibold leading-snug">{title}</div>
        {children && <div className="mt-1 text-xs opacity-90 leading-relaxed">{children}</div>}
      </div>
    </div>
  );
};

export const EmptyState: React.FC<{
  icon?: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}> = ({ icon, title, description, action }) => (
  <div className="border border-dashed border-slate-300 rounded-lg p-6 sm:p-8 text-center bg-slate-50/50">
    {icon && (
      <div className="mx-auto w-10 h-10 rounded-lg bg-slate-100 flex items-center justify-center text-slate-500 mb-3">
        {icon}
      </div>
    )}
    <h3 className="text-sm font-semibold text-navy-900">{title}</h3>
    <p className="text-xs text-slate-500 max-w-md mx-auto mt-1 leading-relaxed">{description}</p>
    {action && <div className="mt-4">{action}</div>}
  </div>
);

export const MobileModal: React.FC<{
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: React.ReactNode;
  maxWidth?: string;
}> = ({ title, subtitle, onClose, children, maxWidth = "max-w-lg" }) => (
  <div className="fixed inset-0 bg-navy-950/60 z-50 flex items-end sm:items-center justify-center p-0 sm:p-4">
    <div className={`bg-white w-full ${maxWidth} rounded-t-xl sm:rounded-lg border border-slate-200 shadow-xl max-h-[92vh] flex flex-col overflow-hidden`}>
      <div className="px-4 sm:px-5 py-3.5 border-b border-slate-200 bg-navy-900 text-white flex items-center justify-between gap-3 shrink-0">
        <div className="min-w-0">
          {subtitle && <div className="text-[11px] text-gold-400 font-mono truncate">{subtitle}</div>}
          <h3 className="text-sm sm:text-base font-semibold truncate">{title}</h3>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close modal"
          className="w-10 h-10 flex items-center justify-center rounded text-slate-300 hover:text-white hover:bg-navy-800 shrink-0"
        >
          <X className="w-5 h-5" />
        </button>
      </div>
      <div className="p-4 sm:p-6 overflow-y-auto flex-1">{children}</div>
    </div>
  </div>
);

export const ConfirmLogoutModal: React.FC<{
  open: boolean;
  isPending?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}> = ({ open, isPending = false, onCancel, onConfirm }) => {
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 bg-navy-950/60 z-50 flex items-center justify-center p-4"
      onClick={() => !isPending && onCancel()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-logout-title"
        onClick={(e) => e.stopPropagation()}
        className="bg-white w-full max-w-sm rounded-xl border border-slate-200 shadow-2xl overflow-hidden"
      >
        <div className="px-5 py-3.5 bg-navy-900 text-white border-b border-navy-800 flex items-center justify-between">
          <h3 id="confirm-logout-title" className="text-sm sm:text-base font-semibold">
            Confirm Logout
          </h3>
          <button
            type="button"
            disabled={isPending}
            onClick={onCancel}
            aria-label="Close confirmation dialog"
            className="w-8 h-8 flex items-center justify-center rounded text-slate-300 hover:text-white hover:bg-navy-800 disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="p-5 space-y-4">
          <p className="text-sm text-slate-600 leading-relaxed">
            Are you sure you want to log out of HNA Tracker?
          </p>
          <div className="grid grid-cols-2 gap-2.5">
            <button
              type="button"
              disabled={isPending}
              onClick={onCancel}
              className="min-h-[44px] px-4 py-2 text-sm font-medium rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={isPending}
              onClick={onConfirm}
              className="min-h-[44px] px-4 py-2 text-sm font-medium rounded-md bg-rose-700 hover:bg-rose-800 text-white disabled:opacity-50"
            >
              {isPending ? "Logging out..." : "Confirm Logout"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export function statusVariant(status: string): "neutral" | "success" | "warning" | "danger" | "gold" | "navy" {
  const s = status.toLowerCase();
  if (["confirmed", "attended", "matched", "approved", "active", "resolved", "manually_resolved"].includes(s)) return "success";
  if (["interested", "eligible_pending_policy", "policy_pending", "follow-up needed", "updated"].includes(s)) return "gold";
  if (["ambiguous", "needs_reconciliation", "pending", "pending_management_approval", "conflicting", "draft"].includes(s)) return "warning";
  if (["declined", "no-show", "rejected", "unmatched", "reversed", "cancelled", "ineligible_outside_dates", "ineligible_date"].includes(s)) return "danger";
  return "neutral";
}

export function formatINR(amount: number | string | null | undefined): string {
  if (amount === null || amount === undefined || amount === "") return "—";
  const num = typeof amount === "string" ? parseFloat(amount) : amount;
  if (Number.isNaN(num)) return "—";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(num);
}
