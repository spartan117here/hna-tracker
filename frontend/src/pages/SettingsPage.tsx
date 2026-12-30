import React, { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { KeyRound, LogOut, RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { useAuth } from "../context/AuthContext";
import type { LiveSyncRevision, WorksheetSnapshot } from "../types/api";
import { AlertBanner, Card, PageHeader, StatusBadge } from "../components/UI";

export const SettingsPage: React.FC = () => {
  const { logout } = useAuth();
  const navigate = useNavigate();

  const [pwFeedback, setPwFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");

  const liveRevQuery = useQuery({
    queryKey: ["sheets-live-revision"],
    queryFn: async () => (await apiClient.get<LiveSyncRevision>("/sheets-sync/live-revision")).data,
  });

  const snapshotQuery = useQuery({
    queryKey: ["sheets-snapshot"],
    queryFn: async () => (await apiClient.get<WorksheetSnapshot>("/sheets-sync/snapshot")).data,
  });

  const changePasswordMutation = useMutation({
    mutationFn: async () => {
      if (newPassword !== confirmPassword) {
        throw new Error("New password and confirmation do not match");
      }
      return (
        await apiClient.post("/auth/change-password", {
          current_password: currentPassword,
          new_password: newPassword,
        })
      ).data;
    },
    onSuccess: () => {
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPwFeedback({ type: "success", text: "Account password updated successfully." });
    },
    onError: (err) => setPwFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  const rev = liveRevQuery.data;
  const snap = snapshotQuery.data;
  const hasSyncError = Boolean(rev?.last_error_message || rev?.last_sync_status === "error");

  return (
    <div>
      <PageHeader
        title="Settings"
        subtitle="Synchronization infrastructure status and account security"
      />

      <div className="space-y-5 max-w-2xl">
        {/* 1. Google Sheets Live Mirror Status */}
        <Card
          title="Google Sheets Sync Status"
          subtitle="Automatic single-source-of-truth synchronization with Guest Tracker"
          actions={<RefreshCw className="w-4 h-4 text-gold-600" />}
        >
          {rev?.last_error_message && (
            <div className="mb-3">
              <AlertBanner type="warning" title="Latest Sync Issue">
                {rev.last_error_message}
              </AlertBanner>
            </div>
          )}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs bg-slate-50 p-3.5 rounded-md border border-slate-200">
            <div>
              <span className="text-slate-400 block">Connection Health</span>
              <div className="mt-1">
                <StatusBadge
                  label={hasSyncError ? "Sync Issue" : rev?.sync_enabled ? "Live Mirror Active" : "Paused"}
                  variant={hasSyncError ? "danger" : rev?.sync_enabled ? "success" : "neutral"}
                />
              </div>
            </div>
            <div>
              <span className="text-slate-400 block">Connected Worksheet</span>
              <span className="font-semibold text-navy-900 mt-1 block">
                {snap?.worksheet_name || "Guest Tracker"}
              </span>
            </div>
            <div>
              <span className="text-slate-400 block">Last Synced</span>
              <span className="font-medium text-navy-900 mt-1 block">
                {rev?.last_synced_at ? new Date(rev.last_synced_at).toLocaleString() : "Awaiting sync"}
              </span>
            </div>
            <div>
              <span className="text-slate-400 block">Last Checked</span>
              <span className="font-medium text-navy-900 mt-1 block">
                {rev?.last_checked_at
                  ? new Date(rev.last_checked_at).toLocaleString()
                  : rev?.last_synced_at
                  ? new Date(rev.last_synced_at).toLocaleString()
                  : "Pending check"}
              </span>
            </div>
            <div>
              <span className="text-slate-400 block">Live Auto-Refresh</span>
              <span className="font-medium text-navy-900 mt-1 block">
                Every {rev?.poll_interval_seconds ?? 8} seconds
              </span>
            </div>
            <div>
              <span className="text-slate-400 block">Instant Sheet Triggers</span>
              <span className="font-medium text-navy-900 mt-1 block">
                {(rev?.webhook_event_count ?? 0) > 0
                  ? `Active${rev?.last_webhook_at ? ` · ${new Date(rev.last_webhook_at).toLocaleString()}` : ""}`
                  : "Awaiting first sheet webhook"}
              </span>
            </div>
          </div>
        </Card>

        {/* 2. Account / Change Password */}
        <Card
          title="Account / Change Password"
          subtitle="Update the HNA Tracker shared login password"
          actions={<KeyRound className="w-4 h-4 text-gold-600" />}
        >
          {pwFeedback && (
            <div className="mb-3">
              <AlertBanner type={pwFeedback.type} title={pwFeedback.type === "success" ? "Password Updated" : "Error"}>
                {pwFeedback.text}
              </AlertBanner>
            </div>
          )}
          <div className="space-y-3">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Current Password</label>
              <input
                type="password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                placeholder="Enter current password"
              />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">New Password</label>
                <input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                  placeholder="At least 6 characters"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Confirm New Password</label>
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                  placeholder="Re-enter new password"
                />
              </div>
            </div>
            <button
              type="button"
              disabled={!currentPassword || newPassword.length < 6 || changePasswordMutation.isPending}
              onClick={() => changePasswordMutation.mutate()}
              className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
            >
              {changePasswordMutation.isPending ? "Updating..." : "Update Password"}
            </button>
          </div>
        </Card>

        {/* 3. Logout */}
        <Card title="Logout" subtitle="Sign out of this device">
          <button
            type="button"
            onClick={handleLogout}
            className="w-full sm:w-auto min-h-[46px] inline-flex items-center justify-center gap-2 px-6 py-2.5 text-sm font-medium bg-rose-700 hover:bg-rose-800 text-white rounded-md"
          >
            <LogOut className="w-4 h-4" />
            Logout of HNA Tracker
          </button>
        </Card>
      </div>
    </div>
  );
};
