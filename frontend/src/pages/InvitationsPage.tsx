import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, RefreshCw, Search } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { fetchAllPaginated, fetchPagedSearch } from "../utils/paginatedFetch";
import type { Customer, Employee, EventItem, Invitation, PaginatedResponse } from "../types/api";
import { AlertBanner, Card, EmptyState, PageHeader, StatusBadge, statusVariant } from "../components/UI";
import { OFFICIAL_SOURCES } from "../utils/sources";

const INV_STATUSES = ["No response", "Interested", "Confirmed", "Declined", "Follow-up needed"];

export const InvitationsPage: React.FC = () => {
  const qc = useQueryClient();

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [page, setPage] = useState(1);
  const [showAdd, setShowAdd] = useState(false);
  const [customerDropdownSearch, setCustomerDropdownSearch] = useState("");
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [addForm, setAddForm] = useState({
    customer_id: "",
    inviting_employee_id: "",
    source: "Chromepet",
    invitation_status: "No response",
  });

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const employeesQuery = useQuery({
    queryKey: ["employees-all"],
    queryFn: async () => fetchAllPaginated<Employee>("/employees"),
  });

  const customersQuery = useQuery({
    queryKey: ["customers-for-inv", customerDropdownSearch.trim()],
    enabled: showAdd,
    queryFn: async () =>
      fetchPagedSearch<Customer>("/customers", {
        search: customerDropdownSearch,
        page: 1,
        pageSize: 100,
      }),
  });

  const invQuery = useQuery({
    queryKey: ["invitations", search, statusFilter, sourceFilter, page],
    queryFn: async () => {
      const params = new URLSearchParams({ page: String(page), page_size: "50" });
      if (search.trim()) params.set("search", search.trim());
      if (statusFilter) params.set("invitation_status", statusFilter);
      if (sourceFilter) params.set("source", sourceFilter);
      return (await apiClient.get<PaginatedResponse<Invitation>>(`/invitations?${params.toString()}`)).data;
    },
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      const eventId = eventsQuery.data?.[0]?.id;
      if (!eventId) throw new Error("No active event found");
      return (
        await apiClient.post("/invitations", {
          event_id: eventId,
          customer_id: parseInt(addForm.customer_id, 10),
          inviting_employee_id: addForm.inviting_employee_id ? parseInt(addForm.inviting_employee_id, 10) : null,
          source: addForm.source,
          invitation_status: addForm.invitation_status,
        })
      ).data;
    },
    onSuccess: () => {
      invalidateHnaOperationalQueries(qc);
      setShowAdd(false);
      setAddForm({ customer_id: "", inviting_employee_id: "", source: "Chromepet", invitation_status: "No response" });
      setFeedback({ type: "success", text: "Invitation added successfully." });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const updateMutation = useMutation({
    mutationFn: async ({
      id,
      invitation_status,
      inviting_employee_id,
    }: {
      id: number;
      invitation_status?: string;
      inviting_employee_id?: number;
    }) => (await apiClient.patch(`/invitations/${id}`, { invitation_status, inviting_employee_id })).data,
    onSuccess: () => {
      invalidateHnaOperationalQueries(qc);
      setFeedback({ type: "success", text: "Invitation updated." });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  return (
    <div>
      <PageHeader
        title="Invitations"
        subtitle="Add invitations, assign employees, and update customer responses"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => invQuery.refetch()}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${invQuery.isFetching ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={() => setShowAdd((v) => !v)}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
            >
              <Plus className="w-4 h-4" /> Add Invitation
            </button>
          </div>
        }
      />

      {feedback && (
        <div className="mb-4">
          <AlertBanner type={feedback.type} title={feedback.type === "success" ? "Updated" : "Error"}>
            {feedback.text}
          </AlertBanner>
        </div>
      )}

      {showAdd && (
        <Card title="Add Customer Invitation" className="mb-4 sm:mb-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <div>
              <label className="block text-xs text-slate-600 mb-1">Customer *</label>
              <input
                placeholder="Search customer by name, ID, mobile..."
                value={customerDropdownSearch}
                onChange={(e) => setCustomerDropdownSearch(e.target.value)}
                className="w-full min-h-[40px] px-3 py-1.5 mb-1.5 text-xs border border-slate-300 rounded-md bg-white"
              />
              <select
                value={addForm.customer_id}
                onChange={(e) => setAddForm({ ...addForm, customer_id: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">
                  Select Customer ({customersQuery.data?.items.length || 0}
                  {(customersQuery.data?.total || 0) > (customersQuery.data?.items.length || 0)
                    ? ` of ${customersQuery.data?.total}`
                    : ""}
                  )
                </option>
                {customersQuery.data?.items.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.customer_name} {c.mobile_number ? `(${c.mobile_number})` : ""}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Inviting Employee *</label>
              <select
                value={addForm.inviting_employee_id}
                onChange={(e) => setAddForm({ ...addForm, inviting_employee_id: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">Select Employee</option>
                {employeesQuery.data?.items.map((emp) => (
                  <option key={emp.id} value={emp.id}>
                    {emp.employee_name} ({emp.current_branch_name || "Unassigned"})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Branch / Source</label>
              <select
                value={addForm.source}
                onChange={(e) => setAddForm({ ...addForm, source: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                {OFFICIAL_SOURCES.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Invitation Status</label>
              <select
                value={addForm.invitation_status}
                onChange={(e) => setAddForm({ ...addForm, invitation_status: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                {INV_STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="mt-4 flex flex-col-reverse sm:flex-row justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowAdd(false)}
              className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm border border-slate-300 rounded-md"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!addForm.customer_id || !addForm.inviting_employee_id || createMutation.isPending}
              onClick={() => createMutation.mutate()}
              className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium bg-navy-900 text-white rounded-md disabled:opacity-50"
            >
              Save Invitation
            </button>
          </div>
        </Card>
      )}

      <Card>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 mb-4">
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              placeholder="Search customer or mobile..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md"
            />
          </div>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
          >
            <option value="">All Response Statuses</option>
            {INV_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <select
            value={sourceFilter}
            onChange={(e) => {
              setSourceFilter(e.target.value);
              setPage(1);
            }}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
          >
            <option value="">All Branches / Sources</option>
            {OFFICIAL_SOURCES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>

        {invQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Invitations">
            {extractErrorMessage(invQuery.error)}
          </AlertBanner>
        ) : invQuery.isLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-32 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : invQuery.data?.items.length === 0 ? (
          <EmptyState title="No invitations found" description="Try another filter or add a customer invitation above." />
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {invQuery.data?.items.map((inv) => (
                <div key={inv.id} className="p-4 border border-slate-200 rounded-lg bg-slate-50/50 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-base font-semibold text-navy-900 break-words">{inv.customer_name}</div>
                      <div className="text-xs text-slate-500 mt-0.5">
                        {inv.mobile_number || "No mobile"} · {inv.source}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1 justify-end">
                      {(inv.match_status === "unmatched" || inv.match_status === "ambiguous") && (
                        <StatusBadge label={`Inviter ${inv.match_status}`} variant="warning" />
                      )}
                      <StatusBadge label={inv.invitation_status} variant={statusVariant(inv.invitation_status)} />
                    </div>
                  </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div>
                    <label className="block text-[11px] font-medium text-slate-500 mb-1">Inviting Employee</label>
                    <select
                      value={inv.inviting_employee_id || ""}
                      onChange={(e) => {
                        const empId = parseInt(e.target.value, 10);
                        if (empId) updateMutation.mutate({ id: inv.id, inviting_employee_id: empId });
                      }}
                      className="w-full min-h-[42px] px-3 py-2 text-xs border border-slate-300 rounded-md bg-white"
                    >
                      <option value="">{inv.original_inviter_name ? `Unassigned (${inv.original_inviter_name})` : "Select Employee"}</option>
                      {employeesQuery.data?.items.map((emp) => (
                        <option key={emp.id} value={emp.id}>
                          {emp.employee_name} ({emp.current_branch_name || "Unassigned"})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-medium text-slate-500 mb-1">Response Status</label>
                    <select
                      value={inv.invitation_status}
                      onChange={(e) => updateMutation.mutate({ id: inv.id, invitation_status: e.target.value })}
                      className="w-full min-h-[42px] px-3 py-2 text-xs border border-slate-300 rounded-md bg-white"
                    >
                      {INV_STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>
            ))}
            </div>
            {(invQuery.data?.total_pages || 1) > 1 && (
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
                <span>
                  Page {invQuery.data?.page || page} of {invQuery.data?.total_pages || 1} ({invQuery.data?.total ?? 0} invitations)
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    className="min-h-[38px] px-3 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={page >= (invQuery.data?.total_pages || 1)}
                    onClick={() => setPage((p) => p + 1)}
                    className="min-h-[38px] px-3 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
};
