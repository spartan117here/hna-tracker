import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, Eye, FileSpreadsheet, RefreshCw, Search } from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { AttendanceRecord, Customer, Employee, EventItem, PaginatedResponse, WorksheetSnapshot } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { fetchAllPaginated } from "../utils/paginatedFetch";
import { OFFICIAL_SOURCES } from "../utils/sources";
import { AlertBanner, Card, EmptyState, MobileModal, PageHeader, StatusBadge, statusVariant } from "../components/UI";

const INV_STATUSES = ["No response", "Interested", "Confirmed", "Declined", "Follow-up needed"];
const TIME_SLOTS = ["Morning", "Afternoon", "Evening"];
const ATTENDANCE_STATUSES = ["Attended", "No-show", "Not applicable"];

function fmtMeasure(val: string | number | null | undefined, unit: string): string {
  const num = Number(val || 0);
  if (!Number.isFinite(num)) return "0 " + unit;
  return `${Number(num.toFixed(3))} ${unit}`;
}

function findDayRecord(
  records: AttendanceRecord[] | undefined,
  targetDate: string,
  monthDaySuffix: string
): AttendanceRecord | undefined {
  if (!records || records.length === 0) return undefined;
  return (
    records.find((r) => r.event_date === targetDate) ||
    records.find((r) => r.event_date.endsWith(monthDaySuffix))
  );
}

function formatSessionBadge(rec: AttendanceRecord | undefined): string {
  if (!rec) return "—";
  if (rec.time_slot) return `${rec.attendance_status} · ${rec.time_slot}`;
  return rec.attendance_status;
}

function pickPrimaryInvitation(c: Customer, activeEventId?: number) {
  if (!c.invitations || c.invitations.length === 0) return undefined;
  if (activeEventId) {
    const match = c.invitations.find((inv) => inv.event_id === activeEventId);
    if (match) return match;
  }
  return c.invitations[0];
}

function sameDecimalText(a: string | number | null | undefined, b: string | number | null | undefined): boolean {
  return Number(a || 0) === Number(b || 0);
}

