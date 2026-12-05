import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, CalendarDays, Download, FileSpreadsheet, KeyRound, LogOut, Upload } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { useAuth } from "../context/AuthContext";
import type { Branch, EventItem } from "../types/api";
import { AlertBanner, Card, PageHeader, StatusBadge } from "../components/UI";

export const SettingsPage: React.FC = () => {
  const { logout } = useAuth();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const [eventFeedback, setEventFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [branchFeedback, setBranchFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [pwFeedback, setPwFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [eventName, setEventName] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [eventYear, setEventYear] = useState("");
  const [isYearConfirmed, setIsYearConfirmed] = useState(false);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const branchesQuery = useQuery({
    queryKey: ["branches-settings"],
    queryFn: async () => (await apiClient.get<Branch[]>("/branches")).data,
  });

  const activeEvent = eventsQuery.data?.[0];

  useEffect(() => {
    if (activeEvent) {
      setEventName(activeEvent.event_name || "");
      setStartDate(activeEvent.start_date || "");
      setEndDate(activeEvent.end_date || "");
      setEventYear(activeEvent.event_year ? String(activeEvent.event_year) : "");
      setIsYearConfirmed(activeEvent.is_year_confirmed);
    }
  }, [activeEvent]);

  const updateEventMutation = useMutation({
    mutationFn: async () => {
      if (!activeEvent) throw new Error("No event found");
      return (
        await apiClient.patch(`/events/${activeEvent.id}`, {
          event_name: eventName.trim(),
          start_date: startDate || null,
          end_date: endDate || null,
          event_year: eventYear ? parseInt(eventYear, 10) : null,
          is_year_confirmed: isYearConfirmed,
        })
      ).data;
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["events"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setEventFeedback({ type: "success", text: "Event details saved." });
    },
    onError: (err) => setEventFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const toggleBranchMutation = useMutation({
    mutationFn: async (branch: Branch) =>
      (await apiClient.patch(`/branches/${branch.id}`, { is_participating: !branch.is_participating })).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["branches-settings"] });
      qc.invalidateQueries({ queryKey: ["branches-participating"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setBranchFeedback({ type: "success", text: "Participating branches updated." });
    },
    onError: (err) => setBranchFeedback({ type: "error", text: extractErrorMessage(err) }),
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

  const downloadFile = async (urlPath: string, filename: string) => {
    const resp = await apiClient.get(urlPath, { responseType: "blob" });
    const url = window.URL.createObjectURL(new Blob([resp.data]));
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  };

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  const participatingCount = (branchesQuery.data || []).filter((b) => b.is_participating).length;

  return (
    <div>
      <PageHeader
        title="Settings"
        subtitle="Manage event schedule, participating branches, Excel files, and your account"
      />

      <div className="space-y-5 max-w-3xl">
        {/* 1. Event Details */}
        <Card
          title="Event Details"
          subtitle="Update event name, dates, and confirmed year"
          actions={<CalendarDays className="w-4 h-4 text-gold-600" />}
        >
          {eventFeedback && (
            <div className="mb-3">
              <AlertBanner type={eventFeedback.type} title={eventFeedback.type === "success" ? "Saved" : "Error"}>
                {eventFeedback.text}
              </AlertBanner>
            </div>
          )}
          <div className="space-y-3">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Event Name</label>
              <input
                value={eventName}
                onChange={(e) => setEventName(e.target.value)}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Day 1 Date</label>
                <input
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Day 2 Date</label>
                <input
                  type="date"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Event Year</label>
                <input
                  type="number"
                  placeholder="e.g. 2027"
                  value={eventYear}
                  onChange={(e) => setEventYear(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
            </div>
            <label className="inline-flex items-center gap-2.5 text-sm text-slate-700 min-h-[36px]">
              <input
                type="checkbox"
                checked={isYearConfirmed}
                onChange={(e) => setIsYearConfirmed(e.target.checked)}
                className="w-4 h-4"
              />
              Event year confirmed by management
            </label>
            <button
              type="button"
              disabled={!activeEvent || updateEventMutation.isPending}
              onClick={() => updateEventMutation.mutate()}
              className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
            >
              {updateEventMutation.isPending ? "Saving..." : "Save Event Details"}
            </button>
          </div>
        </Card>

        {/* 2. Participating Branches */}
        <Card
          title="Participating Branches"
          subtitle={`${participatingCount} physical branches marked as participating ("Other marketing" is tracked as a source category)`}
          actions={<Building2 className="w-4 h-4 text-gold-600" />}
        >
          {branchFeedback && (
            <div className="mb-3">
              <AlertBanner type={branchFeedback.type} title={branchFeedback.type === "success" ? "Updated" : "Error"}>
                {branchFeedback.text}
              </AlertBanner>
            </div>
          )}
          <div className="space-y-2.5">
            {branchesQuery.data?.map((b) => (
              <div
                key={b.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 p-3 border border-slate-200 rounded-md bg-slate-50/60"
              >
                <div className="min-w-0">
                  <div className="text-sm font-medium text-navy-900">{b.branch_name}</div>
                  <div className="text-xs text-slate-500">{b.city || b.location || "Store branch"}</div>
                </div>
                <div className="flex items-center justify-between sm:justify-end gap-2">
                  <StatusBadge
                    label={b.is_participating ? "Participating" : "Not Participating"}
                    variant={b.is_participating ? "gold" : "neutral"}
                  />
                  <button
                    type="button"
                    onClick={() => toggleBranchMutation.mutate(b)}
                    className="min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100"
                  >
                    {b.is_participating ? "Remove" : "Include"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </Card>

        {/* 3. Excel Import / Export */}
        <Card
          title="Excel Import / Export"
          subtitle="Upload master customer sheets or download Excel files"
          actions={<FileSpreadsheet className="w-4 h-4 text-gold-600" />}
        >
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <Link
              to="/imports"
              className="min-h-[46px] inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
            >
              <Upload className="w-4 h-4 text-gold-400" />
              Import Excel Sheet
            </Link>
            <button
              type="button"
              onClick={() => downloadFile("/imports/template/download?include_demo_rows=false", "PSM_HNI_Tracker_Template.xlsx")}
              className="min-h-[46px] inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50 text-navy-900"
            >
              <Download className="w-4 h-4" />
              Blank Template
            </button>
            <button
              type="button"
              onClick={() => downloadFile("/reports/invitations?export=xlsx", "HNA_Invitations_Export.xlsx")}
              className="min-h-[46px] inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-medium border border-gold-400 text-gold-700 rounded-md bg-white hover:bg-gold-50"
            >
              <FileSpreadsheet className="w-4 h-4" />
              Export Invitations
            </button>
          </div>
        </Card>

        {/* 4. Account / Change Password */}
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

        {/* 5. Logout */}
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
