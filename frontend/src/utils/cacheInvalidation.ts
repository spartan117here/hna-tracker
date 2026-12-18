import type { QueryClient } from "@tanstack/react-query";

/**
 * Invalidate all interconnected operational & reporting caches so Dashboard KPIs,
 * tables, selectors, and downloadable reports refresh automatically after imports or mutations.
 */
export function invalidateHnaOperationalQueries(qc: QueryClient): void {
  const keys = [
    ["dashboard"],
    ["report"],
    ["events"],
    ["branches-settings"],
    ["branches-active"],
    ["branches-participating"],
    ["employees-settings"],
    ["employees-all"],
    ["customers"],
    ["customers-for-inv"],
    ["customers-for-purchases"],
    ["customers-for-recon"],
    ["invitations"],
    ["invitations-for-followup"],
    ["invitations-for-attendance"],
    ["attendance"],
    ["followups"],
    ["purchases"],
    ["purchases-reconciliation"],
    ["incentives"],
    ["incentive-policies"],
    ["sheets-sync-status"],
    ["sheets-sync-sources"],
    ["sheets-sync-runs"],
  ];
  for (const key of keys) {
    qc.invalidateQueries({ queryKey: key });
  }
}
