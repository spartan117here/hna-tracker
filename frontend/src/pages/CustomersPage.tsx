import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, FileSpreadsheet, RefreshCw, Search } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { WorksheetSectionBColumn, WorksheetSectionBResponse, WorksheetSectionBRow } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { AlertBanner, Card, EmptyState, MobileModal, PageHeader } from "../components/UI";

function formatSectionBCell(
  row: WorksheetSectionBRow,
  col: WorksheetSectionBColumn
): { text: string; formula?: string | null; coordinate: string } {
  const cell = row.cells?.[col.column_letter];
  const raw = cell?.display_value ?? cell?.value ?? null;
  const text = raw !== null && raw !== undefined && String(raw).trim() !== "" ? String(raw) : "—";
  return {
    text,
    formula: cell?.formula,
    coordinate: cell?.coordinate || `${col.column_letter}${row.row_number}`,
  };
}

function findColumnByKeyword(
  columns: WorksheetSectionBColumn[],
  keywords: string[]
): WorksheetSectionBColumn | undefined {
  return columns.find((c) => {
    const h = c.header.toLowerCase();
    return keywords.some((kw) => h.includes(kw));
  });
}

export const CustomersPage: React.FC = () => {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [page, setPage] = useState(1);
  const [selectedRow, setSelectedRow] = useState<WorksheetSectionBRow | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const sectionBQuery = useQuery({
    queryKey: ["sheets-section-b", search, sourceFilter, page],
    placeholderData: (prev) => prev,
    queryFn: async () => {
      const params = new URLSearchParams({ page: String(page), page_size: "50" });
      if (search.trim()) params.set("search", search.trim());
      if (sourceFilter) params.set("source", sourceFilter);
      return (
        await apiClient.get<WorksheetSectionBResponse>(`/sheets-sync/section-b?${params.toString()}`)
      ).data;
    },
  });

  const data = sectionBQuery.data;
  const columns = data?.columns || [];
  const rows = data?.items || [];
  const sourceOptions = data?.source_options || [];
  const totalCount = data?.total ?? rows.length;
  const totalPages = Math.max(1, data?.total_pages || 1);

  const idCol = findColumnByKeyword(columns, ["cust id", "customer id", "id"]);
  const nameCol = findColumnByKeyword(columns, ["customers name", "customer name", "name"]);

  const handleExportExcel = async () => {
    try {
      setExportError(null);
      const params = new URLSearchParams({ export: "xlsx" });
      if (search.trim()) params.set("search", search.trim());
      if (sourceFilter) params.set("source", sourceFilter);
      const resp = await apiClient.get<Blob>(`/sheets-sync/section-b?${params.toString()}`, {
        responseType: "blob",
      });
      const url = URL.createObjectURL(resp.data);
      const link = document.createElement("a");
      link.href = url;
      link.download = "guest-tracker-customers.xlsx";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setExportError(extractErrorMessage(err));
    }
  };

  const handleRefresh = () => {
    invalidateHnaOperationalQueries(qc);
    sectionBQuery.refetch();
  };

  return (
    <div>
      <PageHeader
        title={data?.section_b_title || "Customers"}
        subtitle={
          data?.has_snapshot
            ? `Synced from ${data.worksheet_name || "Guest Tracker"} · Header Row ${data.header_row || 23} · Revision #${data.revision_number} · ${totalCount} row${
                totalCount === 1 ? "" : "s"
              }`
            : `Live Google Sheet mirror · ${totalCount} row${totalCount === 1 ? "" : "s"}`
        }
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={handleRefresh}
              className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${sectionBQuery.isFetching ? "animate-spin" : ""}`} />
              Refresh
            </button>
            <button
              type="button"
              onClick={handleExportExcel}
              disabled={columns.length === 0}
              className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 text-xs font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
            >
              <FileSpreadsheet className="w-3.5 h-3.5 text-gold-400" /> Export Excel
            </button>
          </div>
        }
      />

      {data?.last_error_message && (
        <div className="mb-4">
          <AlertBanner type="warning" title="Latest Background Sync Issue (Showing Last Valid Snapshot)">
            {data.last_error_message}
          </AlertBanner>
        </div>
      )}

      {exportError && (
        <div className="mb-4">
          <AlertBanner type="error" title="Export Failed">
            {exportError}
          </AlertBanner>
        </div>
      )}

      <Card>
        <div className="flex flex-col sm:flex-row gap-2.5 mb-4">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              aria-label="Search customers"
              placeholder="Search across worksheet customer columns..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md text-sm"
            />
          </div>
          <select
            aria-label="Filter by Source"
            value={sourceFilter}
            onChange={(e) => {
              setSourceFilter(e.target.value);
              setPage(1);
            }}
            className="w-full sm:w-52 min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
          >
            <option value="">All Sources</option>
            {sourceOptions.map((src) => (
              <option key={src} value={src}>
                {src}
              </option>
            ))}
          </select>
        </div>

        {sectionBQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Customers">
            {extractErrorMessage(sectionBQuery.error)}
          </AlertBanner>
        ) : sectionBQuery.isLoading ? (
          <div className="space-y-3">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-20 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            title="No customer rows in worksheet"
            description="Customer records entered from Row 24 onwards in Google Sheets will appear here automatically."
          />
        ) : (
          <div className="space-y-4">
            {/* Desktop Exact Spreadsheet Table */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-xs text-left border-collapse">
                <thead className="bg-navy-900 text-white text-[11px] uppercase tracking-wide">
                  <tr>
                    <th className="py-2.5 px-2.5 whitespace-nowrap">Row</th>
                    {columns.map((col) => (
                      <th key={`${col.column_letter}-${col.header}`} className="py-2.5 px-3 whitespace-nowrap">
                        {col.header}
                      </th>
                    ))}
                    <th className="py-2.5 px-3 text-right whitespace-nowrap">Cell Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 bg-white">
                  {rows.map((row) => {
                    const labelCol = nameCol || columns[0];
                    const rowTitle = labelCol ? formatSectionBCell(row, labelCol).text : `Row ${row.row_number}`;
                    return (
                      <tr key={row.row_number} className="hover:bg-slate-50/90 align-top">
                        <td className="py-2.5 px-2.5 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                          {row.row_number}
                        </td>
                        {columns.map((col) => {
                          const cellInfo = formatSectionBCell(row, col);
                          return (
                            <td
                              key={`${row.row_number}-${col.column_letter}`}
                              title={`Cell ${cellInfo.coordinate}${
                                cellInfo.formula ? ` · Formula: ${cellInfo.formula}` : ""
                              }`}
                              className="py-2.5 px-3 text-slate-800 whitespace-nowrap"
                            >
                              <span className="inline-flex items-center gap-1">
                                <span
                                  className={
                                    idCol?.column_letter === col.column_letter
                                      ? "font-mono text-gold-700 font-semibold"
                                      : nameCol?.column_letter === col.column_letter
                                      ? "font-semibold text-navy-900"
                                      : ""
                                  }
                                >
                                  {cellInfo.text}
                                </span>
                                {cellInfo.formula && (
                                  <span className="text-[9px] px-1 rounded bg-navy-100 text-navy-700 font-mono">
                                    fx
                                  </span>
                                )}
                              </span>
                            </td>
                          );
                        })}
                        <td className="py-2.5 px-3 text-right whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => setSelectedRow(row)}
                            aria-label={`View ${rowTitle}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium border border-slate-300 rounded bg-white hover:bg-slate-100 text-navy-900"
                          >
                            <Eye className="w-3.5 h-3.5" /> View
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Mobile Clean Dynamic Cards */}
            <div className="grid grid-cols-1 gap-3 md:hidden">
              {rows.map((row) => {
                const titleCol = nameCol || columns[0];
                const titleInfo = titleCol ? formatSectionBCell(row, titleCol) : null;
                const idInfo = idCol && idCol.column_letter !== titleCol?.column_letter ? formatSectionBCell(row, idCol) : null;
                const detailCols = columns.filter(
                  (c) =>
                    c.column_letter !== titleCol?.column_letter &&
                    c.column_letter !== idCol?.column_letter
                );
                const rowLabel = titleInfo?.text && titleInfo.text !== "—" ? titleInfo.text : `Row ${row.row_number}`;

                return (
                  <div key={row.row_number} className="p-3.5 border border-slate-200 rounded-lg bg-slate-50/50 space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        {idInfo && idInfo.text !== "—" && (
                          <div className="text-[11px] font-mono font-semibold text-gold-700">{idInfo.text}</div>
                        )}
                        <div className="text-base font-semibold text-navy-900 break-words">{rowLabel}</div>
                      </div>
                      <span className="text-[11px] font-mono text-slate-400 shrink-0">Row {row.row_number}</span>
                    </div>

                    <div className="grid grid-cols-2 gap-2 text-xs bg-white p-2.5 rounded border border-slate-100">
                      {detailCols.map((col) => {
                        const info = formatSectionBCell(row, col);
                        return (
                          <div key={`${row.row_number}-mob-${col.column_letter}`}>
                            <span className="text-slate-400 block truncate" title={col.header}>
                              {col.header}
                            </span>
                            <span className="font-medium text-slate-800 break-words">{info.text}</span>
                          </div>
                        );
                      })}
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelectedRow(row)}
                      aria-label={`View ${rowLabel}`}
                      className="w-full min-h-[42px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 text-navy-900"
                    >
                      <Eye className="w-4 h-4" /> View Worksheet Row
                    </button>
                  </div>
                );
              })}
            </div>

            {totalPages > 1 && (
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
                <span>
                  Page {data?.page || page} of {totalPages} ({totalCount} total rows)
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    className="min-h-[38px] px-3 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={page >= totalPages}
                    onClick={() => setPage((p) => p + 1)}
                    className="min-h-[38px] px-3 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </Card>

      {selectedRow && (
        <MobileModal
          title={
            nameCol ? formatSectionBCell(selectedRow, nameCol).text : `Worksheet Row ${selectedRow.row_number}`
          }
          subtitle={
            idCol
              ? `${formatSectionBCell(selectedRow, idCol).text} · Row ${selectedRow.row_number}`
              : `Row ${selectedRow.row_number}`
          }
          onClose={() => setSelectedRow(null)}
          maxWidth="max-w-xl"
        >
          <div className="space-y-3 text-xs sm:text-sm">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 bg-slate-50 p-3.5 rounded-md border border-slate-200 text-xs">
              {columns.map((col) => {
                const info = formatSectionBCell(selectedRow, col);
                return (
                  <div key={`modal-${col.column_letter}`} className="bg-white p-2.5 rounded border border-slate-100">
                    <div className="flex items-center justify-between gap-2 text-slate-400">
                      <span className="truncate">{col.header}</span>
                      <span className="font-mono text-[10px]">{info.coordinate}</span>
                    </div>
                    <div className="font-semibold text-navy-900 mt-0.5 break-words">{info.text}</div>
                    {info.formula && (
                      <div className="text-[10px] font-mono text-slate-500 mt-0.5">Formula: {info.formula}</div>
                    )}
                  </div>
                );
              })}
            </div>
            <p className="text-[11px] text-slate-500 bg-slate-50 border border-slate-200 rounded px-3 py-2">
              Google Sheets is the single source of truth. To add, edit, or clear customer values, update them directly in Google Sheets ({data?.worksheet_name || "Guest Tracker"}).
            </p>
          </div>
        </MobileModal>
      )}
    </div>
  );
};
