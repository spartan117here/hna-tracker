import type { QueryClient } from "@tanstack/react-query";

/**
 * Invalidate operational and reporting caches so Dashboard KPIs, customer lists,
 * event settings, and employee lists stay in sync after edits or Google Sheets updates.
 */
export function invalidateHnaOperationalQueries(qc: QueryClient): void {
  const keys = [
    ["dashboard"],
    ["sheets-snapshot"],
    ["sheets-section-b"],
    ["dashboard-invitations"],
    ["report"],
    ["events"],
    ["branches-settings"],
    ["employees-settings"],
    ["employees-all"],
    ["customers"],
  ];
  for (const key of keys) {
    qc.invalidateQueries({ queryKey: key });
  }
}
