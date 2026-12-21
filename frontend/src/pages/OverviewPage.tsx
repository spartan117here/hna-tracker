import React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, CheckCircle2, Clock, RefreshCw, Users } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { DashboardResponse, WorksheetSectionACellValue, WorksheetSnapshot } from "../types/api";
import { AlertBanner, Card, KpiCard, PageHeader, StatusBadge, statusVariant } from "../components/UI";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { OFFICIAL_SOURCES, OFFICIAL_SOURCE_TARGETS } from "../utils/sources";

interface InvitationReportRow {
  cust_id?: string | null;
  customer_name: string;
  source: string;
  invitation_status: string;
  gold_weight: number;
  diamond_cts: number;
  silver_weight: number;
  attendance?: string;
}

interface DaySessionSummary {
  attended: number;
  noShow: number;
  notApplicable: number;
  morning: number;
  afternoon: number;
  evening: number;
}

const emptyDaySummary = (): DaySessionSummary => ({
  attended: 0,
  noShow: 0,
  notApplicable: 0,
  morning: 0,
  afternoon: 0,
  evening: 0,
});

function parseAttendanceSummaries(
  rows: InvitationReportRow[],
  d1: string,
  d2: string
): { feb6: DaySessionSummary; feb7: DaySessionSummary } {
  const feb6 = emptyDaySummary();
  const feb7 = emptyDaySummary();

  for (const row of rows) {
    const raw = (row.attendance || "").trim();
    if (!raw) continue;
    for (const part of raw.split(",")) {
      const m = part.trim().match(/^(\d{4}-\d{2}-\d{2}):\s*([^(]+?)\s*\(([^)]+)\)$/);
      if (!m) continue;
      const [, evDate, attStatusRaw, slotRaw] = m;
      const target =
        evDate === d1 || evDate.endsWith("-02-06")
          ? feb6
          : evDate === d2 || evDate.endsWith("-02-07")
          ? feb7
          : null;
      if (!target) continue;

      const att = attStatusRaw.trim().toLowerCase();
      if (att === "attended") target.attended += 1;
      else if (att === "no-show") target.noShow += 1;
      else if (att === "not applicable") target.notApplicable += 1;

      const slot = slotRaw.trim().toLowerCase();
      if (slot === "morning" || slot === "m") target.morning += 1;
      else if (slot === "afternoon" || slot === "a") target.afternoon += 1;
      else if (slot === "evening" || slot === "e") target.evening += 1;
    }
  }
  return { feb6, feb7 };
}

interface SourceDisplayRow {
  row_number?: number;
  source: string;
  invite_target: number | string | null;
  personal_invitations: number | string | null;
  confirmed: number | string | null;
  gold_weight: number | string | null;
  diamond_cts: number | string | null;
  cells?: Record<string, WorksheetSectionACellValue>;
}

function fmtSheetMetric(val: number | string | null | undefined, digits = 0, unit = ""): string {
  if (val === null || val === undefined || val === "") return "—";
  if (typeof val === "string" && val.trim().startsWith("#")) return val.trim();
  const num = Number(val);
  if (!Number.isFinite(num)) return "—";
  const formatted = digits > 0 ? num.toFixed(digits) : String(num);
  return unit ? `${formatted} ${unit}` : formatted;
}

function sumNullableColumn(rows: SourceDisplayRow[], key: keyof SourceDisplayRow): number | null {
  const numericVals = rows
    .map((r) => r[key])
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (numericVals.length === 0) return null;
  return numericVals.reduce((acc, v) => acc + v, 0);
}

function renderSheetCell(
  val: number | string | null | undefined,
  cell: WorksheetSectionACellValue | undefined,
  digits = 0,
  unit = ""
): React.ReactNode {
  const text = fmtSheetMetric(val, digits, unit);
  const formula = cell?.formula;
  if (!formula) return text;
  return (
    <span title={`Google Sheet ${cell?.coordinate || ""} formula: ${formula}`} className="inline-flex items-center gap-1 justify-end">
      <span>{text}</span>
      <span className="text-[9px] px-1 py-0.2 rounded bg-navy-100 text-navy-700 font-mono">fx</span>
    </span>
  );
}

