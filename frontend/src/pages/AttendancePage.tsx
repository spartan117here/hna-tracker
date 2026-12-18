import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckSquare, RefreshCw, Search } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { EventItem, Invitation } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { fetchPagedSearch } from "../utils/paginatedFetch";
import { AlertBanner, Card, EmptyState, KpiCard, PageHeader, StatusBadge, statusVariant } from "../components/UI";

interface AttendanceRow {
  id: number;
  invitation_id: number;
  customer_name: string;
  source: string;
  inviting_employee_name?: string | null;
  inviting_branch_name?: string | null;
  event_date: string;
  attendance_status: string;
  time_slot?: string | null;
}

export const AttendancePage: React.FC = () => {
  const qc = useQueryClient();

  const [search, setSearch] = useState("");
  const [dateFilter, setDateFilter] = useState("");
  const [slotFilter, setSlotFilter] = useState("");
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [showForm, setShowForm] = useState(false);
  const [invSearch, setInvSearch] = useState("");
  const [formState, setFormState] = useState({
    invitation_id: "",
    event_date: "2027-02-06",
    attendance_status: "Attended",
    time_slot: "Morning",
  });

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const activeEvent = eventsQuery.data?.[0];
  const d1 = activeEvent?.start_date || "2027-02-06";
  const d2 = activeEvent?.end_date || "2027-02-07";

  const attendanceQuery = useQuery({
    queryKey: ["attendance", dateFilter, slotFilter],
    queryFn: async () => {
      const p = new URLSearchParams();
      if (dateFilter) p.set("event_date", dateFilter);
      if (slotFilter) p.set("time_slot", slotFilter);
      return (await apiClient.get<AttendanceRow[]>(`/attendance?${p.toString()}`)).data;
    },
  });

  const invitationsQuery = useQuery({
    queryKey: ["invitations-for-attendance", invSearch.trim()],
    enabled: showForm,
    queryFn: async () =>
      fetchPagedSearch<Invitation>("/invitations", {
        search: invSearch,
        page: 1,
        pageSize: 100,
      }),
  });

  const upsertMutation = useMutation({
    mutationFn: async () =>
      (
        await apiClient.put("/attendance", {
          invitation_id: parseInt(formState.invitation_id, 10),
          event_date: formState.event_date,
          attendance_status: formState.attendance_status,
          time_slot: formState.time_slot || null,
        })
      ).data,
    onSuccess: () => {
      invalidateHnaOperationalQueries(qc);
      setShowForm(false);
      setFeedback({ type: "success", text: "Attendance updated." });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const rows = (attendanceQuery.data || []).filter((r) =>
    !search.trim() ? true : r.customer_name.toLowerCase().includes(search.trim().toLowerCase())
  );
  const d1Attended = (attendanceQuery.data || []).filter((r) => r.event_date === d1 && r.attendance_status === "Attended").length;
  const d2Attended = (attendanceQuery.data || []).filter((r) => r.event_date === d2 && r.attendance_status === "Attended").length;
  const noShowCount = (attendanceQuery.data || []).filter((r) => r.attendance_status === "No-show").length;

  return (
    <div>
      <PageHeader
        title="Attendance"
        subtitle="Mark customer arrival for Day 1 (Feb 6) and Day 2 (Feb 7)"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => attendanceQuery.refetch()}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${attendanceQuery.isFetching ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={() => {
                setFormState((s) => ({ ...s, event_date: d1 }));
                setShowForm((v) => !v);
              }}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
            >
              <CheckSquare className="w-4 h-4" /> Update Attendance
            </button>
          </div>
        }
      />

      {feedback && (
        <div className="mb-4">
          <AlertBanner type={feedback.type} title={feedback.type === "success" ? "Saved" : "Error"}>
            {feedback.text}
          </AlertBanner>
        </div>
      )}

      <div className="grid grid-cols-3 gap-2.5 sm:gap-4 mb-4 sm:mb-6">
        <KpiCard label="Feb 6" value={d1Attended} sublabel="Attended" accent="emerald" />
        <KpiCard label="Feb 7" value={d2Attended} sublabel="Attended" accent="gold" />
        <KpiCard label="No-show" value={noShowCount} sublabel="Marked absent" accent="navy" />
      </div>

      {showForm && (
        <Card title="Mark Customer Attendance" className="mb-4 sm:mb-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <div>
              <label className="block text-xs text-slate-600 mb-1">Event Date</label>
              <select
                value={formState.event_date}
                onChange={(e) => setFormState({ ...formState, event_date: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value={d1}>Day 1 — Feb 6 ({d1})</option>
                <option value={d2}>Day 2 — Feb 7 ({d2})</option>
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Customer *</label>
              <input
                placeholder="Search customer..."
                value={invSearch}
                onChange={(e) => setInvSearch(e.target.value)}
                className="w-full min-h-[40px] px-3 py-1.5 mb-1.5 text-xs border border-slate-300 rounded-md bg-white"
              />
              <select
                value={formState.invitation_id}
                onChange={(e) => setFormState({ ...formState, invitation_id: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">
                  Select Customer ({invitationsQuery.data?.items.length || 0}
                  {(invitationsQuery.data?.total || 0) > (invitationsQuery.data?.items.length || 0)
                    ? ` of ${invitationsQuery.data?.total}`
                    : ""}
                  )
                </option>
                {invitationsQuery.data?.items.map((i) => (
                  <option key={i.id} value={i.id}>
                    {i.customer_name} {i.mobile_number ? `(${i.mobile_number})` : ""}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Attendance</label>
              <select
                value={formState.attendance_status}
                onChange={(e) => setFormState({ ...formState, attendance_status: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="Attended">Attended</option>
                <option value="No-show">No-show</option>
                <option value="Not applicable">Not applicable</option>
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Time Slot</label>
              <select
                value={formState.time_slot}
                onChange={(e) => setFormState({ ...formState, time_slot: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">No Slot</option>
                <option value="Morning">Morning</option>
                <option value="Afternoon">Afternoon</option>
                <option value="Evening">Evening</option>
              </select>
            </div>
            <div className="flex items-end gap-2">
              <button
                type="button"
                onClick={() => setShowForm(false)}
                className="flex-1 min-h-[44px] px-3 py-2 text-sm border border-slate-300 rounded-md"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!formState.invitation_id || upsertMutation.isPending}
                onClick={() => upsertMutation.mutate()}
                className="flex-1 min-h-[44px] px-3 py-2 text-sm font-medium bg-navy-900 text-white rounded-md disabled:opacity-50"
              >
                Save
              </button>
            </div>
          </div>
        </Card>
      )}

      <Card>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 mb-4">
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              placeholder="Search customer name..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md"
            />
          </div>
          <select
            value={dateFilter}
            onChange={(e) => setDateFilter(e.target.value)}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
          >
            <option value="">Both Event Dates</option>
            <option value={d1}>Day 1 — Feb 6</option>
            <option value={d2}>Day 2 — Feb 7</option>
          </select>
          <select
            value={slotFilter}
            onChange={(e) => setSlotFilter(e.target.value)}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
          >
            <option value="">All Time Slots</option>
            <option value="Morning">Morning</option>
            <option value="Afternoon">Afternoon</option>
            <option value="Evening">Evening</option>
          </select>
        </div>

        {attendanceQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Attendance">
            {extractErrorMessage(attendanceQuery.error)}
          </AlertBanner>
        ) : attendanceQuery.isLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[1, 2].map((i) => (
              <div key={i} className="h-24 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState title="No attendance records" description="Tap Update Attendance above or change filters." />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {rows.map((r) => (
              <div key={r.id} className="p-4 border border-slate-200 rounded-lg bg-slate-50/50 space-y-1.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-base font-semibold text-navy-900 truncate">{r.customer_name}</div>
                    <div className="text-xs text-slate-500">
                      {r.event_date === d1 ? "Day 1 (Feb 6)" : r.event_date === d2 ? "Day 2 (Feb 7)" : r.event_date} ·{" "}
                      {r.time_slot || "No slot"}
                    </div>
                  </div>
                  <StatusBadge label={r.attendance_status} variant={statusVariant(r.attendance_status)} />
                </div>
                <div className="text-xs text-slate-600">
                  {r.source} · Invited by {r.inviting_employee_name || "—"}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};
