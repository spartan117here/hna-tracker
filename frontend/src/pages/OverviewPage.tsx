import React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, FileSpreadsheet, RefreshCw, Target, Users } from "lucide-react";
import { Link } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type {
  DashboardResponse,
  WorksheetSectionACellValue,
  WorksheetSectionAColumn,
  WorksheetSectionARow,
  WorksheetSnapshot,
} from "../types/api";
import { AlertBanner, Card, KpiCard, PageHeader } from "../components/UI";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";

function isBlankValue(val: unknown): boolean {
  return val === null || val === undefined || (typeof val === "string" && val.trim() === "");
}

function formatCellText(
  cell: WorksheetSectionACellValue | undefined,
  fallbackValue?: string | number | null
): string {
  if (cell) {
    if (!isBlankValue(cell.display_value)) return String(cell.display_value);
    if (!isBlankValue(cell.value)) return String(cell.value);
    return "—";
  }
  if (!isBlankValue(fallbackValue)) return String(fallbackValue);
  return "—";
}

function renderDynamicCell(
  col: WorksheetSectionAColumn,
  row: WorksheetSectionARow
): React.ReactNode {
  const cell = row.cells?.[col.key];
  let fallback: string | number | null | undefined = null;
  if (col.key === "source") fallback = row.source;
  else if (col.key === "invite_target") fallback = row.invite_target;
  else if (col.key === "personal_invitation") fallback = row.personal_invitation;
  else if (col.key === "confirmed_customers") fallback = row.confirmed_customers;
  else if (col.key === "gold_weight") fallback = row.gold_weight;
  else if (col.key === "diamond_cts") fallback = row.diamond_cts;

  const text = formatCellText(cell, fallback);
  const formula = cell?.formula;
  const coord = cell?.coordinate;

  if (!formula) {
    return <span title={coord ? `Cell ${coord}` : undefined}>{text}</span>;
  }

  return (
    <span
      title={`Google Sheet ${coord || ""} formula: ${formula}`}
      className="inline-flex items-center gap-1 justify-end"
    >
      <span>{text}</span>
      <span className="text-[9px] px-1 rounded bg-navy-100 text-navy-700 font-mono">fx</span>
    </span>
  );
}

const DEFAULT_FALLBACK_COLUMNS: WorksheetSectionAColumn[] = [
  { key: "source", label: "Source", col_index: 2, col_letter: "B" },
  { key: "invite_target", label: "Invite target", col_index: 3, col_letter: "C" },
  { key: "personal_invitation", label: "Personal Invitation", col_index: 4, col_letter: "D" },
  { key: "confirmed_customers", label: "Confirmed Cust", col_index: 5, col_letter: "E" },
  { key: "gold_weight", label: "Gold - Weight", col_index: 6, col_letter: "F" },
  { key: "diamond_cts", label: "Diamond - Cts", col_index: 7, col_letter: "G" },
];