export const OverviewPage: React.FC = () => {
  const qc = useQueryClient();

  const dashboardQuery = useQuery({
    queryKey: ["dashboard"],
    queryFn: async () => (await apiClient.get<DashboardResponse>("/reports/dashboard")).data,
  });

  const snapshotQuery = useQuery({
    queryKey: ["sheets-snapshot"],
    queryFn: async () => (await apiClient.get<WorksheetSnapshot>("/sheets-sync/snapshot")).data,
  });

  const invitationsReportQuery = useQuery({
    queryKey: ["dashboard-invitations"],
    queryFn: async () =>
      (
        await apiClient.get<{ report_type: string; count: number; rows: InvitationReportRow[] }>(
          "/reports/invitations"
        )
      ).data,
  });

  const data = dashboardQuery.data;
  const kpis = data?.kpis;
  const activeCustomers = kpis ? kpis.total_customers ?? kpis.total_invited : 0;

  const rawSnapshot = snapshotQuery.data;
  const snapshot =
    rawSnapshot && typeof rawSnapshot === "object" && !Array.isArray(rawSnapshot) && rawSnapshot.has_snapshot
      ? rawSnapshot
      : null;

  const d1 = data?.event?.start_date || "2027-02-06";
  const d2 = data?.event?.end_date || "2027-02-07";

  const reportRows = Array.isArray(invitationsReportQuery.data?.rows)
    ? invitationsReportQuery.data.rows
    : [];

  // Exact invitation status breakdown from active DB records
  const statusCounts = new Map<string, number>();
  for (const r of reportRows) {
    const st = r.invitation_status || "No response";
    statusCounts.set(st, (statusCounts.get(st) || 0) + 1);
  }
  const hasDetailedStatuses = reportRows.length > 0;
  const orderedStatusKeys = [
    "No response",
    "Confirmed",
    "Interested",
    "Follow-up needed",
    "Declined",
    ...Array.from(statusCounts.keys()).filter(
      (k) => !["No response", "Confirmed", "Interested", "Follow-up needed", "Declined"].includes(k)
    ),
  ].filter((k) => k === "No response" || k === "Confirmed" || (statusCounts.get(k) || 0) > 0);

  const sessionSummaries = parseAttendanceSummaries(reportRows, d1, d2);

  const hasSnapshotSectionA = Boolean(snapshot?.section_a_present && (snapshot.section_a_rows?.length ?? 0) > 0);
  const hasDashboardSectionA = Boolean(data?.section_a_source && (data?.source_progress?.length ?? 0) > 0);
  const usingLiveSectionASnapshot = hasSnapshotSectionA || hasDashboardSectionA;

  let orderedRows: SourceDisplayRow[];
  let totalRow: SourceDisplayRow;

  if (hasSnapshotSectionA && snapshot) {
    orderedRows = snapshot.section_a_rows.map((r) => ({
      row_number: r.row_number,
      source: r.source,
      invite_target: r.invite_target ?? null,
      personal_invitations: r.personal_invitation ?? null,
      confirmed: r.confirmed_customers ?? null,
      gold_weight: r.gold_weight ?? null,
      diamond_cts: r.diamond_cts ?? null,
      cells: r.cells,
    }));
    const t = snapshot.section_a_totals;
    totalRow = t
      ? {
          row_number: t.row_number,
          source: t.source || "TOTAL",
          invite_target: t.invite_target ?? null,
          personal_invitations: t.personal_invitation ?? null,
          confirmed: t.confirmed_customers ?? null,
          gold_weight: t.gold_weight ?? null,
          diamond_cts: t.diamond_cts ?? null,
          cells: t.cells,
        }
      : {
          source: "TOTAL",
          invite_target: sumNullableColumn(orderedRows, "invite_target"),
          personal_invitations: sumNullableColumn(orderedRows, "personal_invitations"),
          confirmed: sumNullableColumn(orderedRows, "confirmed"),
          gold_weight: sumNullableColumn(orderedRows, "gold_weight"),
          diamond_cts: sumNullableColumn(orderedRows, "diamond_cts"),
        };
  } else if (hasDashboardSectionA && data) {
    orderedRows = data.source_progress.map((r) => ({
      row_number: r.row_number,
      source: r.source,
      invite_target: r.invite_target ?? null,
      personal_invitations: r.personal_invitations ?? null,
      confirmed: r.confirmed ?? null,
      gold_weight: r.gold_weight ?? null,
      diamond_cts: r.diamond_cts ?? null,
      cells: r.cells,
    }));
    const t = data.source_totals;
    totalRow = t
      ? {
          row_number: t.row_number,
          source: t.source || "TOTAL",
          invite_target: t.invite_target ?? null,
          personal_invitations: t.personal_invitations ?? null,
          confirmed: t.confirmed ?? null,
          gold_weight: t.gold_weight ?? null,
          diamond_cts: t.diamond_cts ?? null,
          cells: t.cells,
        }
      : {
          source: "TOTAL",
          invite_target: sumNullableColumn(orderedRows, "invite_target"),
          personal_invitations: sumNullableColumn(orderedRows, "personal_invitations"),
          confirmed: sumNullableColumn(orderedRows, "confirmed"),
          gold_weight: sumNullableColumn(orderedRows, "gold_weight"),
          diamond_cts: sumNullableColumn(orderedRows, "diamond_cts"),
        };
  } else {
    const bySourceMap = new Map((data?.source_progress || []).map((row) => [row.source, row]));
    orderedRows = OFFICIAL_SOURCES.map((src) => {
      const found = bySourceMap.get(src);
      return (
        found || {
          source: src,
          invite_target: OFFICIAL_SOURCE_TARGETS[src] ?? 0,
          personal_invitations: 0,
          confirmed: 0,
          gold_weight: 0,
          diamond_cts: 0,
        }
      );
    });
    for (const row of data?.source_progress || []) {
      if (!OFFICIAL_SOURCES.includes(row.source as (typeof OFFICIAL_SOURCES)[number])) {
        orderedRows.push(row);
      }
    }
    totalRow = {
      source: "TOTAL",
      invite_target: sumNullableColumn(orderedRows, "invite_target") ?? 0,
      personal_invitations: sumNullableColumn(orderedRows, "personal_invitations") ?? 0,
      confirmed: sumNullableColumn(orderedRows, "confirmed") ?? 0,
      gold_weight: sumNullableColumn(orderedRows, "gold_weight") ?? 0,
      diamond_cts: sumNullableColumn(orderedRows, "diamond_cts") ?? 0,
    };
  }

  const effectiveSnapshotRev = snapshot?.revision_number || data?.worksheet_snapshot?.revision_number || 0;
  const effectiveWorksheetName = snapshot?.worksheet_name || data?.worksheet_snapshot?.worksheet_name || "Guest Tracker";
  const effectiveUsedRange = snapshot?.used_range || data?.worksheet_snapshot?.used_range;
  const snapshotSyncError = snapshot?.last_error_message || data?.worksheet_snapshot?.last_error_message || null;

  const handleRefresh = () => {
    invalidateHnaOperationalQueries(qc);
    dashboardQuery.refetch();
    snapshotQuery.refetch();
    invitationsReportQuery.refetch();
  };

  const isFetchingAny = dashboardQuery.isFetching || snapshotQuery.isFetching || invitationsReportQuery.isFetching;

  return (
    <div>
      <PageHeader
        title="Dashboard"
        subtitle={
          data?.event
            ? `${data.event.event_name} · ${
                data.event.is_year_confirmed && data.event.event_year ? data.event.event_year : "Feb 6 & Feb 7"
              }`
            : "HNA Guest Tracker Overview"
        }
        actions={
          <button
            type="button"
            onClick={handleRefresh}
            className="w-full sm:w-auto min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50 inline-flex items-center justify-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isFetchingAny ? "animate-spin" : ""}`} />
            Refresh
          </button>
        }
      />

      {dashboardQuery.isError && (
        <div className="mb-4">
          <AlertBanner type="error" title="Could Not Load Dashboard Metrics">
            {extractErrorMessage(dashboardQuery.error)}
          </AlertBanner>
        </div>
      )}

      {dashboardQuery.isLoading ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-5">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="h-24 bg-white border border-slate-200 rounded-lg animate-pulse" />
          ))}
        </div>
      ) : kpis ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 mb-5">
          <KpiCard
            label="Active Customers"
            value={activeCustomers}
            sublabel={
              usingLiveSectionASnapshot
                ? `Target: ${fmtSheetMetric(kpis.total_target)} · Sheet Invited: ${fmtSheetMetric(kpis.personal_invitations)}`
                : `Event target: ${fmtSheetMetric(kpis.total_target)}`
            }
            icon={<Users className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label="Confirmed"
            value={fmtSheetMetric(kpis.confirmed_customers)}
            sublabel={
              kpis.confirmed_customers !== null && (kpis.personal_invitations || kpis.total_invited)
                ? `${Math.round(
                    (Number(kpis.confirmed_customers) /
                      Number(usingLiveSectionASnapshot ? kpis.personal_invitations || kpis.total_invited : kpis.total_invited)) *
                      100
                  )}% of ${usingLiveSectionASnapshot ? kpis.personal_invitations || kpis.total_invited : kpis.total_invited} invited`
                : "Confirmed guests"
            }
            icon={<CheckCircle2 className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="emerald"
          />
          <KpiCard
            label="No Response / Pending"
            value={kpis.pending_responses}
            sublabel="Awaiting confirmation"
            icon={<Clock className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="amber"
          />
          <KpiCard
            label="Feb 6 & 7 Attended"
            value={kpis.attendance_total_unique}
            sublabel={`Feb 6: ${kpis.day1_attended} · Feb 7: ${kpis.day2_attended}`}
            icon={<CalendarDays className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="gold"
          />
        </div>
      ) : null}

      {/* Invitation Status & Event Session Distribution */}
      {kpis && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-5">
          <Card title="Invitation Status Breakdown" subtitle="Live status from database records">
            {hasDetailedStatuses ? (
              <div className="space-y-2.5">
                {orderedStatusKeys.map((status) => {
                  const count = statusCounts.get(status) || 0;
                  const pct = reportRows.length > 0 ? Math.round((count / reportRows.length) * 100) : 0;
                  return (
                    <div key={status} className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <StatusBadge label={status} variant={statusVariant(status)} />
                        <span className="font-semibold text-navy-900 tabular-nums">
                          {count} <span className="text-slate-400 font-normal">({pct}%)</span>
                        </span>
                      </div>
                      <div className="h-1.5 w-full bg-slate-100 rounded-full overflow-hidden">
                        <div
                          className="h-full bg-navy-900 rounded-full"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="space-y-2 text-xs">
                <div className="flex items-center justify-between p-2.5 bg-slate-50 rounded border border-slate-200">
                  <StatusBadge label="Confirmed" variant="success" />
                  <span className="font-semibold text-navy-900 tabular-nums">{kpis.confirmed_customers}</span>
                </div>
                <div className="flex items-center justify-between p-2.5 bg-slate-50 rounded border border-slate-200">
                  <StatusBadge label="Pending / No response" variant="warning" />
                  <span className="font-semibold text-navy-900 tabular-nums">{kpis.pending_responses}</span>
                </div>
              </div>
            )}
          </Card>

          <Card
            title="Feb 6 & Feb 7 Sessions"
            subtitle="Event day attendance & Morning / Afternoon / Evening (M/A/E) split"
          >
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              {[
                {
                  label: "Feb 6th (Day 1)",
                  attendedTotal: hasDetailedStatuses ? sessionSummaries.feb6.attended : kpis.day1_attended,
                  summary: sessionSummaries.feb6,
                },
                {
                  label: "Feb 7th (Day 2)",
                  attendedTotal: hasDetailedStatuses ? sessionSummaries.feb7.attended : kpis.day2_attended,
                  summary: sessionSummaries.feb7,
                },
              ].map((day) => (
                <div key={day.label} className="p-3 border border-slate-200 rounded-md bg-slate-50/70 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-navy-900">{day.label}</span>
                    <StatusBadge label={`${day.attendedTotal} Attended`} variant="gold" />
                  </div>
                  <div className="grid grid-cols-3 gap-1.5 text-center pt-1">
                    <div className="bg-white border border-slate-200 rounded py-1.5 px-1">
                      <div className="text-[10px] text-slate-400 uppercase">Morning</div>
                      <div className="font-semibold text-navy-900 tabular-nums">{day.summary.morning}</div>
                    </div>
                    <div className="bg-white border border-slate-200 rounded py-1.5 px-1">
                      <div className="text-[10px] text-slate-400 uppercase">Afternoon</div>
                      <div className="font-semibold text-navy-900 tabular-nums">{day.summary.afternoon}</div>
                    </div>
                    <div className="bg-white border border-slate-200 rounded py-1.5 px-1">
                      <div className="text-[10px] text-slate-400 uppercase">Evening</div>
                      <div className="font-semibold text-navy-900 tabular-nums">{day.summary.evening}</div>
                    </div>
                  </div>
                  {(day.summary.noShow > 0 || day.summary.notApplicable > 0) && (
                    <div className="text-[11px] text-slate-500">
                      No-show: {day.summary.noShow} · N/A: {day.summary.notApplicable}
                    </div>
                  )}
                </div>
              ))}
            </div>
              <div className="mt-3 pt-2.5 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
              <span>Total Interest Declared</span>
              <span className="font-semibold text-navy-900 tabular-nums">
                Gold: {fmtSheetMetric(kpis.gold_weight, 2, "g")} · Diamond: {fmtSheetMetric(kpis.diamond_cts, 2, "cts")} · Silver:{" "}
                {fmtSheetMetric(kpis.silver_weight, 2, "g")}
              </span>
            </div>
          </Card>
        </div>
      )}

      {/* Permanent Invite Progress by Source Table */}
      <Card
        title="Invite Progress by Source"
        subtitle={
          usingLiveSectionASnapshot
            ? `Live Section A snapshot from ${effectiveWorksheetName}${effectiveSnapshotRev > 0 ? ` · Revision #${effectiveSnapshotRev}` : ""}${effectiveUsedRange ? ` (${effectiveUsedRange})` : ""}`
            : "Live counts from Guest Tracker across all 13 sources"
        }
        actions={<span className="text-[11px] font-medium text-gold-700 sm:hidden">Swipe table →</span>}
        className="mb-5"
      >
        {snapshotSyncError && (
          <div className="mb-3">
            <AlertBanner type="warning" title="Latest Background Sync Reported an Issue (Showing Last Valid Snapshot)">
              {snapshotSyncError}
            </AlertBanner>
          </div>
        )}
        <div className="overflow-x-auto -mx-4 sm:mx-0">
          <table className="w-full text-xs sm:text-sm text-left border-collapse min-w-[540px]">
            <thead className="bg-navy-900 text-white text-[11px] uppercase tracking-wide">
              <tr>
                <th className="py-2.5 px-3 sticky left-0 bg-navy-900 z-10 border-r border-navy-800 whitespace-nowrap">
                  Source
                </th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Target</th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Invited</th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Confirmed</th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Gold Weight</th>
                <th className="py-2.5 px-3 text-right whitespace-nowrap">Diamond Cts</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 bg-white">
              {orderedRows.map((row, idx) => (
                <tr key={`${row.source}-${row.row_number ?? idx}`} className="hover:bg-slate-50">
                  <td className="py-2 px-3 font-semibold text-navy-900 sticky left-0 bg-white z-10 border-r border-slate-200 whitespace-nowrap">
                    {row.source}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums text-slate-600">
                    {renderSheetCell(row.invite_target, row.cells?.invite_target)}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums font-medium text-navy-900">
                    {renderSheetCell(row.personal_invitations, row.cells?.personal_invitation)}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums font-medium text-emerald-700">
                    {renderSheetCell(row.confirmed, row.cells?.confirmed_customers)}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums text-slate-700 whitespace-nowrap">
                    {renderSheetCell(row.gold_weight, row.cells?.gold_weight, 2, "g")}
                  </td>
                  <td className="py-2 px-3 text-right tabular-nums text-slate-700 whitespace-nowrap">
                    {renderSheetCell(row.diamond_cts, row.cells?.diamond_cts, 2, "cts")}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="bg-gold-50 border-t-2 border-gold-400 font-bold text-navy-900">
                <td className="py-2.5 px-3 sticky left-0 bg-gold-50 z-10 border-r border-gold-200 whitespace-nowrap">
                  {totalRow.source || "TOTAL"}
                </td>
                <td className="py-2.5 px-2.5 text-right tabular-nums">
                  {renderSheetCell(totalRow.invite_target, totalRow.cells?.invite_target)}
                </td>
                <td className="py-2.5 px-2.5 text-right tabular-nums">
                  {renderSheetCell(totalRow.personal_invitations, totalRow.cells?.personal_invitation)}
                </td>
                <td className="py-2.5 px-2.5 text-right tabular-nums text-emerald-800">
                  {renderSheetCell(totalRow.confirmed, totalRow.cells?.confirmed_customers)}
                </td>
                <td className="py-2.5 px-2.5 text-right tabular-nums whitespace-nowrap">
                  {renderSheetCell(totalRow.gold_weight, totalRow.cells?.gold_weight, 2, "g")}
                </td>
                <td className="py-2.5 px-3 text-right tabular-nums whitespace-nowrap">
                  {renderSheetCell(totalRow.diamond_cts, totalRow.cells?.diamond_cts, 2, "cts")}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      </Card>

      {/* Inviter Performance Summary (only when records exist) */}
      {data?.employee_performance && data.employee_performance.length > 0 && (
        <Card
          title="Inviting Staff Summary"
          subtitle={
            data.employee_performance.length > 12
              ? `Top 12 of ${data.employee_performance.length} staff matched by Cust Invite person`
              : `${data.employee_performance.length} staff matched by Cust Invite person`
          }
        >
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
            {data.employee_performance.slice(0, 12).map((emp) => (
              <div
                key={emp.employee_id}
                className="flex items-center justify-between gap-2 p-3 border border-slate-200 rounded-md bg-slate-50/60 text-xs"
              >
                <div className="min-w-0">
                  <div className="font-semibold text-navy-900 truncate">{emp.employee_name}</div>
                  <div className="text-slate-500">{emp.branch_name}</div>
                </div>
                <div className="text-right shrink-0 tabular-nums">
                  <div className="font-semibold text-navy-900">{emp.invited} invited</div>
                  <div className="text-slate-500">
                    {emp.confirmed} confirmed · {emp.attended} attended
                  </div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
};
