import React, { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { LiveSyncRevision } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";

export const LiveSyncWatcher: React.FC<{ compact?: boolean }> = ({ compact = false }) => {
  const qc = useQueryClient();
  const prevRevisionRef = useRef<string | null>(null);

  const { data, isFetching, isError, error, refetch } = useQuery({
    queryKey: ["sheets-live-revision"],
    queryFn: async () => (await apiClient.get<LiveSyncRevision>("/sheets-sync/live-revision")).data,
    retry: 1,
    staleTime: 0,
    refetchInterval: (query) => {
      const sec = query.state.data?.poll_interval_seconds;
      return typeof sec === "number" && sec >= 15 ? sec * 1000 : 30000;
    },
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  const revision = typeof data?.revision === "string" ? data.revision : null;

  useEffect(() => {
    if (!revision) return;
    if (prevRevisionRef.current !== null && prevRevisionRef.current !== revision) {
      invalidateHnaOperationalQueries(qc);
    }
    prevRevisionRef.current = revision;
  }, [revision, qc]);

  const activeSources = typeof data?.active_sources_count === "number" ? data.active_sources_count : 0;
  const syncEnabled = Boolean(data?.sync_enabled);
  const snapshotRev = typeof data?.snapshot_revision === "number" ? data.snapshot_revision : 0;
  const syncErrorMsg = isError
    ? `Sync check failed: ${extractErrorMessage(error)}`
    : data?.last_error_message ||
      (data?.last_sync_status === "error" || data?.last_run_status === "error"
        ? "Latest background synchronization failed."
        : null);
  const hasError = Boolean(syncErrorMsg);

  const lastSyncedDate = data?.last_synced_at ? new Date(data.last_synced_at) : null;
  const lastSyncedShort = lastSyncedDate
    ? lastSyncedDate.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : null;
  const lastSyncedFull = lastSyncedDate ? lastSyncedDate.toLocaleString() : "Never synced";
  const revSuffix = snapshotRev > 0 ? ` · Snap #${snapshotRev}` : "";

  const handleManualRefresh = () => {
    invalidateHnaOperationalQueries(qc);
    refetch();
  };

  if (compact) {
    return (
      <div className="flex items-center gap-1.5" title={syncErrorMsg || `Last synced: ${lastSyncedFull}${revSuffix}`}>
        <div
          role="status"
          className={`inline-flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-medium border ${
            hasError
              ? "bg-rose-950 text-rose-200 border-rose-700"
              : "bg-navy-800 text-slate-200 border-navy-700"
          }`}
        >
          {hasError ? (
            <AlertTriangle className="w-3 h-3 text-rose-400 shrink-0" />
          ) : (
            <span
              className={`w-2 h-2 rounded-full ${
                activeSources > 0 && syncEnabled ? "bg-emerald-400" : "bg-amber-400"
              }`}
            />
          )}
          <span>
            {hasError
              ? "Sync Error"
              : activeSources > 0
              ? lastSyncedShort
                ? `Synced ${lastSyncedShort}`
                : "Auto-Sync"
              : "Awaiting Sync"}
          </span>
        </div>
        <button
          type="button"
          onClick={handleManualRefresh}
          aria-label="Refresh synchronized data"
          className="w-9 h-9 inline-flex items-center justify-center rounded text-slate-200 hover:bg-navy-800"
        >
          <RefreshCw className={`w-4 h-4 ${isFetching ? "animate-spin" : ""}`} />
        </button>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2.5 text-xs">
      <div
        role="status"
        title={syncErrorMsg || `Last synced: ${lastSyncedFull}${revSuffix}`}
        className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-full border font-medium max-w-md ${
          hasError
            ? "border-rose-300 bg-rose-50 text-rose-800"
            : "border-slate-200 bg-slate-50 text-navy-900"
        }`}
      >
        {hasError ? (
          <AlertTriangle className="w-3.5 h-3.5 text-rose-600 shrink-0" />
        ) : (
          <span
            className={`w-2 h-2 rounded-full shrink-0 ${
              activeSources > 0 && syncEnabled ? "bg-emerald-500" : "bg-amber-500"
            }`}
          />
        )}
        <span className="truncate">
          {hasError
            ? syncErrorMsg
            : activeSources > 0 && syncEnabled
            ? `Auto-Sync Active${revSuffix} · ${lastSyncedFull !== "Never synced" ? `Last synced ${lastSyncedFull}` : "Ready"}`
            : "Auto-Sync Pending"}
        </span>
      </div>
      <button
        type="button"
        onClick={handleManualRefresh}
        aria-label="Refresh synchronized data"
        className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border border-slate-200 text-slate-700 hover:bg-slate-100"
      >
        <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? "animate-spin" : ""}`} />
        Refresh
      </button>
    </div>
  );
};
