import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  History,
  Play,
  RefreshCw,
  RotateCcw,
  Sheet,
} from "lucide-react";
import { Link } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type {
  EventItem,
  GoogleSheetsSyncStatus,
  SheetInspectResponse,
  SheetSyncRun,
  SheetSyncSource,
} from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { AlertBanner, Card, EmptyState, KpiCard, MobileModal, PageHeader, StatusBadge, statusVariant } from "../components/UI";

const ENTITY_FIELD_OPTIONS: Record<string, { key: string; label: string }[]> = {
  guest_tracker: [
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
    { key: "feb6_attendance", label: "Event Day 1 Attendance" },
    { key: "feb6_slot", label: "Event Day 1 Time Slot" },
    { key: "feb7_attendance", label: "Event Day 2 Attendance" },
    { key: "feb7_slot", label: "Event Day 2 Time Slot" },
  ],
  employees: [
    { key: "employee_code", label: "Employee Code *" },
    { key: "employee_name", label: "Employee Name *" },
    { key: "branch_code_or_name", label: "Branch Code or Name" },
    { key: "designation", label: "Designation" },
    { key: "mobile_number", label: "Mobile Number" },
    { key: "is_active", label: "Active Flag" },
  ],
  followups: [
    { key: "external_customer_id", label: "Customer ID *" },
    { key: "followup_type", label: "Follow-up Type *" },
    { key: "followup_date", label: "Follow-up Date *" },
    { key: "employee_name", label: "Employee Name" },
    { key: "response_status", label: "Response Status *" },
    { key: "remarks", label: "Remarks" },
  ],
  purchases: [
    { key: "invoice_number", label: "Invoice Number *" },
    { key: "invoice_date", label: "Invoice Date *" },
    { key: "purchasing_branch", label: "Purchasing Branch *" },
    { key: "external_customer_id", label: "Customer ID" },
    { key: "customer_name_raw", label: "Customer Name" },
    { key: "mobile_number_raw", label: "Mobile Number" },
    { key: "total_amount", label: "Total Amount *" },
    { key: "net_amount", label: "Net Amount" },
    { key: "gold_weight", label: "Gold Weight" },
    { key: "diamond_cts", label: "Diamond Carats" },
    { key: "silver_weight", label: "Silver Weight" },
  ],
  custom: [],
};

