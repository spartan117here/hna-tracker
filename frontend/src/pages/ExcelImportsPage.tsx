import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, CheckCircle2, Download, FileSpreadsheet, Upload } from "lucide-react";
import { Link } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { EventItem, ImportPreviewResponse } from "../types/api";
import { AlertBanner, Card, KpiCard, PageHeader, StatusBadge, statusVariant } from "../components/UI";

const MAPPING_FIELDS = [
  { key: "external_customer_id", label: "Customer ID" },
  { key: "customer_name", label: "Customer Name" },
  { key: "mobile_number", label: "Mobile Number" },
  { key: "customer_category", label: "Customer Category" },
  { key: "source", label: "Source / Branch" },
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
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [mappingDraft, setMappingDraft] = useState<Record<string, string | null>>({});
  const [showMapping, setShowMapping] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const previewMutation = useMutation({
    mutationFn: async () => {
      if (!selectedFile) throw new Error("Choose an Excel file (.xlsx) first");
      const evId = selectedEventId || String(eventsQuery.data?.[0]?.id || "");
      const formData = new FormData();
      formData.append("event_id", evId);
      formData.append("file", selectedFile);
      const res = await apiClient.post<ImportPreviewResponse>("/imports/preview", formData, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      return res.data;
    },
    onSuccess: (data) => {
      setPreview(data);
      setMappingDraft(data.column_mapping);
      setErrorMsg(null);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const remapMutation = useMutation({
    mutationFn: async () => {
      if (!preview) throw new Error("No active preview");
      return (await apiClient.post<ImportPreviewResponse>(`/imports/${preview.batch_id}/remap`, { column_mapping: mappingDraft })).data;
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
          conflict_strategy: "skip_conflicts",
        })
      ).data;
    },
    onSuccess: (data) => {
      setPreview(data);
      qc.invalidateQueries({ queryKey: ["customers"] });
      qc.invalidateQueries({ queryKey: ["invitations"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setErrorMsg(null);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const downloadSample = async (withDemoRows: boolean) => {
    const resp = await apiClient.get(`/imports/template/download?include_demo_rows=${withDemoRows}`, { responseType: "blob" });
    const url = window.URL.createObjectURL(new Blob([resp.data]));
    const a = document.createElement("a");
    a.href = url;
    a.download = withDemoRows ? "PSM_HNI_Tracker_Sample.xlsx" : "PSM_HNI_Tracker_Template.xlsx";
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  };

  return (
    <div>
      <PageHeader
        title="Excel Import"
        subtitle="Upload your HNI Invite Tracker Excel file to add or update customers safely"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <Link
              to="/settings"
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 rounded-md hover:bg-slate-50"
            >
              <ArrowLeft className="w-4 h-4" /> Back to Settings
            </Link>
            <button
              type="button"
              onClick={() => downloadSample(false)}
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 rounded-md hover:bg-slate-50"
            >
              <Download className="w-4 h-4" /> Blank Template
            </button>
          </div>
        }
      />

      {errorMsg && (
        <div className="mb-4">
          <AlertBanner type="error" title="Unable to Process Excel File">
            {errorMsg}
          </AlertBanner>
        </div>
      )}

      <Card title="1. Choose Excel File" className="mb-4 sm:mb-6">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Event</label>
            <select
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
            <label className="block text-xs font-medium text-slate-700 mb-1">Excel File (.xlsx)</label>
            <input
              type="file"
              accept=".xlsx,.xlsm"
              onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
              className="w-full text-xs text-slate-700 file:mr-3 file:py-2.5 file:px-3 file:rounded-md file:border file:border-slate-300 file:text-xs file:bg-slate-50"
            />
          </div>
          <button
            type="button"
            disabled={!selectedFile || previewMutation.isPending}
            onClick={() => previewMutation.mutate()}
            className="w-full min-h-[44px] inline-flex items-center justify-center gap-2 px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
          >
            <Upload className="w-4 h-4" />
            {previewMutation.isPending ? "Checking File..." : "Preview File"}
          </button>
        </div>
      </Card>

      {preview && (
        <div className="space-y-4 sm:space-y-6">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            <KpiCard label="New Customers" value={preview.summary.new_count} accent="emerald" />
            <KpiCard label="Updates" value={preview.summary.updated_count} accent="gold" />
            <KpiCard label="Already Up to Date" value={preview.summary.unchanged_count} accent="navy" />
            <KpiCard label="Skipped / Errors" value={preview.summary.rejected_count + preview.summary.conflicting_count} accent="amber" />
          </div>

          {preview.validation_anomalies.length > 0 && (
            <Card title="Workbook Warnings Found" subtitle="Please check these Excel column notes before confirming">
              <div className="space-y-2">
                {preview.validation_anomalies.map((a, idx) => (
                  <div key={idx} className="p-3 border border-amber-200 bg-amber-50/70 rounded-md text-xs flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 text-amber-700 shrink-0 mt-0.5" />
                    <div className="text-amber-900 leading-relaxed">{a.message}</div>
                  </div>
                ))}
              </div>
              {preview.status !== "confirmed" && (
                <button
                  type="button"
                  onClick={() => setShowMapping((v) => !v)}
                  className="mt-3 text-xs font-medium text-navy-900 underline"
                >
                  {showMapping ? "Hide Column Matching" : "Adjust Column Matching"}
                </button>
              )}
            </Card>
          )}

          {showMapping && preview.status !== "confirmed" && (
            <Card
              title="Match Excel Columns"
              actions={
                <button
                  type="button"
                  onClick={() => remapMutation.mutate()}
                  className="w-full sm:w-auto min-h-[40px] px-3 py-1.5 text-xs font-medium bg-white border border-navy-900 text-navy-900 rounded-md"
                >
                  Re-check File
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

          <Card
            title="2. Review & Confirm Import"
            actions={
              preview.status === "confirmed" ? (
                <StatusBadge label="Import Completed" variant="success" />
              ) : (
                <button
                  type="button"
                  disabled={confirmMutation.isPending}
                  onClick={() => confirmMutation.mutate()}
                  className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-5 py-2 text-sm font-medium bg-emerald-700 hover:bg-emerald-800 text-white rounded-md"
                >
                  <CheckCircle2 className="w-4 h-4" />
                  {confirmMutation.isPending ? "Saving Customers..." : "Confirm Import"}
                </button>
              )
            }
          >
            {preview.rows.length === 0 ? (
              <AlertBanner type="info" title="Blank Template File">
                No customer records were filled in this Excel file yet ({preview.summary.blank_rows_skipped} empty rows skipped).
              </AlertBanner>
            ) : (
              <div className="space-y-2.5">
                {preview.rows.map((r) => (
                  <div key={r.row_number} className="p-3.5 border border-slate-200 rounded-lg bg-slate-50/50 space-y-1.5 text-xs">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="text-sm font-semibold text-navy-900">
                          {r.customer_name || "(Missing Name)"}
                        </div>
                        <div className="text-slate-500">
                          Row {r.row_number} · {r.source || "No Source"} · Inviter: {r.original_inviter_name || "—"}
                        </div>
                      </div>
                      <StatusBadge label={r.classification} variant={statusVariant(r.classification)} />
                    </div>
                    {r.errors.map((e, i) => (
                      <div key={i} className="text-rose-700 font-medium">{e.message}</div>
                    ))}
                    {r.warnings.map((w, i) => (
                      <div key={i} className="text-amber-700">{w.message}</div>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      )}
    </div>
  );
};
