import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  FileWarning,
  History,
  RefreshCw,
  Upload,
} from "lucide-react";
import { Link } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { EventItem, ImportBatchOut, ImportPreviewResponse } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { AlertBanner, Card, EmptyState, KpiCard, PageHeader, StatusBadge, statusVariant } from "../components/UI";

const MAPPING_FIELDS = [
  { key: "external_customer_id", label: "Customer ID *" },
  { key: "customer_name", label: "Customer Name *" },
  { key: "mobile_number", label: "Mobile Number" },
  { key: "customer_category", label: "Customer Category" },
  { key: "source", label: "Source / Branch *" },
  { key: "inviter_name", label: "Invited By (Employee)" },
  { key: "gold_weight", label: "Gold Weight" },
  { key: "diamond_cts", label: "Diamond Carats" },
  { key: "silver_weight", label: "Silver Weight" },
  { key: "invitation_status", label: "Response Status" },
  { key: "feb6_attendance", label: "Feb 6 Attendance" },
  { key: "feb6_slot", label: "Feb 6 Time Slot" },
  { key: "feb7_attendance", label: "Feb 7 Attendance" },
  { key: "feb7_slot", label: "Feb 7 Time Slot" },
];

export const ExcelImportsPage: React.FC = () => {
  const qc = useQueryClient();

  const [selectedEventId, setSelectedEventId] = useState<string>("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [sheetName, setSheetName] = useState<string>("");
  const [headerRow, setHeaderRow] = useState<string>("");
  const [conflictStrategy, setConflictStrategy] = useState<"skip_conflicts" | "overwrite_with_audit">("skip_conflicts");
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [mappingDraft, setMappingDraft] = useState<Record<string, string | null>>({});
  const [showMapping, setShowMapping] = useState(false);
  const [rowFilter, setRowFilter] = useState<"all" | "errors" | "warnings" | "changes">("all");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const batchesQuery = useQuery({
    queryKey: ["import-batches"],
    queryFn: async () => (await apiClient.get<ImportBatchOut[]>("/imports")).data,
  });

  const previewMutation = useMutation({
    mutationFn: async (opts?: { sheetOverride?: string; headerOverride?: string }) => {
      if (!selectedFile) throw new Error("Choose an Excel file (.xlsx or .xlsm) first");
      const evId = selectedEventId || String(eventsQuery.data?.[0]?.id || "");
      if (!evId) throw new Error("No active event found. Configure Event Details in Settings first.");
      const formData = new FormData();
      formData.append("event_id", evId);
      const chosenSheet = opts?.sheetOverride !== undefined ? opts.sheetOverride : sheetName;
      const chosenHeader = opts?.headerOverride !== undefined ? opts.headerOverride : headerRow;
      if (chosenSheet) formData.append("sheet_name", chosenSheet);
      if (chosenHeader) formData.append("header_row", chosenHeader);
      formData.append("file", selectedFile);
      const res = await apiClient.post<ImportPreviewResponse>("/imports/preview", formData, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      return res.data;
    },
    onSuccess: (data) => {
      setPreview(data);
      setSheetName(data.selected_sheet);
      setHeaderRow(String(data.header_row));
      setMappingDraft(data.column_mapping);
      setErrorMsg(null);
      setSuccessMsg(null);
      qc.invalidateQueries({ queryKey: ["import-batches"] });
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const loadBatchMutation = useMutation({
    mutationFn: async (batchId: number) =>
      (await apiClient.get<ImportPreviewResponse>(`/imports/${batchId}`)).data,
    onSuccess: (data) => {
      setPreview(data);
      setSheetName(data.selected_sheet);
      setHeaderRow(String(data.header_row));
      setMappingDraft(data.column_mapping);
      setErrorMsg(null);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const remapMutation = useMutation({
    mutationFn: async () => {
      if (!preview) throw new Error("No active preview");
      return (
        await apiClient.post<ImportPreviewResponse>(`/imports/${preview.batch_id}/remap`, {
          column_mapping: mappingDraft,
        })
      ).data;
    },
    onSuccess: (data) => {
      setPreview(data);
      setErrorMsg(null);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const confirmMutation = useMutation({
    mutationFn: async () => {
      if (!preview) throw new Error("No active preview");
      return (
        await apiClient.post<ImportPreviewResponse>(`/imports/${preview.batch_id}/confirm`, {
          conflict_strategy: conflictStrategy,
        })
      ).data;
    },
    onSuccess: (data) => {
      setPreview(data);
      setErrorMsg(null);
      const s = data.summary;
      setSuccessMsg(
        `Import confirmed: ${s.applied_new ?? 0} added, ${s.applied_updated ?? 0} updated, ${s.skipped_unchanged ?? 0} unchanged, ${s.skipped_conflicts ?? 0} conflicts skipped, ${s.rejected_count ?? 0} rejected.`
      );
      invalidateHnaOperationalQueries(qc);
      qc.invalidateQueries({ queryKey: ["import-batches"] });
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const triggerBlobDownload = async (urlPath: string, filename: string) => {
    setErrorMsg(null);
    try {
      const resp = await apiClient.get(urlPath, { responseType: "blob" });
      const url = window.URL.createObjectURL(new Blob([resp.data]));
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setErrorMsg(extractErrorMessage(err));
    }
  };

  const missingRequiredFields = ["external_customer_id", "customer_name", "source"].filter(
    (f) => !mappingDraft[f]
  );

  const errorRows = preview ? preview.rows.filter((r) => r.errors.length > 0) : [];
  const warningRows = preview ? preview.rows.filter((r) => r.warnings.length > 0 && r.errors.length === 0) : [];
  const filteredRows = preview
    ? preview.rows.filter((r) => {
        if (rowFilter === "errors") return r.errors.length > 0;
        if (rowFilter === "warnings") return r.warnings.length > 0;
        if (rowFilter === "changes") return r.classification === "new" || r.classification === "updated";
        return true;
      })
    : [];

  return (
    <div className="space-y-4 sm:space-y-6">
      <PageHeader
        title="Excel Import"
        subtitle="Upload, preview, validate, remap columns, and sync master tracker sheets safely to PostgreSQL"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <Link
              to="/sheets-sync"
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-gold-600 hover:bg-gold-700 text-white rounded-md"
            >
              <RefreshCw className="w-4 h-4" /> Live Google Sheets Sync
            </Link>
            <Link
              to="/settings"
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 rounded-md hover:bg-slate-50"
            >
              <ArrowLeft className="w-4 h-4" /> Back to Settings
            </Link>
            <button
              type="button"
              onClick={() =>
                triggerBlobDownload("/imports/template/download?include_demo_rows=false", "PSM_HNI_Tracker_Template.xlsx")
              }
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 rounded-md hover:bg-slate-50"
            >
              <Download className="w-4 h-4" /> Blank Template
            </button>
          </div>
        }
      />

      {errorMsg && (
        <AlertBanner type="error" title="Unable to Process Excel File">
          {errorMsg}
        </AlertBanner>
      )}
      {successMsg && (
        <AlertBanner type="success" title="Import Synchronized to Database">
          {successMsg}
        </AlertBanner>
      )}

      {/* Step 1: Upload */}
      <Card title="1. Upload Excel Workbook" subtitle="Preview validates every row before anything is written to Supabase PostgreSQL">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
          <div>
            <label htmlFor="import-event-select" className="block text-xs font-medium text-slate-700 mb-1">
              Event
            </label>
            <select
              id="import-event-select"
              value={selectedEventId || String(eventsQuery.data?.[0]?.id || "")}
              onChange={(e) => setSelectedEventId(e.target.value)}
              className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
            >
              {eventsQuery.data?.map((ev) => (
                <option key={ev.id} value={ev.id}>
                  {ev.event_name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="import-file-input" className="block text-xs font-medium text-slate-700 mb-1">
              Excel File (.xlsx / .xlsm)
            </label>
            <input
              id="import-file-input"
              type="file"
              accept=".xlsx,.xlsm,.xls"
              onChange={(e) => {
                setSelectedFile(e.target.files?.[0] || null);
                setSheetName("");
                setHeaderRow("");
              }}
              className="w-full text-xs text-slate-700 file:mr-3 file:py-2.5 file:px-3 file:rounded-md file:border file:border-slate-300 file:text-xs file:bg-slate-50"
            />
          </div>
          <button
            type="button"
            disabled={!selectedFile || previewMutation.isPending}
            onClick={() => previewMutation.mutate({})}
            className="w-full min-h-[44px] inline-flex items-center justify-center gap-2 px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
          >
            <Upload className="w-4 h-4" />
            {previewMutation.isPending ? "Analyzing Workbook..." : "Preview File"}
          </button>
        </div>

        {preview && preview.detected_sheets.length > 0 && selectedFile && (
          <div className="mt-4 pt-3 border-t border-slate-200 grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
            <div>
              <label htmlFor="import-sheet-select" className="block text-xs font-medium text-slate-600 mb-1">
                Detected Worksheet ({preview.detected_sheets.length})
              </label>
              <select
                id="import-sheet-select"
                value={sheetName}
                onChange={(e) => setSheetName(e.target.value)}
                className="w-full min-h-[42px] px-3 py-1.5 border border-slate-300 rounded-md bg-white text-xs"
              >
                {preview.detected_sheets.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="import-header-row" className="block text-xs font-medium text-slate-600 mb-1">
                Header Row Number
              </label>
              <input
                id="import-header-row"
                type="number"
                min={1}
                max={200}
                value={headerRow}
                onChange={(e) => setHeaderRow(e.target.value)}
                className="w-full min-h-[42px] px-3 py-1.5 border border-slate-300 rounded-md bg-white text-xs"
              />
            </div>
            <button
              type="button"
              disabled={previewMutation.isPending}
              onClick={() => previewMutation.mutate({ sheetOverride: sheetName, headerOverride: headerRow })}
              className="min-h-[42px] px-3 py-1.5 text-xs font-medium border border-navy-900 text-navy-900 bg-white hover:bg-slate-50 rounded-md"
            >
              Re-scan Sheet &amp; Headers
            </button>
          </div>
        )}
      </Card>

      {preview && (
        <div className="space-y-4 sm:space-y-6">
          {/* Step 2 & 3 Summary KPIs */}
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
            <KpiCard label="New Customers" value={preview.summary.new_count} accent="emerald" />
            <KpiCard label="Updates" value={preview.summary.updated_count} accent="gold" />
            <KpiCard label="Unchanged" value={preview.summary.unchanged_count} accent="navy" />
            <KpiCard label="Warnings" value={preview.summary.warning_count} accent="amber" />
            <KpiCard label="Rejected / Errors" value={preview.summary.rejected_count} accent="amber" />
          </div>

          {missingRequiredFields.length > 0 && (
            <AlertBanner type="warning" title="Required Column Mapping Missing">
              Map these required fields before confirming: {missingRequiredFields.join(", ")}.
            </AlertBanner>
          )}

          {/* Workbook Structure & Validation Anomalies */}
          <Card
            title="2. Column Detection & Workbook Warnings"
            subtitle={`Sheet "${preview.selected_sheet}" · Header row ${preview.header_row} · ${preview.detected_columns.length} columns detected · ${preview.summary.total_non_empty_rows} non-empty rows`}
            actions={
              <div className="flex flex-wrap gap-2">
                {preview.status !== "confirmed" && (
                  <button
                    type="button"
                    onClick={() => setShowMapping((v) => !v)}
                    className="min-h-[38px] px-3 py-1.5 text-xs font-medium border border-navy-900 text-navy-900 bg-white hover:bg-slate-50 rounded-md"
                  >
                    {showMapping ? "Hide Column Mapping" : "Configure Column Mapping"}
                  </button>
                )}
                {(preview.summary.error_count > 0 || preview.summary.warning_count > 0) && (
                  <button
                    type="button"
                    onClick={() =>
                      triggerBlobDownload(
                        `/imports/${preview.batch_id}/errors?export=csv`,
                        `hna_import_issues_batch_${preview.batch_id}.csv`
                      )
                    }
                    className="min-h-[38px] inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-slate-300 text-navy-900 bg-white hover:bg-slate-50 rounded-md"
                  >
                    <Download className="w-3.5 h-3.5" /> Download Error Report
                  </button>
                )}
              </div>
            }
          >
            {preview.validation_anomalies.length === 0 ? (
              <p className="text-xs text-slate-600">
                No Excel data validation header anomalies detected on sheet "{preview.selected_sheet}".
              </p>
            ) : (
              <div className="space-y-2">
                {preview.validation_anomalies.map((a, idx) => (
                  <div key={idx} className="p-3 border border-amber-200 bg-amber-50/70 rounded-md text-xs flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 text-amber-700 shrink-0 mt-0.5" />
                    <div className="text-amber-900 leading-relaxed">{a.message}</div>
                  </div>
                ))}
              </div>
            )}

            {(errorRows.length > 0 || warningRows.length > 0) && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3 pt-3 border-t border-slate-100 text-xs">
                <div className="p-3 rounded-md border border-rose-200 bg-rose-50/50">
                  <div className="font-semibold text-rose-900 flex items-center gap-1.5">
                    <FileWarning className="w-4 h-4" /> Blocking Errors ({errorRows.length} rows rejected)
                  </div>
                  <p className="text-rose-800 mt-1">
                    Rows with invalid Cust IDs, missing required fields, duplicate Cust IDs, or non-numeric weights will not be imported.
                  </p>
                </div>
                <div className="p-3 rounded-md border border-amber-200 bg-amber-50/50">
                  <div className="font-semibold text-amber-900 flex items-center gap-1.5">
                    <AlertTriangle className="w-4 h-4" /> Non-Blocking Warnings ({warningRows.length} rows)
                  </div>
                  <p className="text-amber-800 mt-1">
                    Unmatched/ambiguous employee names, missing mobile numbers, or duplicate mobile alerts are preserved safely for admin review.
                  </p>
                </div>
              </div>
            )}
          </Card>

          {showMapping && preview.status !== "confirmed" && (
            <Card
              title="Adjust Column Mapping"
              subtitle="Reassign any Excel column to the PostgreSQL schema and re-validate"
              actions={
                <button
                  type="button"
                  disabled={remapMutation.isPending}
                  onClick={() => remapMutation.mutate()}
                  className="w-full sm:w-auto min-h-[40px] px-3 py-1.5 text-xs font-medium bg-navy-900 text-white rounded-md disabled:opacity-50"
                >
                  {remapMutation.isPending ? "Re-validating..." : "Apply Mapping & Re-check"}
                </button>
              }
            >
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 text-xs">
                {MAPPING_FIELDS.map((mf) => (
                  <div key={mf.key}>
                    <label className="block text-[11px] font-medium text-slate-600 mb-1">{mf.label}</label>
                    <select
                      value={mappingDraft[mf.key] || ""}
                      onChange={(e) => setMappingDraft({ ...mappingDraft, [mf.key]: e.target.value || null })}
                      className="w-full min-h-[42px] px-2.5 py-1.5 border border-slate-300 rounded-md bg-white"
                    >
                      <option value="">-- Not Used --</option>
                      {preview.detected_columns.map((c) => (
                        <option key={c.key} value={c.key}>
                          Column {c.column_letter}: {c.header}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </Card>
          )}

          {/* Step 3 & 4: Preview Rows, Filter & Confirm */}
          <Card
            title="3. Review Rows & Confirm Import"
            subtitle={`Employee attribution matched: ${preview.summary.employee_matched_count} matched · ${preview.summary.employee_ambiguous_count} ambiguous · ${preview.summary.employee_unmatched_count} unmatched`}
            actions={
              preview.status === "confirmed" ? (
                <StatusBadge label="Import Completed" variant="success" />
              ) : (
                <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
                  <select
                    aria-label="Conflict handling strategy"
                    value={conflictStrategy}
                    onChange={(e) =>
                      setConflictStrategy(e.target.value as "skip_conflicts" | "overwrite_with_audit")
                    }
                    className="min-h-[44px] px-3 py-2 text-xs border border-slate-300 rounded-md bg-white"
                  >
                    <option value="skip_conflicts">Skip Conflicting Names</option>
                    <option value="overwrite_with_audit">Overwrite Conflicts (Audit Logged)</option>
                  </select>
                  <button
                    type="button"
                    disabled={confirmMutation.isPending || preview.rows.length === 0 || missingRequiredFields.length > 0}
                    onClick={() => confirmMutation.mutate()}
                    className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-5 py-2 text-sm font-medium bg-emerald-700 hover:bg-emerald-800 text-white rounded-md disabled:opacity-50"
                  >
                    <CheckCircle2 className="w-4 h-4" />
                    {confirmMutation.isPending ? "Saving to PostgreSQL..." : "Confirm Import"}
                  </button>
                </div>
              )
            }
          >
            {preview.rows.length === 0 ? (
              <AlertBanner type="info" title="Blank Template File">
                No customer records were filled in this Excel file yet ({preview.summary.blank_rows_skipped} empty rows skipped).
              </AlertBanner>
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap gap-1.5">
                  {[
                    { id: "all", label: `All (${preview.rows.length})` },
                    { id: "changes", label: `New & Updates (${preview.summary.new_count + preview.summary.updated_count})` },
                    { id: "warnings", label: `Warnings (${warningRows.length})` },
                    { id: "errors", label: `Errors (${errorRows.length})` },
                  ].map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setRowFilter(tab.id as typeof rowFilter)}
                      className={`min-h-[36px] px-3 py-1 text-xs font-medium rounded border ${
                        rowFilter === tab.id
                          ? "bg-navy-900 text-white border-navy-900"
                          : "bg-white text-slate-700 border-slate-300"
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                <div className="space-y-2.5">
                  {filteredRows.map((r) => (
                    <div key={r.row_number} className="p-3.5 border border-slate-200 rounded-lg bg-slate-50/50 space-y-1.5 text-xs">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="text-sm font-semibold text-navy-900">
                            {r.customer_name || "(Missing Name)"} {r.external_customer_id ? `(${r.external_customer_id})` : ""}
                          </div>
                          <div className="text-slate-500">
                            Row {r.row_number} · {r.source || "No Source"} · Mobile: {r.mobile_number || "—"} · Inviter:{" "}
                            {r.matched_employee_name || r.original_inviter_name || "—"} ({r.employee_match_status})
                          </div>
                        </div>
                        <StatusBadge label={r.classification} variant={statusVariant(r.classification)} />
                      </div>
                      {r.errors.map((e, i) => (
                        <div key={i} className="text-rose-700 font-medium">
                          Error: {e.message}
                        </div>
                      ))}
                      {r.warnings.map((w, i) => (
                        <div key={i} className="text-amber-700">
                          Warning: {w.message}
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </Card>
        </div>
      )}

      {/* Step 5: Import Batch History */}
      <Card
        title="Import History"
        subtitle="Audit log of uploaded workbooks and confirmed PostgreSQL synchronizations"
        actions={
          <div className="flex items-center gap-2">
            <History className="w-4 h-4 text-gold-600" />
            <button
              type="button"
              onClick={() => batchesQuery.refetch()}
              className="min-h-[36px] px-2.5 py-1 text-xs font-medium border border-slate-300 rounded bg-white hover:bg-slate-50 inline-flex items-center gap-1"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${batchesQuery.isFetching ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>
        }
      >
        {batchesQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Import History">
            {extractErrorMessage(batchesQuery.error)}
          </AlertBanner>
        ) : (batchesQuery.data || []).length === 0 ? (
          <EmptyState
            title="No Excel imports recorded yet"
            description="Upload and preview your master HNI Invite Tracker workbook above to start syncing records."
          />
        ) : (
          <div className="space-y-2.5">
            {(batchesQuery.data || []).map((b) => (
              <div
                key={b.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 p-3 border border-slate-200 rounded-md bg-slate-50/50 text-xs"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-navy-900 truncate">{b.file_name}</span>
                    <StatusBadge label={b.status} variant={statusVariant(b.status)} />
                  </div>
                  <div className="text-slate-500 mt-0.5">
                    Sheet: {b.sheet_name} · New: {b.summary_stats.applied_new ?? b.summary_stats.new_count ?? 0} · Updated:{" "}
                    {b.summary_stats.applied_updated ?? b.summary_stats.updated_count ?? 0} · Rejected:{" "}
                    {b.summary_stats.rejected_count ?? 0}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => loadBatchMutation.mutate(b.id)}
                    className="min-h-[38px] px-3 py-1.5 font-medium border border-slate-300 rounded bg-white hover:bg-slate-100"
                  >
                    Inspect Batch
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      triggerBlobDownload(`/imports/${b.id}/errors?export=csv`, `hna_import_issues_batch_${b.id}.csv`)
                    }
                    className="min-h-[38px] px-3 py-1.5 font-medium border border-slate-300 rounded bg-white hover:bg-slate-100 inline-flex items-center gap-1"
                  >
                    <Download className="w-3.5 h-3.5" /> Issues CSV
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};
