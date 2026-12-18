import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, RefreshCw } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { fetchPagedSearch } from "../utils/paginatedFetch";
import type { FollowupRecord, FollowupType, Invitation } from "../types/api";
import { AlertBanner, Card, EmptyState, PageHeader, StatusBadge, statusVariant } from "../components/UI";

const RESPONSE_OPTIONS = ["No response", "Interested", "Confirmed", "Declined", "Follow-up needed"];

export const FollowupsPage: React.FC = () => {
  const qc = useQueryClient();

  const [typeFilter, setTypeFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [showLogForm, setShowLogForm] = useState(false);
  const [invSearch, setInvSearch] = useState("");
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [newFollowup, setNewFollowup] = useState({
    invitation_id: "",
    followup_type_id: "",
    followup_date: new Date().toISOString().slice(0, 10),
    response_status: "Interested",
    remarks: "",
  });

  const typesQuery = useQuery({
    queryKey: ["followup-types"],
    queryFn: async () => (await apiClient.get<FollowupType[]>("/followups/types")).data,
  });

  const followupsQuery = useQuery({
    queryKey: ["followups", typeFilter, statusFilter],
    queryFn: async () => {
      const p = new URLSearchParams();
      if (typeFilter) p.set("followup_type_id", typeFilter);
      if (statusFilter) p.set("response_status", statusFilter);
      return (await apiClient.get<FollowupRecord[]>(`/followups?${p.toString()}`)).data;
    },
  });

  const invitationsQuery = useQuery({
    queryKey: ["invitations-for-followup", invSearch.trim()],
    enabled: showLogForm,
    queryFn: async () =>
      fetchPagedSearch<Invitation>("/invitations", {
        search: invSearch,
        page: 1,
        pageSize: 100,
      }),
  });

  const createMutation = useMutation({
    mutationFn: async () =>
      (
        await apiClient.post("/followups", {
          invitation_id: parseInt(newFollowup.invitation_id, 10),
          followup_type_id: parseInt(newFollowup.followup_type_id, 10),
          followup_date: newFollowup.followup_date,
          response_status: newFollowup.response_status,
          remarks: newFollowup.remarks || null,
        })
      ).data,
    onSuccess: () => {
      invalidateHnaOperationalQueries(qc);
      setShowLogForm(false);
      setNewFollowup({
        invitation_id: "",
        followup_type_id: "",
        followup_date: new Date().toISOString().slice(0, 10),
        response_status: "Interested",
        remarks: "",
      });
      setFeedback({ type: "success", text: "Follow-up saved and customer response updated." });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const activeTypes = (typesQuery.data || []).filter((t) => t.is_active);

  return (
    <div>
      <PageHeader
        title="Follow-ups"
        subtitle="Record customer calls and follow-up responses"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => followupsQuery.refetch()}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${followupsQuery.isFetching ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={() => setShowLogForm((v) => !v)}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
            >
              <Plus className="w-4 h-4" /> Record Follow-up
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

      {showLogForm && (
        <Card title="Record Customer Follow-up" className="mb-4 sm:mb-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <div>
              <label className="block text-xs text-slate-600 mb-1">Customer *</label>
              <input
                placeholder="Search invited customer..."
                value={invSearch}
                onChange={(e) => setInvSearch(e.target.value)}
                className="w-full min-h-[40px] px-3 py-1.5 mb-1.5 text-xs border border-slate-300 rounded-md bg-white"
              />
              <select
                value={newFollowup.invitation_id}
                onChange={(e) => setNewFollowup({ ...newFollowup, invitation_id: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">
                  Select Customer ({invitationsQuery.data?.items.length || 0}
                  {(invitationsQuery.data?.total || 0) > (invitationsQuery.data?.items.length || 0)
                    ? ` of ${invitationsQuery.data?.total}`
                    : ""}
                  )
                </option>
                {invitationsQuery.data?.items.map((inv) => (
                  <option key={inv.id} value={inv.id}>
                    {inv.customer_name} {inv.mobile_number ? `(${inv.mobile_number})` : ""}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Follow-up Type *</label>
              <select
                value={newFollowup.followup_type_id}
                onChange={(e) => setNewFollowup({ ...newFollowup, followup_type_id: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">Select Type</option>
                {activeTypes.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Date</label>
              <input
                type="date"
                value={newFollowup.followup_date}
                onChange={(e) => setNewFollowup({ ...newFollowup, followup_date: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Customer Response</label>
              <select
                value={newFollowup.response_status}
                onChange={(e) => setNewFollowup({ ...newFollowup, response_status: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                {RESPONSE_OPTIONS.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Remarks</label>
              <input
                placeholder="Notes from call/visit"
                value={newFollowup.remarks}
                onChange={(e) => setNewFollowup({ ...newFollowup, remarks: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>
          </div>
          <div className="mt-4 flex flex-col-reverse sm:flex-row justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowLogForm(false)}
              className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm border border-slate-300 rounded-md"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!newFollowup.invitation_id || !newFollowup.followup_type_id || createMutation.isPending}
              onClick={() => createMutation.mutate()}
              className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium bg-navy-900 text-white rounded-md disabled:opacity-50"
            >
              Save Follow-up
            </button>
          </div>
        </Card>
      )}

      <Card
        title="Follow-up History"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <select
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              className="w-full sm:w-auto min-h-[42px] px-3 py-1.5 border border-slate-300 rounded-md bg-white"
            >
              <option value="">All Types</option>
              {activeTypes.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="w-full sm:w-auto min-h-[42px] px-3 py-1.5 border border-slate-300 rounded-md bg-white"
            >
              <option value="">All Responses</option>
              {RESPONSE_OPTIONS.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {followupsQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Follow-ups">
            {extractErrorMessage(followupsQuery.error)}
          </AlertBanner>
        ) : followupsQuery.isLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[1, 2].map((i) => (
              <div key={i} className="h-28 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : followupsQuery.data?.length === 0 ? (
          <EmptyState title="No follow-ups recorded" description="Tap Record Follow-up above to add a call or visit note." />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {followupsQuery.data?.map((f) => (
              <div key={f.id} className="p-4 border border-slate-200 rounded-lg bg-slate-50/50 space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-base font-semibold text-navy-900 truncate">{f.customer_name || "Customer"}</div>
                    <div className="text-xs text-slate-500">
                      {f.followup_type_name} · {f.followup_date}
                    </div>
                  </div>
                  <StatusBadge label={f.response_status} variant={statusVariant(f.response_status)} />
                </div>
                <div className="text-xs text-slate-600">Staff: {f.employee_name || "—"}</div>
                {f.remarks && (
                  <div className="text-xs text-slate-700 bg-white p-2.5 rounded border border-slate-100">{f.remarks}</div>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};