export const OverviewPage: React.FC = () => {
  const qc = useQueryClient();

  const snapshotQuery = useQuery({
    queryKey: ["sheets-snapshot"],
    queryFn: async () => (await apiClient.get<WorksheetSnapshot>("/sheets-sync/snapshot")).data,
  });

  const dashboardQuery = useQuery({
    queryKey: ["dashboard"],
    queryFn: async () => (await apiClient.get<DashboardResponse>("/reports/dashboard")).data,
  });

  const rawSnapshot = snapshotQuery.data;
  const snapshot =
    rawSnapshot && typeof rawSnapshot === "object" && !Array.isArray(rawSnapshot) && rawSnapshot.has_snapshot
      ? rawSnapshot
      : null;

  const dash = dashboardQuery.data;

  const hasSectionASnapshot = Boolean(snapshot?.section_a_present);
  const sectionAColumns: WorksheetSectionAColumn[] =
    hasSectionASnapshot && snapshot?.section_a_columns && snapshot.section_a_columns.length > 0
      ? snapshot.section_a_columns
      : DEFAULT_FALLBACK_COLUMNS;

  const sectionARows: WorksheetSectionARow[] = hasSectionASnapshot
    ? snapshot?.section_a_rows || []
    : (dash?.source_progress || []).map((r, i) => ({
        row_number: r.row_number ?? 7 + i,
        source: r.source,
        canonical_source: r.canonical_source || r.source,
        is_total_row: false,
        invite_target: r.invite_target ?? null,
        personal_invitation: r.personal_invitations ?? null,
        confirmed_customers: r.confirmed ?? null,
        gold_weight: r.gold_weight ?? null,
        diamond_cts: r.diamond_cts ?? null,
        cells: r.cells,
      }));

  const sectionATotalRow: WorksheetSectionARow | null = hasSectionASnapshot
    ? snapshot?.section_a_totals || null
    : dash?.source_totals
    ? {
        row_number: dash.source_totals.row_number ?? 20,
        source: dash.source_totals.source || "Total",
        canonical_source: "Total",
        is_total_row: true,
        invite_target: dash.source_totals.invite_target ?? null,
        personal_invitation: dash.source_totals.personal_invitations ?? null,
        confirmed_customers: dash.source_totals.confirmed ?? null,
        gold_weight: dash.source_totals.gold_weight ?? null,
        diamond_cts: dash.source_totals.diamond_cts ?? null,
        cells: dash.source_totals.cells,
      }
    : null;

  // Derive KPI labels and values strictly from actual Section A headers/totals and Section B row count
  const colLabelByKey = new Map(sectionAColumns.map((c) => [c.key, c.label]));
  const targetKpiLabel = colLabelByKey.get("invite_target") || "Invite target";
  const personalKpiLabel = colLabelByKey.get("personal_invitation") || "Personal Invitation";
  const confirmedKpiLabel = colLabelByKey.get("confirmed_customers") || "Confirmed Cust";
  const goldKpiLabel = colLabelByKey.get("gold_weight") || "Gold - Weight";
  const diamondKpiLabel = colLabelByKey.get("diamond_cts") || "Diamond - Cts";

  const targetKpiVal = sectionATotalRow
    ? formatCellText(sectionATotalRow.cells?.invite_target, sectionATotalRow.invite_target)
    : dash?.kpis
    ? formatCellText(undefined, dash.kpis.total_target)
    : "—";
  const personalKpiVal = sectionATotalRow
    ? formatCellText(sectionATotalRow.cells?.personal_invitation, sectionATotalRow.personal_invitation)
    : dash?.kpis
    ? formatCellText(undefined, dash.kpis.personal_invitations)
    : "—";
  const confirmedKpiVal = sectionATotalRow
    ? formatCellText(sectionATotalRow.cells?.confirmed_customers, sectionATotalRow.confirmed_customers)
    : dash?.kpis
    ? formatCellText(undefined, dash.kpis.confirmed_customers)
    : "—";
  const goldKpiVal = sectionATotalRow
    ? formatCellText(sectionATotalRow.cells?.gold_weight, sectionATotalRow.gold_weight)
    : dash?.kpis
    ? formatCellText(undefined, dash.kpis.gold_weight)
    : "—";
  const diamondKpiVal = sectionATotalRow
    ? formatCellText(sectionATotalRow.cells?.diamond_cts, sectionATotalRow.diamond_cts)
    : dash?.kpis
    ? formatCellText(undefined, dash.kpis.diamond_cts)
    : "—";
  const confirmedSubparts: string[] = [];
  if (colLabelByKey.has("gold_weight")) confirmedSubparts.push(`${goldKpiLabel}: ${goldKpiVal}`);
  if (colLabelByKey.has("diamond_cts")) confirmedSubparts.push(`${diamondKpiLabel}: ${diamondKpiVal}`);
  const confirmedSublabel =
    confirmedSubparts.length > 0 ? confirmedSubparts.join(" · ") : "From worksheet Total row";

  const sectionBCount = snapshot
    ? Number(snapshot.section_b_meta?.non_empty_row_count ?? 0)
    : Number(dash?.kpis?.total_customers ?? 0);
  const sectionBColumns = snapshot?.section_b_meta?.columns || [];
  const sectionBTitle = snapshot?.section_b_meta?.title || "Customers list";

  const syncError =
    snapshot?.last_error_message ||
    dash?.worksheet_snapshot?.last_error_message ||
    null;

  const pageSubtitle =
    snapshot?.section_a_sheet_banners && snapshot.section_a_sheet_banners.length > 0
      ? snapshot.section_a_sheet_banners.join(" · ")
      : snapshot?.spreadsheet_title
      ? `${snapshot.spreadsheet_title} · ${snapshot.worksheet_name || "Guest Tracker"}`
      : "Live mirror of Google Sheet Guest Tracker";

  const handleRefresh = () => {
    invalidateHnaOperationalQueries(qc);
    snapshotQuery.refetch();
    dashboardQuery.refetch();
  };

  const isLoading = snapshotQuery.isLoading && dashboardQuery.isLoading;
  const isFetching = snapshotQuery.isFetching || dashboardQuery.isFetching;

  return (
    <div>
      <PageHeader
        title="Dashboard"
        subtitle={pageSubtitle}
        actions={
          <button
            type="button"
            onClick={handleRefresh}
            className="w-full sm:w-auto min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50 inline-flex items-center justify-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh
          </button>
        }
      />

      {(snapshotQuery.isError || dashboardQuery.isError) && (
        <div className="mb-4">
          <AlertBanner type="error" title="Could Not Load Worksheet Data">
            {extractErrorMessage(snapshotQuery.error || dashboardQuery.error)}
          </AlertBanner>
        </div>
      )}

      {syncError && (
        <div className="mb-4">
          <AlertBanner type="warning" title="Latest Background Sync Issue (Showing Last Valid Snapshot)">
            {syncError}
          </AlertBanner>
        </div>
      )}

      {isLoading ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-5">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="h-24 bg-white border border-slate-200 rounded-lg animate-pulse" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 mb-5">
          <KpiCard
            label={targetKpiLabel}
            value={targetKpiVal}
            sublabel={`${sectionARows.length} source row${sectionARows.length === 1 ? "" : "s"} in Section A`}
            icon={<Target className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
          <KpiCard
            label={personalKpiLabel}
            value={personalKpiVal}
            sublabel={
              sectionATotalRow?.cells?.personal_invitation?.formula
                ? `Sheet ${sectionATotalRow.cells.personal_invitation.coordinate} (${sectionATotalRow.cells.personal_invitation.formula})`
                : "From worksheet Total row"
            }
            icon={<Users className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="gold"
          />
          <KpiCard
            label={confirmedKpiLabel}
            value={confirmedKpiVal}
            sublabel={confirmedSublabel}
            icon={<CheckCircle2 className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="emerald"
          />
          <KpiCard
            label={sectionBTitle}
            value={sectionBCount}
            sublabel={
              snapshot
                ? `Section B · ${sectionBColumns.length} column${sectionBColumns.length === 1 ? "" : "s"}`
                : "Synchronized customer rows"
            }
            icon={<FileSpreadsheet className="w-4 h-4 sm:w-5 sm:h-5" />}
            accent="navy"
          />
        </div>
      )}

      {/* Dynamic Section A Worksheet Table */}
      <Card
        title={snapshot?.section_a_title || "Invite progress by source"}
        subtitle={
          snapshot
            ? `Live Section A snapshot from ${snapshot.worksheet_name || "Guest Tracker"} · Revision #${snapshot.revision_number}${
                snapshot.used_range ? ` (${snapshot.used_range})` : ""
              }`
            : "Awaiting initial full-worksheet snapshot synchronization"
        }
        actions={<span className="text-[11px] font-medium text-gold-700 sm:hidden">Swipe table →</span>}
        className="mb-5"
      >
        {sectionARows.length === 0 && !sectionATotalRow ? (
          <div className="py-8 text-center text-xs text-slate-500">
            No Section A summary rows found in the connected worksheet.
          </div>
        ) : (
          <div className="overflow-x-auto -mx-4 sm:mx-0">
            <table className="w-full text-xs sm:text-sm text-left border-collapse min-w-[540px]">
              <thead className="bg-navy-900 text-white text-[11px] uppercase tracking-wide">
                <tr>
                  {sectionAColumns.map((col, colIdx) => {
                    const isFirst = colIdx === 0;
                    return (
                      <th
                        key={`${col.col_letter}-${col.key}`}
                        className={
                          isFirst
                            ? "py-2.5 px-3 sticky left-0 bg-navy-900 z-10 border-r border-navy-800 whitespace-nowrap"
                            : "py-2.5 px-3 text-right whitespace-nowrap"
                        }
                      >
                        {col.label}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 bg-white">
                {sectionARows.map((row, idx) => (
                  <tr key={`${row.row_number}-${row.source}-${idx}`} className="hover:bg-slate-50">
                    {sectionAColumns.map((col, colIdx) => {
                      const isFirst = colIdx === 0;
                      return (
                        <td
                          key={`${row.row_number}-${col.key}`}
                          className={
                            isFirst
                              ? "py-2 px-3 font-semibold text-navy-900 sticky left-0 bg-white z-10 border-r border-slate-200 whitespace-nowrap"
                              : "py-2 px-3 text-right tabular-nums text-slate-700 whitespace-nowrap"
                          }
                        >
                          {renderDynamicCell(col, row)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
              {sectionATotalRow && (
                <tfoot>
                  <tr className="bg-gold-50 border-t-2 border-gold-400 font-bold text-navy-900">
                    {sectionAColumns.map((col, colIdx) => {
                      const isFirst = colIdx === 0;
                      return (
                        <td
                          key={`total-${col.key}`}
                          className={
                            isFirst
                              ? "py-2.5 px-3 sticky left-0 bg-gold-50 z-10 border-r border-gold-200 whitespace-nowrap"
                              : "py-2.5 px-3 text-right tabular-nums whitespace-nowrap"
                          }
                        >
                          {renderDynamicCell(col, sectionATotalRow)}
                        </td>
                      );
                    })}
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        )}
      </Card>

      {/* Section B Relationship Banner */}
      <Card
        title={sectionBTitle}
        subtitle={`Row ${snapshot?.section_b_meta?.header_row || 23} headers · ${sectionBCount} populated customer row${
          sectionBCount === 1 ? "" : "s"
        } below Section A`}
        actions={
          <Link
            to="/customers"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
          >
            Open Customers <ArrowRight className="w-3.5 h-3.5 text-gold-400" />
          </Link>
        }
      >
        {sectionBColumns.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {sectionBColumns.map((col) => (
              <span
                key={`${col.column_letter}-${col.header}`}
                className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-200 bg-slate-50 text-[11px] text-slate-700"
              >
                <span className="font-mono text-[10px] text-slate-400">{col.column_letter}</span>
                <span>{col.header}</span>
              </span>
            ))}
          </div>
        ) : (
          <p className="text-xs text-slate-500">
            Open the Customers tab to view and search synchronized Section B worksheet rows.
          </p>
        )}
      </Card>
    </div>
  );
};