export const CustomersPage: React.FC = () => {
  const qc = useQueryClient();

  const [search, setSearch] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [page, setPage] = useState(1);
  const [selectedCustomer, setSelectedCustomer] = useState<Customer | null>(null);
  const [isEditing, setIsEditing] = useState(false);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [editForm, setEditForm] = useState({
    customer_name: "",
    mobile_number: "",
    customer_category: "",
    gold_weight: "0",
    diamond_cts: "0",
    silver_weight: "0",
    source: "",
    inviting_employee_id: "",
    invitation_status: "No response",
    feb6_status: "",
    feb6_slot: "",
    feb7_status: "",
    feb7_slot: "",
  });

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const activeEvent = Array.isArray(eventsQuery.data) ? eventsQuery.data[0] : undefined;
  const d1 = activeEvent?.start_date || "2027-02-06";
  const d2 = activeEvent?.end_date || "2027-02-07";

  const customersQuery = useQuery({
    queryKey: ["customers", search, sourceFilter, page],
    placeholderData: (prev) => prev,
    queryFn: async () => {
      const params = new URLSearchParams({ page: String(page), page_size: "50" });
      if (search.trim()) params.set("search", search.trim());
      if (sourceFilter) params.set("source", sourceFilter);
      return (await apiClient.get<PaginatedResponse<Customer>>(`/customers?${params.toString()}`)).data;
    },
  });

  const snapshotQuery = useQuery({
    queryKey: ["sheets-snapshot"],
    queryFn: async () => (await apiClient.get<WorksheetSnapshot>("/sheets-sync/snapshot")).data,
  });

  const employeesQuery = useQuery({
    queryKey: ["employees-all"],
    enabled: Boolean(selectedCustomer && isEditing),
    queryFn: async () => fetchAllPaginated<Employee>("/employees"),
  });

  const handleExportExcel = async () => {
    setFeedback(null);
    try {
      const resp = await apiClient.get("/reports/invitations?export=xlsx", { responseType: "blob" });
      const url = window.URL.createObjectURL(new Blob([resp.data]));
      const a = document.createElement("a");
      a.href = url;
      a.download = "pothys_hna_customers.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setFeedback({ type: "error", text: extractErrorMessage(err) });
    }
  };

  const openCustomerModal = (c: Customer) => {
    const inv = pickPrimaryInvitation(c, activeEvent?.id);
    const feb6 = findDayRecord(inv?.attendance_records, d1, "-02-06");
    const feb7 = findDayRecord(inv?.attendance_records, d2, "-02-07");

    setSelectedCustomer(c);
    setIsEditing(false);
    setEditForm({
      customer_name: c.customer_name,
      mobile_number: c.mobile_number || "",
      customer_category: c.customer_category || "",
      gold_weight: String(c.gold_weight || "0"),
      diamond_cts: String(c.diamond_cts || "0"),
      silver_weight: String(c.silver_weight || "0"),
      source: inv?.source || "",
      inviting_employee_id: inv?.inviting_employee_id ? String(inv.inviting_employee_id) : "",
      invitation_status: inv?.invitation_status || "No response",
      feb6_status: feb6?.attendance_status || "",
      feb6_slot: feb6?.time_slot || "",
      feb7_status: feb7?.attendance_status || "",
      feb7_slot: feb7?.time_slot || "",
    });
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!selectedCustomer) throw new Error("No customer selected");

      const nextName = editForm.customer_name.trim();
      const nextMobile = editForm.mobile_number.trim();
      const nextCategory = editForm.customer_category.trim();
      const nextGold = editForm.gold_weight === "" ? "0" : editForm.gold_weight;
      const nextDiamond = editForm.diamond_cts === "" ? "0" : editForm.diamond_cts;
      const nextSilver = editForm.silver_weight === "" ? "0" : editForm.silver_weight;

      if (nextName.length < 2) {
        throw new Error("Customer name must be at least 2 characters.");
      }
      if (Number(nextGold) < 0 || Number(nextDiamond) < 0 || Number(nextSilver) < 0) {
        throw new Error("Gold, Diamond, and Silver values cannot be negative.");
      }

      const custChanged =
        nextName !== selectedCustomer.customer_name ||
        nextMobile !== (selectedCustomer.mobile_number || "") ||
        nextCategory !== (selectedCustomer.customer_category || "") ||
        !sameDecimalText(nextGold, selectedCustomer.gold_weight) ||
        !sameDecimalText(nextDiamond, selectedCustomer.diamond_cts) ||
        !sameDecimalText(nextSilver, selectedCustomer.silver_weight);

      let anySaved = false;
      try {
        if (custChanged) {
          await apiClient.patch<Customer>(`/customers/${selectedCustomer.id}`, {
            customer_name: nextName,
            mobile_number: nextMobile,
            customer_category: nextCategory,
            gold_weight: nextGold,
            diamond_cts: nextDiamond,
            silver_weight: nextSilver,
          });
          anySaved = true;
        }

        const inv = pickPrimaryInvitation(selectedCustomer, activeEvent?.id);
        if (inv) {
          const invPatch: Record<string, unknown> = {};
          if (editForm.source && editForm.source !== inv.source) invPatch.source = editForm.source;
          if (editForm.invitation_status !== inv.invitation_status) {
            invPatch.invitation_status = editForm.invitation_status;
          }
          const nextEmpId = editForm.inviting_employee_id ? parseInt(editForm.inviting_employee_id, 10) : null;
          if (nextEmpId && nextEmpId !== inv.inviting_employee_id) {
            invPatch.inviting_employee_id = nextEmpId;
          }
          if (Object.keys(invPatch).length > 0) {
            await apiClient.patch(`/invitations/${inv.id}`, invPatch);
            anySaved = true;
          }

          const prevFeb6 = findDayRecord(inv.attendance_records, d1, "-02-06");
          if (
            editForm.feb6_status &&
            (editForm.feb6_status !== (prevFeb6?.attendance_status || "") ||
              (editForm.feb6_slot || "") !== (prevFeb6?.time_slot || ""))
          ) {
            await apiClient.put("/attendance", {
              invitation_id: inv.id,
              event_date: prevFeb6?.event_date || d1,
              attendance_status: editForm.feb6_status,
              time_slot: editForm.feb6_slot || null,
            });
            anySaved = true;
          }

          const prevFeb7 = findDayRecord(inv.attendance_records, d2, "-02-07");
          if (
            editForm.feb7_status &&
            (editForm.feb7_status !== (prevFeb7?.attendance_status || "") ||
              (editForm.feb7_slot || "") !== (prevFeb7?.time_slot || ""))
          ) {
            await apiClient.put("/attendance", {
              invitation_id: inv.id,
              event_date: prevFeb7?.event_date || d2,
              attendance_status: editForm.feb7_status,
              time_slot: editForm.feb7_slot || null,
            });
            anySaved = true;
          }
        }

        if (!anySaved) {
          return selectedCustomer;
        }
        return (await apiClient.get<Customer>(`/customers/${selectedCustomer.id}`)).data;
      } catch (err) {
        if (anySaved) {
          invalidateHnaOperationalQueries(qc);
        }
        throw err;
      }
    },
    onSuccess: (updated) => {
      invalidateHnaOperationalQueries(qc);
      openCustomerModal(updated);
      setIsEditing(false);
      setFeedback({ type: "success", text: `Updated ${updated.customer_name}.` });
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const rawSnapshot = snapshotQuery.data;
  const dynamicSources =
    rawSnapshot && typeof rawSnapshot === "object" && !Array.isArray(rawSnapshot) && rawSnapshot.section_a_present
      ? rawSnapshot.section_a_rows.map((r) => r.canonical_source || r.source).filter(Boolean)
      : [];
  const mergedFilterSources = Array.from(new Set([...dynamicSources, ...OFFICIAL_SOURCES]));

  const items = customersQuery.data?.items || [];
  const modalCustomer =
    selectedCustomer && !isEditing
      ? items.find((item) => item.id === selectedCustomer.id) || selectedCustomer
      : selectedCustomer;
  const modalInvitation = modalCustomer ? pickPrimaryInvitation(modalCustomer, activeEvent?.id) : undefined;
  const sourceOptions =
    modalInvitation?.source && !mergedFilterSources.includes(modalInvitation.source)
      ? [modalInvitation.source, ...mergedFilterSources]
      : mergedFilterSources;
  const totalCount = customersQuery.data?.total ?? items.length;
  const totalPages = Math.max(1, customersQuery.data?.total_pages || 1);

  return (
    <div>
      <PageHeader
        title="Customers"
        subtitle={`Synced from Guest Tracker · ${totalCount} active customer${totalCount === 1 ? "" : "s"}`}
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => customersQuery.refetch()}
              className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${customersQuery.isFetching ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={handleExportExcel}
              className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 text-xs font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md"
            >
              <FileSpreadsheet className="w-3.5 h-3.5 text-gold-400" /> Export Excel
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

      <Card>
        <div className="flex flex-col sm:flex-row gap-2.5 mb-4">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              aria-label="Search customers"
              placeholder="Search by Customer ID, customer name, or mobile..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md text-sm"
            />
          </div>
          <select
            aria-label="Filter by Source"
            value={sourceFilter}
            onChange={(e) => {
              setSourceFilter(e.target.value);
              setPage(1);
            }}
            className="w-full sm:w-52 min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
          >
            <option value="">All Sources</option>
            {mergedFilterSources.map((src) => (
              <option key={src} value={src}>
                {src}
              </option>
            ))}
          </select>
        </div>

        {customersQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Customers">
            {extractErrorMessage(customersQuery.error)}
          </AlertBanner>
        ) : customersQuery.isLoading ? (
          <div className="space-y-3">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-20 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            title="No customers found"
            description="Adjust your search or source filter to see matching Guest Tracker records."
          />
        ) : (
          <div className="space-y-4">
            {/* Desktop Clean Table */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-xs text-left border-collapse">
                <thead className="bg-navy-900 text-white text-[11px] uppercase tracking-wide">
                  <tr>
                    <th className="py-2.5 px-3">Customer</th>
                    <th className="py-2.5 px-3">Mobile</th>
                    <th className="py-2.5 px-3">Source &amp; Inviter</th>
                    <th className="py-2.5 px-3">Gold / Diamond / Silver</th>
                    <th className="py-2.5 px-3">Feb 6th</th>
                    <th className="py-2.5 px-3">Feb 7th</th>
                    <th className="py-2.5 px-3">Status</th>
                    <th className="py-2.5 px-3 text-right">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 bg-white">
                  {items.map((c) => {
                    const inv = pickPrimaryInvitation(c, activeEvent?.id);
                    const feb6 = findDayRecord(inv?.attendance_records, d1, "-02-06");
                    const feb7 = findDayRecord(inv?.attendance_records, d2, "-02-07");
                    const inviterLabel = inv
                      ? inv.inviting_employee_name || inv.original_inviter_name || "Unassigned"
                      : "—";

                    return (
                      <tr key={c.id} className="hover:bg-slate-50/90 align-top">
                        <td className="py-2.5 px-3">
                          <div className="font-mono text-[11px] text-gold-700 font-semibold">
                            {c.external_customer_id || "—"}
                          </div>
                          <div className="font-semibold text-navy-900 text-sm">{c.customer_name}</div>
                          {c.customer_category && (
                            <div className="text-[11px] text-slate-500">{c.customer_category}</div>
                          )}
                        </td>
                        <td className="py-2.5 px-3 tabular-nums text-slate-700 whitespace-nowrap">
                          {c.mobile_number || "—"}
                        </td>
                        <td className="py-2.5 px-3">
                          <div className="font-semibold text-navy-900">{inv ? inv.source : "—"}</div>
                          <div className="text-[11px] text-slate-500">{inviterLabel}</div>
                        </td>
                        <td className="py-2.5 px-3 tabular-nums text-slate-700 whitespace-nowrap">
                          <div>Au {fmtMeasure(c.gold_weight, "g")}</div>
                          <div className="text-[11px] text-slate-500">
                            Dia {fmtMeasure(c.diamond_cts, "cts")} · Ag {fmtMeasure(c.silver_weight, "g")}
                          </div>
                        </td>
                        <td className="py-2.5 px-3 whitespace-nowrap text-slate-700">
                          {feb6 ? (
                            <StatusBadge
                              label={formatSessionBadge(feb6)}
                              variant={statusVariant(feb6.attendance_status)}
                            />
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 whitespace-nowrap text-slate-700">
                          {feb7 ? (
                            <StatusBadge
                              label={formatSessionBadge(feb7)}
                              variant={statusVariant(feb7.attendance_status)}
                            />
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 whitespace-nowrap">
                          <div className="flex flex-col gap-1 items-start">
                            {inv ? (
                              <StatusBadge label={inv.invitation_status} variant={statusVariant(inv.invitation_status)} />
                            ) : (
                              <span className="text-slate-400">No invitation</span>
                            )}
                          </div>
                        </td>
                        <td className="py-2.5 px-3 text-right whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => openCustomerModal(c)}
                            aria-label={`View ${c.customer_name}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium border border-slate-300 rounded bg-white hover:bg-slate-100 text-navy-900"
                          >
                            <Eye className="w-3.5 h-3.5" /> View
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Mobile Clean Cards */}
            <div className="grid grid-cols-1 gap-3 md:hidden">
              {items.map((c) => {
                const inv = pickPrimaryInvitation(c, activeEvent?.id);
                const feb6 = findDayRecord(inv?.attendance_records, d1, "-02-06");
                const feb7 = findDayRecord(inv?.attendance_records, d2, "-02-07");

                return (
                  <div key={c.id} className="p-3.5 border border-slate-200 rounded-lg bg-slate-50/50 space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        {c.external_customer_id && (
                          <div className="text-[11px] font-mono font-semibold text-gold-700">
                            {c.external_customer_id}
                          </div>
                        )}
                        <div className="text-base font-semibold text-navy-900 break-words">{c.customer_name}</div>
                        <div className="text-xs text-slate-500 tabular-nums">{c.mobile_number || "No mobile number"}</div>
                      </div>
                      {inv && (
                        <StatusBadge label={inv.invitation_status} variant={statusVariant(inv.invitation_status)} />
                      )}
                    </div>

                    <div className="grid grid-cols-2 gap-2 text-xs bg-white p-2.5 rounded border border-slate-100">
                      <div>
                        <span className="text-slate-400 block">Category</span>
                        <span className="font-medium text-slate-800">{c.customer_category || "—"}</span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Source</span>
                        <span className="font-medium text-slate-800">{inv ? inv.source : "—"}</span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Invited By</span>
                        <span className="font-medium text-slate-800">
                          {inv ? inv.inviting_employee_name || inv.original_inviter_name || "Unassigned" : "—"}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Gold / Dia / Silver</span>
                        <span className="font-medium text-slate-800 tabular-nums">
                          {fmtMeasure(c.gold_weight, "g")} / {fmtMeasure(c.diamond_cts, "cts")} /{" "}
                          {fmtMeasure(c.silver_weight, "g")}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Feb 6th</span>
                        <span className="font-medium text-slate-800">{formatSessionBadge(feb6)}</span>
                      </div>
                      <div>
                        <span className="text-slate-400 block">Feb 7th</span>
                        <span className="font-medium text-slate-800">{formatSessionBadge(feb7)}</span>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() => openCustomerModal(c)}
                      className="w-full min-h-[42px] inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 text-navy-900"
                    >
                      <Eye className="w-4 h-4" /> View &amp; Update Details
                    </button>
                  </div>
                );
              })}
            </div>

            {totalPages > 1 && (
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
                <span>
                  Page {customersQuery.data?.page || page} of {totalPages} ({totalCount} total customers)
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
                    disabled={page >= totalPages}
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

      {modalCustomer && (
        <MobileModal
          title={modalCustomer.customer_name}
          subtitle={modalCustomer.external_customer_id || modalCustomer.mobile_number || "Customer Details"}
          onClose={() => setSelectedCustomer(null)}
          maxWidth="max-w-xl"
        >
          <div className="space-y-4 text-xs sm:text-sm">
            {isEditing ? (
              <div className="space-y-3 bg-slate-50 p-4 rounded-md border border-slate-200">
                <div className="font-semibold text-navy-900">Edit Customer &amp; Schedule</div>
                <p className="text-[11px] text-slate-600 bg-white border border-slate-200 rounded px-2.5 py-2">
                  Updates save to the application database only (the Google Sheets connection is read-only) and mark this row manually protected from automated sheet overwrites.
                </p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Customer Name *</label>
                    <input
                      value={editForm.customer_name}
                      onChange={(e) => setEditForm({ ...editForm, customer_name: e.target.value })}
                      className="w-full min-h-[42px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Mobile Number</label>
                    <input
                      type="tel"
                      value={editForm.mobile_number}
                      onChange={(e) => setEditForm({ ...editForm, mobile_number: e.target.value })}
                      className="w-full min-h-[42px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Category</label>
                    <input
                      value={editForm.customer_category}
                      onChange={(e) => setEditForm({ ...editForm, customer_category: e.target.value })}
                      className="w-full min-h-[42px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  {modalInvitation && (
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">Source</label>
                      <select
                        value={editForm.source}
                        onChange={(e) => setEditForm({ ...editForm, source: e.target.value })}
                        className="w-full min-h-[42px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                      >
                        {sourceOptions.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                {modalInvitation && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">Invited By</label>
                      <select
                        value={editForm.inviting_employee_id}
                        onChange={(e) => setEditForm({ ...editForm, inviting_employee_id: e.target.value })}
                        className="w-full min-h-[42px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                      >
                        <option value="">
                          {modalInvitation.original_inviter_name || "Unassigned"}
                        </option>
                        {employeesQuery.data?.items.map((emp) => (
                          <option key={emp.id} value={emp.id}>
                            {emp.employee_name} ({emp.current_branch_name || "Unassigned"})
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">Invitation Status</label>
                      <select
                        value={editForm.invitation_status}
                        onChange={(e) => setEditForm({ ...editForm, invitation_status: e.target.value })}
                        className="w-full min-h-[42px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                      >
                        {INV_STATUSES.map((st) => (
                          <option key={st} value={st}>
                            {st}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Gold (g)</label>
                    <input
                      type="number"
                      min="0"
                      step="0.001"
                      value={editForm.gold_weight}
                      onChange={(e) => setEditForm({ ...editForm, gold_weight: e.target.value })}
                      className="w-full min-h-[42px] px-2.5 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Diamond (cts)</label>
                    <input
                      type="number"
                      min="0"
                      step="0.001"
                      value={editForm.diamond_cts}
                      onChange={(e) => setEditForm({ ...editForm, diamond_cts: e.target.value })}
                      className="w-full min-h-[42px] px-2.5 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">Silver (g)</label>
                    <input
                      type="number"
                      min="0"
                      step="0.001"
                      value={editForm.silver_weight}
                      onChange={(e) => setEditForm({ ...editForm, silver_weight: e.target.value })}
                      className="w-full min-h-[42px] px-2.5 py-2 border border-slate-300 rounded-md bg-white"
                    />
                  </div>
                </div>

                {modalInvitation && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                    <div className="p-2.5 bg-white border border-slate-200 rounded space-y-2">
                      <div className="text-xs font-semibold text-navy-900">Feb 6th Session</div>
                      <select
                        value={editForm.feb6_status}
                        onChange={(e) => setEditForm({ ...editForm, feb6_status: e.target.value })}
                        className="w-full min-h-[40px] px-2.5 py-1.5 border border-slate-300 rounded bg-white text-xs"
                      >
                        <option value="">Not recorded</option>
                        {ATTENDANCE_STATUSES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                      <select
                        value={editForm.feb6_slot}
                        disabled={!editForm.feb6_status}
                        onChange={(e) => setEditForm({ ...editForm, feb6_slot: e.target.value })}
                        className="w-full min-h-[40px] px-2.5 py-1.5 border border-slate-300 rounded bg-white text-xs disabled:opacity-50"
                      >
                        <option value="">No M/A/E session</option>
                        {TIME_SLOTS.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="p-2.5 bg-white border border-slate-200 rounded space-y-2">
                      <div className="text-xs font-semibold text-navy-900">Feb 7th Session</div>
                      <select
                        value={editForm.feb7_status}
                        onChange={(e) => setEditForm({ ...editForm, feb7_status: e.target.value })}
                        className="w-full min-h-[40px] px-2.5 py-1.5 border border-slate-300 rounded bg-white text-xs"
                      >
                        <option value="">Not recorded</option>
                        {ATTENDANCE_STATUSES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                      <select
                        value={editForm.feb7_slot}
                        disabled={!editForm.feb7_status}
                        onChange={(e) => setEditForm({ ...editForm, feb7_slot: e.target.value })}
                        className="w-full min-h-[40px] px-2.5 py-1.5 border border-slate-300 rounded bg-white text-xs disabled:opacity-50"
                      >
                        <option value="">No M/A/E session</option>
                        {TIME_SLOTS.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                )}

                <div className="flex flex-col-reverse sm:flex-row justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setIsEditing(false)}
                    className="w-full sm:w-auto min-h-[42px] px-4 py-2 text-sm border border-slate-300 rounded-md bg-white"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={editForm.customer_name.trim().length < 2 || saveMutation.isPending}
                    onClick={() => saveMutation.mutate()}
                    className="w-full sm:w-auto min-h-[42px] px-4 py-2 text-sm font-medium bg-navy-900 text-white rounded-md disabled:opacity-50"
                  >
                    {saveMutation.isPending ? "Saving..." : "Save Changes"}
                  </button>
                </div>
              </div>
            ) : (
              (() => {
                const inv = modalInvitation;
                const feb6 = findDayRecord(inv?.attendance_records, d1, "-02-06");
                const feb7 = findDayRecord(inv?.attendance_records, d2, "-02-07");

                return (
                  <div className="space-y-3">
                    <div className="bg-slate-50 p-3.5 rounded-md border border-slate-200 grid grid-cols-2 gap-3 text-xs">
                      <div>
                        <div className="text-slate-500">Customer ID</div>
                        <div className="font-mono font-semibold text-navy-900 mt-0.5">
                          {modalCustomer.external_customer_id || "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-slate-500">Mobile Number</div>
                        <div className="font-semibold text-navy-900 mt-0.5 tabular-nums">
                          {modalCustomer.mobile_number || "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-slate-500">Category</div>
                        <div className="font-semibold text-navy-900 mt-0.5">
                          {modalCustomer.customer_category || "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-slate-500">Source</div>
                        <div className="font-semibold text-navy-900 mt-0.5">{inv ? inv.source : "—"}</div>
                      </div>
                      <div>
                        <div className="text-slate-500">Invited By</div>
                        <div className="font-semibold text-navy-900 mt-0.5">
                          {inv ? inv.inviting_employee_name || inv.original_inviter_name || "Unassigned" : "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-slate-500">Invitation Status</div>
                        <div className="mt-0.5">
                          {inv ? (
                            <StatusBadge label={inv.invitation_status} variant={statusVariant(inv.invitation_status)} />
                          ) : (
                            "—"
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="bg-slate-50 p-3.5 rounded-md border border-slate-200 grid grid-cols-3 gap-2 text-xs text-center">
                      <div className="bg-white p-2.5 rounded border border-slate-100">
                        <div className="text-slate-400">Gold Weight</div>
                        <div className="font-semibold text-navy-900 mt-0.5 tabular-nums">
                          {fmtMeasure(modalCustomer.gold_weight, "g")}
                        </div>
                      </div>
                      <div className="bg-white p-2.5 rounded border border-slate-100">
                        <div className="text-slate-400">Diamond Carats</div>
                        <div className="font-semibold text-navy-900 mt-0.5 tabular-nums">
                          {fmtMeasure(modalCustomer.diamond_cts, "cts")}
                        </div>
                      </div>
                      <div className="bg-white p-2.5 rounded border border-slate-100">
                        <div className="text-slate-400">Silver Weight</div>
                        <div className="font-semibold text-navy-900 mt-0.5 tabular-nums">
                          {fmtMeasure(modalCustomer.silver_weight, "g")}
                        </div>
                      </div>
                    </div>

                    <div className="bg-slate-50 p-3.5 rounded-md border border-slate-200 grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                      <div className="bg-white p-2.5 rounded border border-slate-100 flex items-center justify-between gap-2">
                        <div>
                          <div className="text-slate-400">Feb 6th Session</div>
                          <div className="font-semibold text-navy-900 mt-0.5">
                            {feb6 ? formatSessionBadge(feb6) : "Not recorded"}
                          </div>
                        </div>
                        {feb6 && <StatusBadge label={feb6.attendance_status} variant={statusVariant(feb6.attendance_status)} />}
                      </div>
                      <div className="bg-white p-2.5 rounded border border-slate-100 flex items-center justify-between gap-2">
                        <div>
                          <div className="text-slate-400">Feb 7th Session</div>
                          <div className="font-semibold text-navy-900 mt-0.5">
                            {feb7 ? formatSessionBadge(feb7) : "Not recorded"}
                          </div>
                        </div>
                        {feb7 && <StatusBadge label={feb7.attendance_status} variant={statusVariant(feb7.attendance_status)} />}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <span className="text-[11px] text-slate-400">
                        {modalCustomer.last_synced_at
                          ? `Last synced ${new Date(modalCustomer.last_synced_at).toLocaleString()}`
                          : ""}
                      </span>
                      <button
                        type="button"
                        onClick={() => setIsEditing(true)}
                        className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-4 py-2 text-xs font-medium bg-navy-900 text-white rounded-md hover:bg-navy-800"
                      >
                        <Edit3 className="w-3.5 h-3.5" /> Edit Details
                      </button>
                    </div>
                  </div>
                );
              })()
            )}
          </div>
        </MobileModal>
      )}
    </div>
  );
};
