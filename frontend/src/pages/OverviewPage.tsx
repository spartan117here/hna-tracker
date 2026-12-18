import React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Award, Building2, CheckCircle2, Clock, Mail, PhoneCall, RefreshCw, ShoppingBag, Target, Users } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { DashboardResponse } from "../types/api";
import { AlertBanner, Card, KpiCard, PageHeader, StatusBadge, formatINR } from "../components/UI";
import { OFFICIAL_SOURCES, OFFICIAL_SOURCE_TARGETS } from "../utils/sources";

export const OverviewPage: React.FC = () => {
  const dashboardQuery = useQuery({
    queryKey: ["dashboard"],
    queryFn: async () => (await apiClient.get<DashboardResponse>("/reports/dashboard")).data,
  });

  const data = dashboardQuery.data;
  const kpis = data?.kpis;

  // Build ordered Invite Progress by Source rows backed by live DB data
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

  // Include any additional non-standard sources if imported from an external sheet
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

  return (
    <div>
      <PageHeader
        title="Dashboard"
        subtitle={
          data?.event
            ? `${data.event.event_name} · ${data.event.is_year_confirmed && data.event.event_year ? data.event.event_year : "Feb 6 & Feb 7"}`
            : "HNA Event Overview"
        }
        actions={
          <button
            type="button"
            onClick={() => dashboardQuery.refetch()}
            className="w-full sm:w-auto min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50 inline-flex items-center justify-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${dashboardQuery.isFetching ? "animate-spin" : ""}`} />
            Refresh Data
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
        <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 mb-5">
          {[1, 2, 3, 4, 5, 6].map((i) => (
            <div key={i} className="h-24 bg-white border border-slate-200 rounded-lg animate-pulse" />
          ))}
        </div>
      ) : kpis ? (
        <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 sm:gap-4 mb-5">
          <KpiCard
            label="Invitation Target"
            value={kpis.total_target}
            sublabel="Total event goal"
            icon={<Target className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label="Customers Invited"
            value={kpis.total_invited}
            sublabel="Invitations recorded"
            icon={<Mail className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label="Confirmed Customers"
            value={kpis.confirmed_customers}
            sublabel="Confirmed to attend"
            icon={<CheckCircle2 className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="emerald"
          />
          <KpiCard
            label="Pending Responses"
            value={kpis.pending_responses}
            sublabel="Awaiting confirmation"
            icon={<Clock className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="amber"
          />
          <KpiCard
            label="Follow-ups Pending"
            value={kpis.followups_pending ?? 0}
            sublabel={`${kpis.followups_completed} completed`}
            icon={<PhoneCall className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="gold"
          />
          <KpiCard
            label="Event Attendance"
            value={kpis.attendance_total_unique}
            sublabel={`Day 1: ${kpis.day1_attended} · Day 2: ${kpis.day2_attended}`}
            icon={<Users className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="gold"
          />
        </div>
      ) : null}

      {/* Mandatory Permanent Section: Invite Progress by Source */}
      <Card
        title="Invite Progress by Source"
        subtitle="Live invitation progress across all 13 tracker sources"
        actions={<span className="text-[11px] font-medium text-gold-700 sm:hidden">Swipe table →</span>}
        className="mb-5"
      >
        <div className="overflow-x-auto -mx-4 sm:mx-0">
          <table className="w-full text-xs sm:text-sm text-left border-collapse min-w-[560px]">
            <thead className="bg-navy-900 text-white text-[11px] uppercase tracking-wide">
              <tr>
                <th className="py-2.5 px-3 sticky left-0 bg-navy-900 z-10 border-r border-navy-800 whitespace-nowrap">
                  Source
                </th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Invite Target</th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Personal Invitation</th>
                <th className="py-2.5 px-2.5 text-right whitespace-nowrap">Confirmed Customers</th>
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
                  <td className="py-2 px-2.5 text-right tabular-nums text-slate-700 font-medium">
                    {row.invite_target}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums text-slate-900">
                    {row.personal_invitations}
                  </td>
                  <td className="py-2 px-2.5 text-right tabular-nums font-medium text-emerald-700">
                    {row.confirmed}
                  </td>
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
                <td className="py-2.5 px-2.5 text-right tabular-nums whitespace-nowrap">{totalRow.gold_weight.toFixed(2)} g</td>
                <td className="py-2.5 px-3 text-right tabular-nums whitespace-nowrap">{totalRow.diamond_cts.toFixed(2)} cts</td>
              </tr>
            </tfoot>
          </table>
        </div>
      </Card>

      {/* Compact Source Comparison Chart */}
      <Card title="Source Target vs Confirmed Chart" subtitle="Visual comparison across all 13 sources" className="mb-5">
        <div className="h-64 sm:h-72 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={orderedRows}
              margin={{ top: 8, right: 8, left: -14, bottom: 26 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
              <XAxis
                dataKey="source"
                tick={{ fontSize: 10, fill: "#475569" }}
                interval={0}
                angle={-35}
                textAnchor="end"
                height={58}
              />
              <YAxis tick={{ fontSize: 10, fill: "#475569" }} />
              <Tooltip />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="invite_target" name="Target" fill="#CBD5E1" radius={[2, 2, 0, 0]} />
              <Bar dataKey="personal_invitations" name="Personal Invitations" fill="#0B162C" radius={[2, 2, 0, 0]} />
              <Bar dataKey="confirmed" name="Confirmed" fill="#B8860B" radius={[2, 2, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Card>

      {/* Live Customers, Staff, Purchases & Incentives Summary */}
      {kpis && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 mb-5">
          <KpiCard
            label="Total Customers"
            value={kpis.total_customers ?? kpis.total_invited}
            sublabel="Records in database"
            icon={<Users className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label="Active Employees"
            value={kpis.total_employees ?? data?.employee_performance?.length ?? 0}
            sublabel="Showroom staff records"
            icon={<Building2 className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label="Eligible Purchases"
            value={formatINR(kpis.eligible_purchase_amount)}
            sublabel={`${kpis.eligible_purchase_count} bills · ${kpis.cross_branch_purchase_count} cross-branch`}
            icon={<ShoppingBag className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="emerald"
          />
          <KpiCard
            label="Incentives"
            value={
              kpis.incentive_policy_enabled && kpis.incentive_total_calculated != null
                ? formatINR(kpis.incentive_total_calculated)
                : "Pending Approval"
            }
            sublabel={
              kpis.incentive_policy_enabled
                ? `${kpis.incentive_records_count} attributed credits`
                : `${kpis.incentive_records_count} attributed · formula disabled`
            }
            icon={<Award className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="gold"
          />
        </div>
      )}

      {/* Participating Branch & Employee Performance */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card
          title="Participating Branch Performance"
          subtitle="Live branch invitations, confirmations, and attendance"
        >
          {!data?.branch_progress || data.branch_progress.length === 0 ? (
            <p className="text-xs text-slate-500">No participating branches configured yet.</p>
          ) : (
            <div className="space-y-2">
              {data.branch_progress.map((b) => (
                <div
                  key={b.branch_id}
                  className="flex items-center justify-between gap-2 p-3 border border-slate-200 rounded-md bg-slate-50/60 text-xs"
                >
                  <div>
                    <div className="font-semibold text-navy-900">{b.branch_name}</div>
                    <div className="text-slate-500">
                      Target {b.invite_target} · Follow-ups {b.followups}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5 justify-end">
                    <StatusBadge label={`Invited ${b.invited}`} variant="navy" />
                    <StatusBadge label={`Confirmed ${b.confirmed}`} variant="success" />
                    <StatusBadge label={`Attended ${b.attended}`} variant="gold" />
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card
          title="Employee Performance"
          subtitle="Inviting salesperson metrics from PostgreSQL records"
        >
          {!data?.employee_performance || data.employee_performance.length === 0 ? (
            <p className="text-xs text-slate-500">
              No employee invitation attributions yet. Import customers or add invitations to see salesperson totals.
            </p>
          ) : (
            <div className="space-y-2">
              {data.employee_performance.slice(0, 10).map((emp) => (
                <div
                  key={emp.employee_id}
                  className="flex items-center justify-between gap-2 p-3 border border-slate-200 rounded-md bg-slate-50/60 text-xs"
                >
                  <div className="min-w-0">
                    <div className="font-semibold text-navy-900 truncate">{emp.employee_name}</div>
                    <div className="text-slate-500">{emp.branch_name}</div>
                  </div>
                  <div className="text-right shrink-0">
                    <div className="font-semibold text-navy-900 tabular-nums">
                      {emp.invited} invited · {emp.confirmed} confirmed
                    </div>
                    <div className="text-slate-500 tabular-nums">
                      Attended {emp.attended} · Follow-ups {emp.followups}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