export const GoogleSheetsSyncPage: React.FC = () => {
  const qc = useQueryClient();

  const [spreadsheetId, setSpreadsheetId] = useState("");
  const [worksheetName, setWorksheetName] = useState("");
  const [entityType, setEntityType] = useState<SheetSyncSource["entity_type"]>("guest_tracker");
  const [headerRowOverride, setHeaderRowOverride] = useState("");
  const [sourceName, setSourceName] = useState("");
  const [selectedEventId, setSelectedEventId] = useState("");
  const [conflictPolicy, setConflictPolicy] = useState<"preserve_manual" | "sheet_wins">("preserve_manual");
  const [deletionPolicy, setDeletionPolicy] = useState<"soft_deactivate" | "flag_reconciliation" | "ignore">("soft_deactivate");

  const [inspected, setInspected] = useState<SheetInspectResponse | null>(null);
  const [mappingDraft, setMappingDraft] = useState<Record<string, string | null>>({});
  const [activePreviewRun, setActivePreviewRun] = useState<SheetSyncRun | null>(null);
  const [selectedRunDetail, setSelectedRunDetail] = useState<SheetSyncRun | null>(null);
  const [selectedSourceId, setSelectedSourceId] = useState<number | null>(null);

  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const statusQuery = useQuery({
    queryKey: ["sheets-sync-status"],
    queryFn: async () => (await apiClient.get<GoogleSheetsSyncStatus>("/sheets-sync/status")).data,
  });

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const runsQuery = useQuery({
    queryKey: ["sheets-sync-runs", selectedSourceId],
    enabled: selectedSourceId !== null,
    queryFn: async () =>
      (await apiClient.get<SheetSyncRun[]>(`/sheets-sync/sources/${selectedSourceId}/runs`)).data,
  });

  const inspectMutation = useMutation({
    mutationFn: async (wsOverride?: string) => {
      const sid = spreadsheetId.trim();
      if (!sid) throw new Error("Enter your Google Spreadsheet ID first.");
      return (
        await apiClient.post<SheetInspectResponse>("/sheets-sync/inspect", {
          spreadsheet_id: sid,
          worksheet_name: wsOverride !== undefined ? wsOverride || null : worksheetName.trim() || null,
          entity_type: entityType,
          header_row_index: headerRowOverride ? Number(headerRowOverride) : null,
        })
      ).data;
    },
    onSuccess: (data) => {
      setInspected(data);
      setWorksheetName(data.selected_worksheet);
      setHeaderRowOverride(String(data.detected_header_row));
      setMappingDraft(data.suggested_mapping);
      if (!sourceName.trim()) {
        setSourceName(`${data.spreadsheet_title || "Google Sheet"} — ${data.selected_worksheet}`);
      }
      setErrorMsg(null);
      setSuccessMsg(
        `Inspected "${data.selected_worksheet}": detected ${data.total_non_empty_rows} rows (header row ${data.detected_header_row}).`
      );
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const createSourceMutation = useMutation({
    mutationFn: async () => {
      if (!inspected) throw new Error("Inspect a Google Spreadsheet before saving a sync connection.");
      const evId = selectedEventId || String(eventsQuery.data?.[0]?.id || "");
      return (
        await apiClient.post<SheetSyncSource>("/sheets-sync/sources", {
          name: sourceName.trim() || `${inspected.spreadsheet_title} — ${inspected.selected_worksheet}`,
          event_id: evId ? Number(evId) : null,
          spreadsheet_id: inspected.spreadsheet_id,
          worksheet_name: inspected.selected_worksheet,
          entity_type: entityType,
          header_row_index: Number(headerRowOverride || inspected.detected_header_row),
          data_start_row: Number(headerRowOverride || inspected.detected_header_row) + 1,
          column_mapping: mappingDraft,
          sync_enabled: true,
          conflict_policy: conflictPolicy,
          deletion_policy: deletionPolicy,
        })
      ).data;
    },
    onSuccess: (created) => {
      setErrorMsg(null);
      setSelectedSourceId(created.id);
      setSuccessMsg(`Saved sync source "${created.name}". Run Initial Sync Preview before approving live writes.`);
      invalidateHnaOperationalQueries(qc);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const previewMutation = useMutation({
    mutationFn: async (srcId: number) =>
      (await apiClient.post<SheetSyncRun>(`/sheets-sync/sources/${srcId}/initial-preview`)).data,
    onSuccess: (run) => {
      setActivePreviewRun(run);
      setSelectedSourceId(run.sync_source_id);
      setErrorMsg(null);
      setSuccessMsg(
        `Initial preview ready: ${run.rows_inserted} new, ${run.rows_updated} updates, ${run.rows_failed} errors.`
      );
      invalidateHnaOperationalQueries(qc);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const approveMutation = useMutation({
    mutationFn: async (srcId: number) =>
      (await apiClient.post<SheetSyncRun>(`/sheets-sync/sources/${srcId}/initial-approve`)).data,
    onSuccess: (run) => {
      setActivePreviewRun(null);
      setSelectedSourceId(run.sync_source_id);
      setErrorMsg(null);
      setSuccessMsg(
        `Initial synchronization completed: ${run.rows_inserted} added, ${run.rows_updated} updated, ${run.rows_failed} failed.`
      );
      invalidateHnaOperationalQueries(qc);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const reconcileMutation = useMutation({
    mutationFn: async (srcId: number) =>
      (await apiClient.post<SheetSyncRun>(`/sheets-sync/sources/${srcId}/reconcile`)).data,
    onSuccess: (run) => {
      setSelectedSourceId(run.sync_source_id);
      setErrorMsg(null);
      setSuccessMsg(
        `Reconciliation completed: ${run.rows_inserted} inserted, ${run.rows_updated} updated, ${run.rows_soft_deactivated} soft-deactivated.`
      );
      invalidateHnaOperationalQueries(qc);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const retryMutation = useMutation({
    mutationFn: async (srcId: number) =>
      (await apiClient.post<SheetSyncRun>(`/sheets-sync/sources/${srcId}/retry-failed`)).data,
    onSuccess: (run) => {
      setSelectedSourceId(run.sync_source_id);
      setErrorMsg(null);
      setSuccessMsg(
        `Retry completed: ${run.rows_inserted + run.rows_updated} recovered, ${run.rows_failed} still failing.`
      );
      invalidateHnaOperationalQueries(qc);
    },
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const loadRunDetailMutation = useMutation({
    mutationFn: async (runId: number) => (await apiClient.get<SheetSyncRun>(`/sheets-sync/runs/${runId}`)).data,
    onSuccess: (run) => setSelectedRunDetail(run),
    onError: (err) => setErrorMsg(extractErrorMessage(err)),
  });

  const statusData = statusQuery.data;
  const fieldsForEntity = ENTITY_FIELD_OPTIONS[entityType] || [];

  return (
    <div className="space-y-4 sm:space-y-6">
      <PageHeader
        title="Google Sheets Real-Time Sync"
        subtitle="Connect live Google Sheets, preview & approve initial sync, inspect change logs, and run safety reconciliation"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <Link
              to="/settings"
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 rounded-md hover:bg-slate-50"
            >
              <ArrowLeft className="w-4 h-4" /> Settings
            </Link>
            <button
              type="button"
              onClick={() => statusQuery.refetch()}
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-white border border-slate-300 rounded-md hover:bg-slate-50"
            >
              <RefreshCw className={`w-4 h-4 ${statusQuery.isFetching ? "animate-spin" : ""}`} /> Refresh Status
            </button>
          </div>
        }
      />

      {errorMsg && (
        <AlertBanner type="error" title="Synchronization Error">
          {errorMsg}
        </AlertBanner>
      )}
      {successMsg && (
        <AlertBanner type="success" title="Synchronization Update">
          {successMsg}
        </AlertBanner>
      )}

      {/* Backend Configuration Readiness */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <KpiCard
          label="Service Account"
          value={statusData?.service_account_configured ? "Connected" : "Needs Setup"}
          sublabel={statusData?.service_account_hint || "Set GOOGLE_SERVICE_ACCOUNT_JSON"}
        />
        <KpiCard
          label="Webhook Secret"
          value={statusData?.webhook_secret_configured ? "Configured" : "Not Set"}
          sublabel="Verifies Google Apps Script triggers"
        />
        <KpiCard
          label="Connected Sheets"
          value={statusData?.active_sources_count ?? 0}
          sublabel={statusData?.sync_enabled ? "Auto-reconciler active" : "Scheduler paused"}
        />
        <KpiCard
          label="Last Sync"
          value={
            statusData?.last_synced_at
              ? new Date(statusData.last_synced_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
              : "Never"
          }
          sublabel={statusData?.last_run_status ? `Status: ${statusData.last_run_status}` : "Awaiting initial sync"}
        />
      </div>

      {/* Step 1: Inspect & Connect Live Google Spreadsheet */}
      <Card
        title="1. Inspect & Connect Google Spreadsheet"
        subtitle="Inspect actual live headers and sample rows before saving any mapping"
        actions={<Sheet className="w-4 h-4 text-gold-600" />}
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Google Spreadsheet ID *</label>
              <input
                value={spreadsheetId}
                onChange={(e) => setSpreadsheetId(e.target.value)}
                placeholder="Paste ID from docs.google.com/spreadsheets/d/..."
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Sheet Purpose</label>
              <select
                value={entityType}
                onChange={(e) => setEntityType(e.target.value as SheetSyncSource["entity_type"])}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
              >
                <option value="guest_tracker">Guest Tracker (Customers, Invites & Attendance)</option>
                <option value="employees">Employees Master</option>
                <option value="followups">Follow-ups Log</option>
                <option value="purchases">ERP Purchases</option>
                <option value="custom">Custom / Other Sheet</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Header Row (Optional)</label>
              <input
                type="number"
                min={1}
                value={headerRowOverride}
                onChange={(e) => setHeaderRowOverride(e.target.value)}
                placeholder="Auto-detect (e.g. 23 or 1)"
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md text-sm"
              />
            </div>
          </div>

          <button
            type="button"
            disabled={inspectMutation.isPending}
            onClick={() => inspectMutation.mutate(undefined)}
            className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-2 px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${inspectMutation.isPending ? "animate-spin" : ""}`} />
            {inspectMutation.isPending ? "Reading Live Sheet..." : "Inspect Live Spreadsheet"}
          </button>

          {inspected && (
            <div className="space-y-4 pt-3 border-t border-slate-200">
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Worksheet Tab</label>
                  <select
                    value={worksheetName}
                    onChange={(e) => {
                      setWorksheetName(e.target.value);
                      inspectMutation.mutate(e.target.value);
                    }}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
                  >
                    {inspected.worksheets.map((w) => (
                      <option key={w.title} value={w.title}>
                        {w.title} ({w.row_count} rows)
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Event Target</label>
                  <select
                    value={selectedEventId || String(eventsQuery.data?.[0]?.id || "")}
                    onChange={(e) => setSelectedEventId(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
                  >
                    {eventsQuery.data?.map((ev) => (
                      <option key={ev.id} value={ev.id}>
                        {ev.event_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Conflict Policy</label>
                  <select
                    value={conflictPolicy}
                    onChange={(e) => setConflictPolicy(e.target.value as "preserve_manual" | "sheet_wins")}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
                  >
                    <option value="preserve_manual">Preserve manual DB edits (Recommended)</option>
                    <option value="sheet_wins">Google Sheet always overwrites</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Deleted Row Handling</label>
                  <select
                    value={deletionPolicy}
                    onChange={(e) =>
                      setDeletionPolicy(e.target.value as "soft_deactivate" | "flag_reconciliation" | "ignore")
                    }
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
                  >
                    <option value="soft_deactivate">Soft-deactivate (preserve purchase/audit history)</option>
                    <option value="flag_reconciliation">Flag in reconciliation log</option>
                    <option value="ignore">Keep DB record unchanged</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Connection Name</label>
                <input
                  value={sourceName}
                  onChange={(e) => setSourceName(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md text-sm"
                />
              </div>

              {fieldsForEntity.length > 0 && (
                <div>
                  <h4 className="text-xs font-semibold text-navy-900 uppercase tracking-wide mb-2">
                    Column Mapping ({inspected.columns.length} sheet columns detected)
                  </h4>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                    {fieldsForEntity.map((f) => (
                      <div key={f.key} className="bg-slate-50 p-2.5 rounded border border-slate-200">
                        <label className="block text-[11px] font-medium text-slate-600 mb-1">{f.label}</label>
                        <select
                          value={mappingDraft[f.key] || ""}
                          onChange={(e) => setMappingDraft({ ...mappingDraft, [f.key]: e.target.value || null })}
                          className="w-full min-h-[40px] px-2 border border-slate-300 rounded bg-white text-xs"
                        >
                          <option value="">-- Not mapped --</option>
                          {inspected.columns.map((c) => (
                            <option key={c.key} value={c.key}>
                              Col {c.column_letter}: {c.header}
                            </option>
                          ))}
                        </select>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <button
                type="button"
                disabled={createSourceMutation.isPending}
                onClick={() => createSourceMutation.mutate()}
                className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-2 px-5 py-2 text-sm font-medium bg-gold-600 hover:bg-gold-700 text-white rounded-md disabled:opacity-50"
              >
                <CheckCircle2 className="w-4 h-4" />
                {createSourceMutation.isPending ? "Saving..." : "Save Google Sheet Connection"}
              </button>
            </div>
          )}
        </div>
      </Card>

      {/* Step 2: Connected Sheets & Initial Sync Approval / Live Controls */}
      <Card
        title="2. Connected Google Sheets"
        subtitle="Preview initial full sync, approve continuous updates, reconcile missing rows, or retry errors"
      >
        {!statusData?.sources.length ? (
          <EmptyState
            title="No Google Sheets Connected Yet"
            description="Inspect your spreadsheet above using its Spreadsheet ID after sharing it with the configured Google Service Account."
          />
        ) : (
          <div className="space-y-3">
            {statusData.sources.map((src) => (
              <div
                key={src.id}
                className="p-3.5 rounded-lg border border-slate-200 bg-white flex flex-col lg:flex-row lg:items-center justify-between gap-3"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-sm text-navy-900">{src.name}</span>
                    <StatusBadge
                      label={src.initial_sync_approved ? src.last_sync_status : "Awaiting Initial Approval"}
                      variant={
                        src.initial_sync_approved
                          ? statusVariant(src.last_sync_status === "synced" ? "confirmed" : "warning")
                          : "warning"
                      }
                    />
                  </div>
                  <div className="text-xs text-slate-500 break-all">
                    Tab: <strong>{src.worksheet_name}</strong> · Type: {src.entity_type} · Webhooks received:{" "}
                    {src.webhook_event_count}
                    {src.last_synced_at && ` · Last sync: ${new Date(src.last_synced_at).toLocaleString()}`}
                  </div>
                  {src.last_error_message && (
                    <div className="text-xs text-rose-700 flex items-center gap-1">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      {src.last_error_message}
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap gap-2 shrink-0">
                  <button
                    type="button"
                    disabled={previewMutation.isPending}
                    onClick={() => previewMutation.mutate(src.id)}
                    className="min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md hover:bg-slate-50"
                  >
                    {src.initial_sync_approved ? "Preview Diff" : "1. Initial Preview"}
                  </button>
                  {!src.initial_sync_approved ? (
                    <button
                      type="button"
                      disabled={approveMutation.isPending}
                      onClick={() => approveMutation.mutate(src.id)}
                      className="min-h-[40px] inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-navy-900 text-white rounded-md hover:bg-navy-800"
                    >
                      <Play className="w-3.5 h-3.5 text-gold-400" />
                      2. Approve Initial Sync
                    </button>
                  ) : (
                    <>
                      <button
                        type="button"
                        disabled={reconcileMutation.isPending}
                        onClick={() => reconcileMutation.mutate(src.id)}
                        className="min-h-[40px] inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-navy-900 text-white rounded-md hover:bg-navy-800"
                      >
                        <RefreshCw className="w-3.5 h-3.5 text-gold-400" />
                        Reconcile Now
                      </button>
                      <button
                        type="button"
                        disabled={retryMutation.isPending}
                        onClick={() => retryMutation.mutate(src.id)}
                        className="min-h-[40px] inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-amber-400 text-amber-800 rounded-md hover:bg-amber-50"
                      >
                        <RotateCcw className="w-3.5 h-3.5" />
                        Retry Failed
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelectedSourceId(src.id)}
                    className="min-h-[40px] inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md hover:bg-slate-50"
                  >
                    <History className="w-3.5 h-3.5" /> Logs
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Initial Sync Preview Summary */}
      {activePreviewRun && (
        <Card
          title="Initial Sync Preview Summary"
          subtitle="Verify proposed counts and validation checks before writing to PostgreSQL"
        >
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2.5 mb-4">
            <KpiCard label="Scanned" value={activePreviewRun.rows_scanned} />
            <KpiCard label="To Insert" value={activePreviewRun.rows_inserted} />
            <KpiCard label="To Update" value={activePreviewRun.rows_updated} />
            <KpiCard label="Unchanged" value={activePreviewRun.rows_unchanged} />
            <KpiCard label="Soft-Deactivate" value={activePreviewRun.rows_soft_deactivated} />
            <KpiCard label="Errors" value={activePreviewRun.rows_failed} />
          </div>
          <button
            type="button"
            disabled={approveMutation.isPending}
            onClick={() => approveMutation.mutate(activePreviewRun.sync_source_id)}
            className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-2 px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
          >
            <CheckCircle2 className="w-4 h-4 text-gold-400" />
            Approve & Execute Initial Full Sync
          </button>
        </Card>
      )}

      {/* Sync Run History */}
      {selectedSourceId !== null && (
        <Card title="Synchronization Run History" subtitle={`Source #${selectedSourceId} audit timeline`}>
          {!runsQuery.data?.length ? (
            <EmptyState title="No Runs Yet" description="Run an initial preview to record the first sync check." />
          ) : (
            <div className="space-y-2">
              {runsQuery.data.map((run) => (
                <div
                  key={run.id}
                  className="p-3 rounded-md border border-slate-200 bg-slate-50 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-navy-900">
                        Run #{run.id} · {run.run_type}
                      </span>
                      <StatusBadge label={run.status} variant={statusVariant(run.status === "completed" ? "confirmed" : "warning")} />
                      <span className="text-slate-500">via {run.trigger_source}</span>
                    </div>
                    <div className="text-slate-600 mt-0.5">
                      +{run.rows_inserted} new · ~{run.rows_updated} updated · ={run.rows_unchanged} unchanged · -
                      {run.rows_soft_deactivated} deactivated · !{run.rows_failed} failed
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => loadRunDetailMutation.mutate(run.id)}
                    className="min-h-[38px] px-3 py-1 bg-white border border-slate-300 rounded font-medium hover:bg-slate-100 self-start sm:self-auto"
                  >
                    Row Details
                  </button>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}

      {selectedRunDetail && (
        <MobileModal
          title={`Sync Run #${selectedRunDetail.id} Details`}
          subtitle={`${selectedRunDetail.run_type} · ${selectedRunDetail.status}`}
          onClose={() => setSelectedRunDetail(null)}
        >
          <div className="space-y-2 max-h-[60vh] overflow-y-auto text-xs">
            {(selectedRunDetail.row_logs || []).length === 0 ? (
              <p className="text-slate-500">No individual row exceptions or logs recorded in this run.</p>
            ) : (
              (selectedRunDetail.row_logs || []).map((log) => (
                <div key={log.id} className="p-2.5 border border-slate-200 rounded bg-slate-50">
                  <div className="flex justify-between gap-2 font-semibold text-navy-900">
                    <span>
                      Row {log.sheet_row_number} {log.business_key ? `(${log.business_key})` : ""}
                    </span>
                    <StatusBadge
                      label={log.action}
                      variant={log.action === "failed" ? "danger" : log.action === "conflict_skipped" ? "warning" : "navy"}
                    />
                  </div>
                  {log.message && <p className="text-slate-600 mt-1">{log.message}</p>}
                </div>
              ))
            )}
          </div>
        </MobileModal>
      )}
    </div>
  );
};
