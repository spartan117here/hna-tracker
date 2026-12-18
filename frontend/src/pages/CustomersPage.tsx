import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, Eye, Plus, RefreshCw, Search } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { Customer, PaginatedResponse, Purchase } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { AlertBanner, Card, EmptyState, MobileModal, PageHeader, StatusBadge, formatINR, statusVariant } from "../components/UI";

const CATEGORIES = [
  "New HNI",
  "Existing Swarna Mahal customer",
  "Pothys textile HNI",
  "Top vendor",
  "Other",
];

export const CustomersPage: React.FC = () => {
  const qc = useQueryClient();

  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [page, setPage] = useState(1);
  const [selectedCustomer, setSelectedCustomer] = useState<Customer | null>(null);
  const [isEditing, setIsEditing] = useState(false);
  const [editForm, setEditForm] = useState({
    customer_name: "",
    mobile_number: "",
    customer_category: "",
    gold_weight: "0",
    diamond_cts: "0",
    silver_weight: "0",
    notes: "",
  });

  const [showAdd, setShowAdd] = useState(false);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [newCust, setNewCust] = useState({
    customer_name: "",
    mobile_number: "",
    customer_category: "New HNI",
    gold_weight: "0",
    diamond_cts: "0",
    silver_weight: "0",
  });

  const customersQuery = useQuery({
    queryKey: ["customers", search, categoryFilter, page],
    queryFn: async () => {
      const params = new URLSearchParams({ page: String(page), page_size: "50" });
      if (search.trim()) params.set("search", search.trim());
      if (categoryFilter) params.set("customer_category", categoryFilter);
      return (await apiClient.get<PaginatedResponse<Customer>>(`/customers?${params.toString()}`)).data;
    },
  });

  const purchasesQuery = useQuery({
    queryKey: ["customer-purchases", selectedCustomer?.id],
    enabled: Boolean(selectedCustomer),
    queryFn: async () =>
      (await apiClient.get<Purchase[]>("/purchases")).data.filter((p) => p.customer_id === selectedCustomer?.id),
  });

  const createMutation = useMutation({
    mutationFn: async () => (await apiClient.post<Customer>("/customers", newCust)).data,
    onSuccess: () => {
      invalidateHnaOperationalQueries(qc);
      setShowAdd(false);
      setNewCust({
        customer_name: "",
        mobile_number: "",
        customer_category: "New HNI",
        gold_weight: "0",
        diamond_cts: "0",
        silver_weight: "0",
      });
      setFeedback({ type: "success", text: "Customer added successfully." });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const updateMutation = useMutation({
    mutationFn: async () => {
      if (!selectedCustomer) throw new Error("No customer selected");
      return (await apiClient.patch<Customer>(`/customers/${selectedCustomer.id}`, editForm)).data;
    },
    onSuccess: (updated) => {
      invalidateHnaOperationalQueries(qc);
      setSelectedCustomer(updated);
      setIsEditing(false);
      setFeedback({ type: "success", text: "Customer details updated." });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const openCustomerModal = (c: Customer) => {
    setSelectedCustomer(c);
    setIsEditing(false);
    setEditForm({
      customer_name: c.customer_name,
      mobile_number: c.mobile_number || "",
      customer_category: c.customer_category || "New HNI",
      gold_weight: String(c.gold_weight || "0"),
      diamond_cts: String(c.diamond_cts || "0"),
      silver_weight: String(c.silver_weight || "0"),
      notes: c.notes || "",
    });
  };

  return (
    <div>
      <PageHeader
        title="Customers"
        subtitle="Search customers, view event details, or update contact information"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => customersQuery.refetch()}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${customersQuery.isFetching ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={() => setShowAdd((v) => !v)}
              className="w-full sm:w-auto min-h-[44px] inline-flex items-center justify-center gap-1.5 px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
            >
              <Plus className="w-4 h-4" /> Add Customer
            </button>
          </div>
        }
      />

      {feedback && (
        <div className="mb-4">
          <AlertBanner type={feedback.type} title={feedback.type === "success" ? "Success" : "Error"}>
            {feedback.text}
          </AlertBanner>
        </div>
      )}

      {showAdd && (
        <Card title="New Customer" className="mb-4 sm:mb-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            <input
              placeholder="Customer Name *"
              value={newCust.customer_name}
              onChange={(e) => setNewCust({ ...newCust, customer_name: e.target.value })}
              className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
            />
            <input
              type="tel"
              placeholder="Mobile Number"
              value={newCust.mobile_number}
              onChange={(e) => setNewCust({ ...newCust, mobile_number: e.target.value })}
              className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
            />
            <select
              value={newCust.customer_category}
              onChange={(e) => setNewCust({ ...newCust, customer_category: e.target.value })}
              className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
            >
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Gold Interest (grams)</label>
              <input
                type="number"
                step="0.001"
                value={newCust.gold_weight}
                onChange={(e) => setNewCust({ ...newCust, gold_weight: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Diamond Interest (cts)</label>
              <input
                type="number"
                step="0.001"
                value={newCust.diamond_cts}
                onChange={(e) => setNewCust({ ...newCust, diamond_cts: e.target.value })}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>
            <div className="flex items-end gap-2">
              <button
                type="button"
                onClick={() => setShowAdd(false)}
                className="flex-1 min-h-[44px] px-3 py-2 text-sm border border-slate-300 rounded-md bg-white"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!newCust.customer_name.trim() || createMutation.isPending}
                onClick={() => createMutation.mutate()}
                className="flex-1 min-h-[44px] px-3 py-2 text-sm font-medium bg-navy-900 text-white rounded-md hover:bg-navy-800 disabled:opacity-50"
              >
                Save Customer
              </button>
            </div>
          </div>
        </Card>
      )}

      <Card>
        <div className="flex flex-col sm:flex-row gap-2.5 mb-4">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              placeholder="Search by customer name or mobile number..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md"
            />
          </div>
          <select
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value);
              setPage(1);
            }}
            className="w-full sm:w-56 min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
          >
            <option value="">All Categories</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </div>

        {customersQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Customers">
            {extractErrorMessage(customersQuery.error)}
          </AlertBanner>
        ) : customersQuery.isLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-36 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : customersQuery.data?.items.length === 0 ? (
          <EmptyState
            title="No customers found"
            description="Try a different search, add a new customer above, or import an Excel tracker sheet."
          />
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {customersQuery.data?.items.map((c) => {
              const inv = c.invitations[0];
              return (
                <div key={c.id} className="p-4 border border-slate-200 rounded-lg bg-slate-50/60 flex flex-col justify-between gap-3">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-base font-semibold text-navy-900 break-words">{c.customer_name}</div>
                        <div className="text-xs text-slate-500 mt-0.5">{c.mobile_number || "No mobile number"}</div>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                        {c.is_active === false && <StatusBadge label="Inactive" variant="danger" />}
                        {inv && <StatusBadge label={inv.invitation_status} variant={statusVariant(inv.invitation_status)} />}
                      </div>
                    </div>

                    <div className="mt-3 grid grid-cols-2 gap-2 text-xs bg-white p-2.5 rounded border border-slate-100">
                      <div>
                        <span className="text-slate-400 block">Category</span>
                        <span className="font-medium text-slate-800">{c.customer_category || "—"}</span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Invited By</span>
                        <span className="font-medium text-slate-800">
                          {inv ? inv.inviting_employee_name || inv.original_inviter_name || "Unassigned" : "Not invited"}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Source / Branch</span>
                        <span className="font-medium text-slate-800">{inv ? inv.source : "—"}</span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Gold / Diamond</span>
                        <span className="font-medium text-slate-800 tabular-nums">
                          {Number(c.gold_weight).toFixed(1)}g / {Number(c.diamond_cts).toFixed(1)}ct
                        </span>
                      </div>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => openCustomerModal(c)}
                    className="w-full min-h-[42px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 text-navy-900"
                  >
                    <Eye className="w-4 h-4" /> View &amp; Edit Details
                  </button>
                </div>
              );
            })}
            </div>
            {(customersQuery.data?.total_pages || 1) > 1 && (
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
                <span>
                  Page {customersQuery.data?.page || page} of {customersQuery.data?.total_pages || 1} (
                  {customersQuery.data?.total ?? 0} total customers)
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
                    disabled={page >= (customersQuery.data?.total_pages || 1)}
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

      {selectedCustomer && (
        <MobileModal
          title={selectedCustomer.customer_name}
          subtitle={selectedCustomer.mobile_number || "Customer Details"}
          onClose={() => setSelectedCustomer(null)}
          maxWidth="max-w-2xl"
        >
          <div className="space-y-4 text-xs sm:text-sm">
            {isEditing ? (
              <div className="space-y-3 bg-slate-50 p-4 rounded-md border border-slate-200">
                <div className="font-semibold text-navy-900">Edit Customer Information</div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Customer Name *</label>
                  <input
                    value={editForm.customer_name}
                    onChange={(e) => setEditForm({ ...editForm, customer_name: e.target.value })}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Mobile Number</label>
                    <input
                      type="tel"
                      value={editForm.mobile_number}
                      onChange={(e) => setEditForm({ ...editForm, mobile_number: e.target.value })}
                      className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Category</label>
                    <select
                      value={editForm.customer_category}
                      onChange={(e) => setEditForm({ ...editForm, customer_category: e.target.value })}
                      className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                    >
                      {CATEGORIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Gold (g)</label>
                    <input
                      type="number"
                      step="0.001"
                      value={editForm.gold_weight}
                      onChange={(e) => setEditForm({ ...editForm, gold_weight: e.target.value })}
                      className="w-full min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Diamond (ct)</label>
                    <input
                      type="number"
                      step="0.001"
                      value={editForm.diamond_cts}
                      onChange={(e) => setEditForm({ ...editForm, diamond_cts: e.target.value })}
                      className="w-full min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Silver (g)</label>
                    <input
                      type="number"
                      step="0.001"
                      value={editForm.silver_weight}
                      onChange={(e) => setEditForm({ ...editForm, silver_weight: e.target.value })}
                      className="w-full min-h-[44px] px-2.5 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Notes</label>
                  <textarea
                    rows={2}
                    value={editForm.notes}
                    onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })}
                    className="w-full px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
                <div className="flex flex-col-reverse sm:flex-row justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => setIsEditing(false)}
                    className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm border border-slate-300 rounded-md bg-white"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={!editForm.customer_name.trim() || updateMutation.isPending}
                    onClick={() => updateMutation.mutate()}
                    className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium bg-navy-900 text-white rounded-md disabled:opacity-50"
                  >
                    {updateMutation.isPending ? "Saving..." : "Save Changes"}
                  </button>
                </div>
              </div>
            ) : (
              <div className="bg-slate-50 p-3.5 rounded-md border border-slate-200 space-y-3">
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <div className="text-slate-500">Mobile</div>
                    <div className="font-semibold text-navy-900 mt-0.5">{selectedCustomer.mobile_number || "—"}</div>
                  </div>
                  <div>
                    <div className="text-slate-500">Category</div>
                    <div className="font-semibold text-navy-900 mt-0.5">{selectedCustomer.customer_category || "—"}</div>
                  </div>
                  <div>
                    <div className="text-slate-500">Gold / Silver</div>
                    <div className="font-semibold text-navy-900 mt-0.5 tabular-nums">
                      {selectedCustomer.gold_weight}g / {selectedCustomer.silver_weight}g
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Diamond</div>
                    <div className="font-semibold text-navy-900 mt-0.5 tabular-nums">{selectedCustomer.diamond_cts} cts</div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setIsEditing(true)}
                  className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3.5 py-2 text-xs font-medium border border-navy-900 text-navy-900 bg-white rounded-md hover:bg-slate-100"
                >
                  <Edit3 className="w-3.5 h-3.5" /> Edit Customer Details
                </button>
              </div>
            )}

            {selectedCustomer.invitations.map((inv) => (
              <div key={inv.id} className="space-y-3 text-xs">
                <div className="border border-slate-200 rounded-md p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                    <span className="font-semibold text-navy-900">Invitation Details</span>
                    <StatusBadge label={inv.invitation_status} variant={statusVariant(inv.invitation_status)} />
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-slate-600">
                    <div>Source / Branch: <strong className="text-slate-900">{inv.source}</strong></div>
                    <div>Invited By: <strong className="text-slate-900">{inv.inviting_employee_name || inv.original_inviter_name || "Unassigned"}</strong></div>
                  </div>
                </div>

                <div className="border border-slate-200 rounded-md p-3.5">
                  <div className="font-semibold text-navy-900 mb-2">Attendance History</div>
                  {inv.attendance_records.length === 0 ? (
                    <p className="text-slate-500">No attendance recorded yet.</p>
                  ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {inv.attendance_records.map((att) => (
                        <div key={att.id} className="flex items-center justify-between p-2.5 bg-slate-50 rounded border border-slate-200">
                          <span className="font-mono">{att.event_date}</span>
                          <span>{att.time_slot || "No slot"}</span>
                          <StatusBadge label={att.attendance_status} variant={statusVariant(att.attendance_status)} />
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="border border-slate-200 rounded-md p-3.5">
                  <div className="font-semibold text-navy-900 mb-2">Follow-up History ({inv.followups.length})</div>
                  {inv.followups.length === 0 ? (
                    <p className="text-slate-500">No follow-ups recorded.</p>
                  ) : (
                    <div className="space-y-2">
                      {inv.followups.map((f) => (
                        <div key={f.id} className="flex items-center justify-between gap-2 p-2.5 bg-slate-50 rounded border border-slate-200">
                          <div className="min-w-0">
                            <span className="font-medium text-navy-900">{f.followup_type_name}</span>
                            <span className="text-slate-400"> · {f.followup_date}</span>
                            {f.remarks && <div className="text-slate-500 mt-0.5">{f.remarks}</div>}
                          </div>
                          <StatusBadge label={f.response_status} variant={statusVariant(f.response_status)} />
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            ))}

            <div className="border border-slate-200 rounded-md p-3.5 text-xs">
              <div className="font-semibold text-navy-900 mb-2">Purchase History</div>
              {!purchasesQuery.data || purchasesQuery.data.length === 0 ? (
                <p className="text-slate-500">No purchases recorded for this customer yet.</p>
              ) : (
                <div className="space-y-2">
                  {purchasesQuery.data.map((p) => (
                    <div key={p.id} className="flex flex-wrap items-center justify-between gap-2 p-2.5 bg-slate-50 rounded border border-slate-200">
                      <div>
                        <span className="font-semibold text-navy-900">{p.invoice_number}</span>
                        <span className="text-slate-500"> · {p.invoice_date} at {p.purchasing_branch_name}</span>
                      </div>
                      <span className="font-semibold tabular-nums">{formatINR(p.net_amount)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </MobileModal>
      )}
    </div>
  );
};
