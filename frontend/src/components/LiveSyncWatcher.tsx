import React, { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { apiClient } from "../services/apiClient";
import type { LiveSyncRevision } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";

export const LiveSyncWatcher: React.FC<{ compact?: boolean }> = ({ compact = false }) => {
  const qc = useQueryClient();
  const prevRevisionRef = useRef<string | null>(null);

  const { data, isFetching, refetch } = useQuery({
    queryKey: ["sheets-live-revision"],
    queryFn: async () => {
      try {
        const res = await apiClient.get<LiveSyncRevision>("/sheets-sync/live-revision");
        return res.data;
      } catch {
        return null;
      }
    },
    retry: false,
    refetchInterval: (query) => {
      const sec = query.state.data?.poll_interval_seconds;
      return typeof sec === "number" && sec >= 5 ? sec * 1000 : 15000;
    },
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
  const lastSyncedLabel = data?.last_synced_at
    ? new Date(data.last_synced_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : null;

  const handleManualRefresh = () => {
    invalidateHnaOperationalQueries(qc);
    refetch();
  };

  if (compact) {
    return (
      <div className="flex items-center gap-1.5">
        <Link
          to="/sheets-sync"
          className="inline-flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-medium bg-navy-800 text-slate-200 border border-navy-700"
        >
          <span
            className={`w-2 h-2 rounded-full ${activeSources > 0 ? "bg-emerald-400" : "bg-amber-400"}`}
          />
          {activeSources > 0 ? (lastSyncedLabel ? `Synced ${lastSyncedLabel}` : "Live Sync") : "Sheets Sync"}
        </Link>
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
      <Link
        to="/sheets-sync"
        className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-navy-900 font-medium"
      >
        <span
          className={`w-2 h-2 rounded-full ${activeSources > 0 ? "bg-emerald-500" : "bg-amber-500"}`}
        />
        <span>
          {activeSources > 0
            ? `Google Sheets Live (${activeSources}) · ${lastSyncedLabel ? `Synced ${lastSyncedLabel}` : "Ready"}`
            : "Google Sheets Sync"}
        </span>
      </Link>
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
