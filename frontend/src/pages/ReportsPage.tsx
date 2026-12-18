import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, FileSpreadsheet, RefreshCw } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { AlertBanner, Card, EmptyState, PageHeader } from "../components/UI";

const REPORT_TYPES = [
  { id: "source-progress", label: "Invite Progress by Source" },
  { id: "branch-wise", label: "Branch Performance" },
  { id: "employee-wise", label: "Employee Performance" },
  { id: "invitations", label: "Customer Invitations" },
  { id: "attendance", label: "Event Attendance" },
  { id: "metal-summary", label: "Gold & Diamond Interest" },
  { id: "purchase-attributions", label: "Purchases & Cross-Branch Credit" },
  { id: "incentives", label: "Incentive Summary" },
];

export const ReportsPage: React.FC = () => {
  const [selectedType, setSelectedType] = useState("source-progress");
  const [exportErr, setExportErr] = useState<string | null>(null);

  const reportQuery = useQuery({
    queryKey: ["report", selectedType],
    queryFn: async () =>
      (await apiClient.get<{ report_type: string; count: number; rows: Record<string, unknown>[] }>(`/reports/${selectedType}`)).data,
  });

  const handleDownload = async (format: "csv" | "xlsx") => {
    setExportErr(null);
    try {
      const resp = await apiClient.get(`/reports/${selectedType}?export=${format}`, { responseType: "blob" });
      const url = window.URL.createObjectURL(new Blob([resp.data]));
      const a = document.createElement("a");
      a.href = url;
      a.download = `pothys_hna_${selectedType}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setExportErr(extractErrorMessage(err));
    }
  };

  const rows = reportQuery.data?.rows || [];
  const headers = rows.length > 0 ? Object.keys(rows[0]) : [];

  return (
    <div>
      <PageHeader
        title="Reports"
        subtitle="View summaries and download Excel or CSV reports"
        actions={
          <div className="grid grid-cols-2 sm:flex gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => reportQuery.refetch()}
              className="col-span-2 sm:col-span-1 min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 text-navy-900 rounded-md hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${reportQuery.isFetching ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={() => handleDownload("csv")}
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 text-navy-900 rounded-md hover:bg-slate-50"
            >
              <Download className="w-4 h-4" /> Download CSV
            </button>
            <button
              type="button"
              onClick={() => handleDownload("xlsx")}
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-navy-900 text-white rounded-md hover:bg-navy-800"
            >
              <FileSpreadsheet className="w-4 h-4 text-gold-400" /> Download Excel
            </button>
          </div>
        }
      />

      {exportErr && (
        <div className="mb-4">
          <AlertBanner type="error" title="Download Failed">
            {exportErr}
          </AlertBanner>
        </div>
      )}

      <Card>
        <div className="flex flex-col sm:flex-row sm:items-center gap-2.5 mb-4">
          <label className="text-xs font-semibold text-navy-900">Select Report</label>
          <select
            value={selectedType}
            onChange={(e) => setSelectedType(e.target.value)}
            className="w-full sm:w-80 min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
          >
            {REPORT_TYPES.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </select>
          <span className="text-xs text-slate-500">{rows.length} records</span>
        </div>

        {reportQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Report">
            {extractErrorMessage(reportQuery.error)}
          </AlertBanner>
        ) : reportQuery.isLoading ? (
          <div className="h-40 bg-slate-100 rounded-lg animate-pulse" />
        ) : rows.length === 0 ? (
          <EmptyState title="No data available" description="No records found for this report yet." />
        ) : (
          <>
            <div className="space-y-2.5 md:hidden">
              {rows.map((row, idx) => (
                <div key={idx} className="p-3.5 border border-slate-200 rounded-lg bg-slate-50/50 space-y-1.5 text-xs">
                  {headers.map((h) => (
                    <div key={h} className="flex items-start justify-between gap-3 py-0.5 border-b border-slate-100 last:border-b-0">
                      <span className="text-slate-500 capitalize shrink-0">{h.replace(/_/g, " ")}</span>
                      <span className="font-medium text-navy-900 text-right break-all">
                        {row[h] === null || row[h] === undefined ? "—" : String(row[h])}
                      </span>
                    </div>
                  ))}
                </div>
              ))}
            </div>

            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead className="bg-slate-50 border-y border-slate-200 text-slate-500 uppercase">
                  <tr>
                    {headers.map((h) => (
                      <th key={h} className="py-2.5 px-3 whitespace-nowrap">
                        {h.replace(/_/g, " ")}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map((row, idx) => (
                    <tr key={idx} className="hover:bg-slate-50">
                      {headers.map((h) => (
                        <td key={h} className="py-2 px-3 whitespace-nowrap text-slate-700">
                          {row[h] === null || row[h] === undefined ? "—" : String(row[h])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>
    </div>
  );
};
