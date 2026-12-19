import React from "react";
import { useQuery } from "@tanstack/react-query";
import { CalendarDays, CheckCircle2, Clock, RefreshCw, Users } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { DashboardResponse } from "../types/api";
import { AlertBanner, Card, KpiCard, PageHeader, StatusBadge, statusVariant } from "../components/UI";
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

export const OverviewPage: React.FC = () => {
  const dashboardQuery = useQuery({
    queryKey: ["dashboard"],
    queryFn: async () => (await apiClient.get<DashboardResponse>("/reports/dashboard")).data,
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

  // Ordered Invite Progress by Source rows backed strictly by live DB records
  const bySourceMap = new Map((data?.source_progress || []).map((row) => [row.source, row]));
  const orderedRows = OFFICIAL_SOURCES.map((src) => {
    const found = bySourceMap.get(src);
    return (
      found || {
        source: src,
        invite_target: OFFICIAL_SOURCE_TARGETS[src] ?? 0,
        invited: 0,
        personal_invitations: 0,
        confirmed: 0,
        gold_weight: 0,
        diamond_cts: 0,
        silver_weight: 0,
      }
    );
  });
  for (const row of data?.source_progress || []) {
    if (!OFFICIAL_SOURCES.includes(row.source as (typeof OFFICIAL_SOURCES)[number])) {
      orderedRows.push(row);
    }
  }

  const totalRow = {
    invite_target: orderedRows.reduce((acc, r) => acc + Number(r.invite_target || 0), 0),
    personal_invitations: orderedRows.reduce((acc, r) => acc + Number(r.personal_invitations || 0), 0),
    confirmed: orderedRows.reduce((acc, r) => acc + Number(r.confirmed || 0), 0),
    gold_weight: orderedRows.reduce((acc, r) => acc + Number(r.gold_weight || 0), 0),
    diamond_cts: orderedRows.reduce((acc, r) => acc + Number(r.diamond_cts || 0), 0),
  };

  const handleRefresh = () => {
    dashboardQuery.refetch();
    invitationsReportQuery.refetch();
  };

  const isFetchingAny = dashboardQuery.isFetching || invitationsReportQuery.isFetching;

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
            sublabel={`Event target: ${kpis.total_target}`}
            icon={<Users className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label="Confirmed"
            value={kpis.confirmed_customers}
            sublabel={
              kpis.total_invited > 0
                ? `${Math.round((kpis.confirmed_customers / kpis.total_invited) * 100)}% of ${kpis.total_invited} invited`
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
                Gold: {Number(kpis.gold_weight || 0).toFixed(2)} g · Diamond: {Number(kpis.diamond_cts || 0).toFixed(2)} cts · Silver:{" "}
                {Number(kpis.silver_weight || 0).toFixed(2)} g
              </span>
            </div>
          </Card>
        </div>
      )}

      {/* Permanent Invite Progress by Source Table */}
      <Card
        title="Invite Progress by Source"
        subtitle="Live counts from Guest Tracker across all 13 sources"
        actions={<span className="text-[11px] font-medium text-gold-700 sm:hidden">Swipe table →</span>}
        className="mb-5"
      >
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
              {orderedRows.map((row) => (
                <tr key={row.source} className="hover:bg-slate-50">
                  <td className="py-2 px-3 font-semibold text-navy-900 sticky left-0 bg-white z-10 border-r border-slate-200 whitespace-nowrap">
                    {row.source}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums text-slate-600">{row.invite_target}</td>
                  <td className="py-2 px-2.5 text-right tabular-nums font-medium text-navy-900">
                    {row.personal_invitations}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums font-medium text-emerald-700">{row.confirmed}</td>
                  <td className="py-2 px-2.5 text-right tabular-nums text-slate-700 whitespace-nowrap">
                    {Number(row.gold_weight || 0).toFixed(2)} g
                  </td>
                  <td className="py-2 px-3 text-right tabular-nums text-slate-700 whitespace-nowrap">
                    {Number(row.diamond_cts || 0).toFixed(2)} cts
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="bg-gold-50 border-t-2 border-gold-400 font-bold text-navy-900">
                <td className="py-2.5 px-3 sticky left-0 bg-gold-50 z-10 border-r border-gold-200 whitespace-nowrap">
                  TOTAL
                </td>
                <td className="py-2.5 px-2.5 text-right tabular-nums">{totalRow.invite_target}</td>
                <td className="py-2.5 px-2.5 text-right tabular-nums">{totalRow.personal_invitations}</td>
                <td className="py-2.5 px-2.5 text-right tabular-nums text-emerald-800">{totalRow.confirmed}</td>
                <td className="py-2.5 px-2.5 text-right tabular-nums whitespace-nowrap">
                  {totalRow.gold_weight.toFixed(2)} g
                </td>
                <td className="py-2.5 px-3 text-right tabular-nums whitespace-nowrap">
                  {totalRow.diamond_cts.toFixed(2)} cts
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
