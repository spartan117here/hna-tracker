import React, { useEffect } from "react";
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { LiveSyncRevision } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";

interface ClientSyncCacheState {
  etag: string | null;
  lastSeenRevision: string | null;
}

const clientSyncStateMap = new WeakMap<QueryClient, ClientSyncCacheState>();

function getClientSyncState(qc: QueryClient): ClientSyncCacheState {
  let entry = clientSyncStateMap.get(qc);
  if (!entry) {
    entry = { etag: null, lastSeenRevision: null };
    clientSyncStateMap.set(qc, entry);
  }
  return entry;
}

export function resetClientSyncEtag(qc: QueryClient): void {
  const state = getClientSyncState(qc);
  state.etag = null;
}

function readHeaderValue(headers: unknown, key: string): string | null {
  if (!headers || typeof headers !== "object") return null;
  const h = headers as Record<string, unknown> & { get?: (k: string) => string | null };
  if (typeof h.get === "function") {
    const val = h.get(key);
    if (val) return String(val);
  }
  const matchKey = Object.keys(h).find((k) => k.toLowerCase() === key.toLowerCase());
  return matchKey && h[matchKey] ? String(h[matchKey]) : null;
}

export const LiveSyncWatcher: React.FC<{ compact?: boolean; headless?: boolean }> = ({
  compact = false,
  headless = false,
}) => {
  const qc = useQueryClient();
  const syncState = getClientSyncState(qc);

  const { data, isFetching, isError, error, refetch } = useQuery({
    queryKey: ["sheets-live-revision"],
    queryFn: async () => {
      const state = getClientSyncState(qc);
      const cachedPayload = qc.getQueryData<LiveSyncRevision>(["sheets-live-revision"]);
      const headers: Record<string, string> = {};
      if (state.etag && cachedPayload) {
        headers["If-None-Match"] = state.etag;
      }

      const resp = await apiClient.get<LiveSyncRevision>("/sheets-sync/live-revision", {
        headers: Object.keys(headers).length > 0 ? headers : undefined,
        validateStatus: (statusCode) => (statusCode >= 200 && statusCode < 300) || statusCode === 304,
      });

      if (resp && resp.status === 304 && cachedPayload) {
        return cachedPayload;
      }

      const payload = resp?.data ?? (resp as unknown as LiveSyncRevision);
      const nextEtag =
        readHeaderValue(resp?.headers, "etag") || (payload?.revision ? `"${payload.revision}"` : null);
      if (nextEtag) {
        state.etag = nextEtag;
      }
      return payload;
    },
    retry: 1,
    staleTime: 0,
    refetchInterval: (query) => {
      const sec = query.state.data?.poll_interval_seconds;
      return typeof sec === "number" && sec >= 5 && sec <= 10 ? sec * 1000 : 8000;
    },
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  const revision = typeof data?.revision === "string" ? data.revision : null;

  useEffect(() => {
    if (!revision) return;
    if (syncState.lastSeenRevision !== null && syncState.lastSeenRevision !== revision) {
      invalidateHnaOperationalQueries(qc);
    }
    syncState.lastSeenRevision = revision;
  }, [revision, qc, syncState]);

  const activeSources = typeof data?.active_sources_count === "number" ? data.active_sources_count : 0;
  const syncEnabled = Boolean(data?.sync_enabled);
  const syncErrorMsg = isError
    ? `Sync check failed: ${extractErrorMessage(error)}`
    : data?.last_error_message ||
      (data?.last_sync_status === "error" || data?.last_run_status === "error"
        ? "Latest synchronization check encountered an error."
        : null);
  const hasError = Boolean(syncErrorMsg);

  const lastSyncedDate = data?.last_synced_at ? new Date(data.last_synced_at) : null;
  const lastCheckedDate = data?.last_checked_at ? new Date(data.last_checked_at) : null;
  const lastSyncedShort = lastSyncedDate
    ? lastSyncedDate.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : null;
  const lastSyncedFull = lastSyncedDate ? lastSyncedDate.toLocaleString() : "Awaiting first sync";
  const lastCheckedFull = lastCheckedDate ? lastCheckedDate.toLocaleString() : null;
  const tooltipText =
    syncErrorMsg ||
    `Last Synced: ${lastSyncedFull}${lastCheckedFull ? ` · Last Checked: ${lastCheckedFull}` : ""}`;

  const handleManualRefresh = () => {
    syncState.etag = null;
    invalidateHnaOperationalQueries(qc);
    refetch();
  };

  if (headless) {
    if (!hasError) return null;
    return (
      <div
        role="status"
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border border-rose-300 bg-rose-50 text-rose-800 text-xs font-medium max-w-xs"
        title={tooltipText}
      >
        <AlertTriangle className="w-3.5 h-3.5 text-rose-600 shrink-0" />
        <span className="truncate">{syncErrorMsg}</span>
      </div>
    );
  }

  if (compact) {
    return (
      <div className="flex items-center gap-1.5" title={tooltipText}>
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
                : "Live Sync"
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
        title={tooltipText}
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
            ? `Live Sync · ${lastSyncedShort ? `Last Synced ${lastSyncedFull}` : "Connected"}`
            : "Live Sync Pending"}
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
