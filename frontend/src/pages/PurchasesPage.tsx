import React, { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeftRight,
  Award,
  Check,
  Link2,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShoppingBag,
  XCircle,
} from "lucide-react";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import { fetchPagedSearch } from "../utils/paginatedFetch";
import type {
  Branch,
  Customer,
  EventItem,
  Incentive,
  IncentivePolicy,
  Purchase,
  ReconciliationQueueItem,
} from "../types/api";
import {
  AlertBanner,
  Card,
  EmptyState,
  MobileModal,
  PageHeader,
  StatusBadge,
  formatINR,
  statusVariant,
} from "../components/UI";

const ADJUSTMENT_TYPES = [
  { value: "return", label: "Full Return" },
  { value: "partial_return", label: "Partial Return" },
  { value: "cancellation", label: "Bill Cancellation" },
  { value: "correction", label: "Amount Correction" },
];

export const PurchasesPage: React.FC = () => {
  const qc = useQueryClient();

  const [search, setSearch] = useState("");
  const [crossBranchOnly, setCrossBranchOnly] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  // Record purchase form state
  const [eventId, setEventId] = useState("");
  const [invoiceNumber, setInvoiceNumber] = useState("");
  const [invoiceDate, setInvoiceDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [purchasingBranchId, setPurchasingBranchId] = useState("");
  const [customerMode, setCustomerMode] = useState<"known" | "raw">("known");
  const [customerFilter, setCustomerFilter] = useState("");
  const [customerPage, setCustomerPage] = useState(1);
  const [customerId, setCustomerId] = useState("");
  const [selectedCustomerObj, setSelectedCustomerObj] = useState<Customer | null>(null);
  const [externalCustomerId, setExternalCustomerId] = useState("");
  const [customerNameRaw, setCustomerNameRaw] = useState("");
  const [mobileNumberRaw, setMobileNumberRaw] = useState("");
  const [totalAmount, setTotalAmount] = useState("");
  const [goldWeight, setGoldWeight] = useState("");
  const [diamondCts, setDiamondCts] = useState("");
  const [silverWeight, setSilverWeight] = useState("");

  // Reconciliation resolve modal state
  const [resolvingItem, setResolvingItem] = useState<ReconciliationQueueItem | null>(null);
  const [resolveCustomerId, setResolveCustomerId] = useState("");
  const [resolveCustomerFilter, setResolveCustomerFilter] = useState("");
  const [resolveCustomerPage, setResolveCustomerPage] = useState(1);
  const [resolveNotes, setResolveNotes] = useState("");
  const [reconFeedback, setReconFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [reconModalError, setReconModalError] = useState<string | null>(null);

  // Return / Cancellation modal state
  const [adjustingPurchase, setAdjustingPurchase] = useState<Purchase | null>(null);
  const [adjustmentType, setAdjustmentType] = useState("return");
  const [adjustmentDate, setAdjustmentDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [adjustmentAmount, setAdjustmentAmount] = useState("");
  const [adjustmentReason, setAdjustmentReason] = useState("");
  const [referenceCreditNote, setReferenceCreditNote] = useState("");
  const [adjustmentError, setAdjustmentError] = useState<string | null>(null);

  const eventsQuery = useQuery({
    queryKey: ["events"],
    queryFn: async () => (await apiClient.get<EventItem[]>("/events")).data,
  });

  const branchesQuery = useQuery({
    queryKey: ["branches-active"],
    queryFn: async () => (await apiClient.get<Branch[]>("/branches?active_only=true")).data,
  });

  const customersQuery = useQuery({
    queryKey: ["customers-for-purchases", customerFilter.trim(), customerPage],
    enabled: showAddForm && customerMode === "known",
    queryFn: async () =>
      fetchPagedSearch<Customer>("/customers", {
        search: customerFilter,
        page: customerPage,
        pageSize: 100,
      }),
  });

  const reconCustomersQuery = useQuery({
    queryKey: ["customers-for-recon", resolveCustomerFilter.trim(), resolveCustomerPage],
    enabled: Boolean(resolvingItem),
    queryFn: async () =>
      fetchPagedSearch<Customer>("/customers", {
        search: resolveCustomerFilter,
        page: resolveCustomerPage,
        pageSize: 100,
      }),
  });

  const purchasesQuery = useQuery({
    queryKey: ["purchases", crossBranchOnly],
    queryFn: async () =>
      (await apiClient.get<Purchase[]>(`/purchases?cross_branch_only=${crossBranchOnly}`)).data,
  });

  const reconciliationQuery = useQuery({
    queryKey: ["purchases-reconciliation"],
    queryFn: async () =>
      (await apiClient.get<ReconciliationQueueItem[]>("/purchases/reconciliation?status=pending")).data,
  });

  const policiesQuery = useQuery({
    queryKey: ["incentive-policies"],
    queryFn: async () => (await apiClient.get<IncentivePolicy[]>("/incentives/policies")).data,
  });

  const incentivesQuery = useQuery({
    queryKey: ["incentives"],
    queryFn: async () => (await apiClient.get<Incentive[]>("/incentives")).data,
  });

  const events = Array.isArray(eventsQuery.data) ? eventsQuery.data : [];
  const selectedEvent = events.find((e) => String(e.id) === eventId) || events[0];
  const branches = Array.isArray(branchesQuery.data) ? branchesQuery.data : [];
  const participatingBranches = branches.filter((b) => b.is_participating);
  const selectableBranches = participatingBranches.length > 0 ? participatingBranches : branches;

  const customerPageItems = customersQuery.data?.items || [];
  const customers = useMemo(() => {
    if (!selectedCustomerObj || customerPageItems.some((c) => c.id === selectedCustomerObj.id)) {
      return customerPageItems;
    }
    return [selectedCustomerObj, ...customerPageItems];
  }, [customerPageItems, selectedCustomerObj]);
  const customerTotal = customersQuery.data?.total ?? customerPageItems.length;
  const customerTotalPages = Math.max(1, customersQuery.data?.total_pages || Math.ceil(customerTotal / 100) || 1);

  const reconCustomers = reconCustomersQuery.data?.items || [];
  const reconCustomerTotal = reconCustomersQuery.data?.total ?? reconCustomers.length;
  const reconCustomerTotalPages = Math.max(
    1,
    reconCustomersQuery.data?.total_pages || Math.ceil(reconCustomerTotal / 100) || 1
  );

  const filteredResolveCustomers = useMemo(() => {
    const candidates = new Set(resolvingItem?.candidate_customer_ids || []);
    return [...reconCustomers].sort((a, b) => Number(candidates.has(b.id)) - Number(candidates.has(a.id)));
  }, [reconCustomers, resolvingItem]);

  const [incentiveFeedback, setIncentiveFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const invalidateAllPurchaseData = () => {
    invalidateHnaOperationalQueries(qc);
  };

  const incentiveActionMutation = useMutation({
    mutationFn: async ({ id, action }: { id: number; action: "approved" | "rejected" }) =>
      (await apiClient.post(`/incentives/${id}/approve`, { action, remarks: `Updated in Purchases UI (${action})` })).data,
    onSuccess: (_data, vars) => {
      invalidateAllPurchaseData();
      setIncentiveFeedback({
        type: "success",
        text: `Incentive record #${vars.id} marked ${vars.action}.`,
      });
    },
    onError: (err) => setIncentiveFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const recalculateMutation = useMutation({
    mutationFn: async () => (await apiClient.post("/incentives/recalculate")).data,
    onSuccess: (res: { updated_count?: number }) => {
      invalidateAllPurchaseData();
      setIncentiveFeedback({
        type: "success",
        text: `Recalculated ${res?.updated_count ?? 0} incentive record(s) under active policy.`,
      });
    },
    onError: (err) => setIncentiveFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const resetPurchaseForm = () => {
    setInvoiceNumber("");
    setCustomerId("");
    setSelectedCustomerObj(null);
    setCustomerFilter("");
    setCustomerPage(1);
    setExternalCustomerId("");
    setCustomerNameRaw("");
    setMobileNumberRaw("");
    setTotalAmount("");
    setGoldWeight("");
    setDiamondCts("");
    setSilverWeight("");
  };

  const createPurchaseMutation = useMutation({
    mutationFn: async () => {
      const targetEventId = selectedEvent?.id;
      if (!targetEventId) throw new Error("No active event configured. Set up Event Details in Settings first.");
      if (!purchasingBranchId) throw new Error("Please select the purchasing branch.");
      if (customerMode === "known" && !customerId) {
        throw new Error("Please select a customer or switch to Unmatched / ERP Details mode.");
      }
      if (
        customerMode === "raw" &&
        !externalCustomerId.trim() &&
        !customerNameRaw.trim() &&
        !mobileNumberRaw.trim()
      ) {
        throw new Error(
          "Enter at least one customer detail (ERP Customer ID, customer name, or mobile number) so the bill can be matched."
        );
      }

      const payload: Record<string, unknown> = {
        event_id: targetEventId,
        invoice_number: invoiceNumber.trim(),
        invoice_date: invoiceDate,
        purchasing_branch_id: Number(purchasingBranchId),
        total_amount: Number(totalAmount),
        gold_weight: goldWeight ? Number(goldWeight) : 0,
        diamond_cts: diamondCts ? Number(diamondCts) : 0,
        silver_weight: silverWeight ? Number(silverWeight) : 0,
      };

      if (customerMode === "known") {
        payload.customer_id = Number(customerId);
      } else {
        payload.external_customer_id = externalCustomerId.trim() || null;
        payload.customer_name_raw = customerNameRaw.trim() || null;
        payload.mobile_number_raw = mobileNumberRaw.trim() || null;
      }

      return (await apiClient.post<Purchase>("/purchases", payload)).data;
    },
    onSuccess: (created) => {
      invalidateAllPurchaseData();
      resetPurchaseForm();
      setShowAddForm(false);
      if (created.reconciliation_status === "needs_reconciliation" || created.reconciliation_status === "pending") {
        setFeedback({
          type: "success",
          text: `Bill #${created.invoice_number} saved and placed in the Pending Reconciliation Queue for customer matching.`,
        });
      } else if (created.attribution) {
        const crossText = created.attribution.is_cross_branch ? " (Cross-Branch Credit)" : "";
        setFeedback({
          type: "success",
          text: `Bill #${created.invoice_number} recorded and credited to ${created.attribution.original_inviting_employee_name}${crossText}.`,
        });
      } else {
        setFeedback({
          type: "success",
          text: `Bill #${created.invoice_number} recorded.`,
        });
      }
    },
    onError: (err) => setFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const resolveReconMutation = useMutation({
    mutationFn: async () => {
      if (!resolvingItem) throw new Error("No reconciliation item selected");
      if (!resolveCustomerId) throw new Error("Select a matching customer first");
      return (
        await apiClient.post(`/purchases/reconciliation/${resolvingItem.id}/resolve`, {
          customer_id: Number(resolveCustomerId),
          notes: resolveNotes.trim() || null,
        })
      ).data;
    },
    onSuccess: () => {
      const inv = resolvingItem?.invoice_number || "";
      invalidateAllPurchaseData();
      setReconModalError(null);
      setResolvingItem(null);
      setResolveCustomerId("");
      setResolveCustomerFilter("");
      setResolveCustomerPage(1);
      setResolveNotes("");
      setReconFeedback({
        type: "success",
        text: `Bill #${inv} matched and attributed to the original inviting salesperson.`,
      });
    },
    onError: (err) => setReconModalError(extractErrorMessage(err)),
  });

  const openAdjustmentModal = (p: Purchase) => {
    setAdjustmentError(null);
    setAdjustingPurchase(p);
    setAdjustmentType("return");
    setAdjustmentDate(new Date().toISOString().slice(0, 10));
    setAdjustmentAmount(String(p.net_amount));
    setAdjustmentReason("");
    setReferenceCreditNote("");
  };

  const adjustmentMutation = useMutation({
    mutationFn: async () => {
      if (!adjustingPurchase) throw new Error("No purchase selected");
      return (
        await apiClient.post(`/purchases/${adjustingPurchase.id}/adjustments`, {
          adjustment_type: adjustmentType,
          adjustment_date: adjustmentDate,
          adjustment_amount: Number(adjustmentAmount),
          reason: adjustmentReason.trim(),
          reference_credit_note: referenceCreditNote.trim() || null,
        })
      ).data;
    },
    onSuccess: () => {
      const inv = adjustingPurchase?.invoice_number || "";
      invalidateAllPurchaseData();
      setAdjustingPurchase(null);
      setFeedback({
        type: "success",
        text: `Adjustment recorded for Bill #${inv}. Net eligible amount and audit trail updated.`,
      });
    },
    onError: (err) => setAdjustmentError(extractErrorMessage(err)),
  });

  const rows = (Array.isArray(purchasesQuery.data) ? purchasesQuery.data : []).filter((p) => {
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    return (
      (p.customer_name || "").toLowerCase().includes(q) ||
      (p.customer_name_raw || "").toLowerCase().includes(q) ||
      p.invoice_number.toLowerCase().includes(q) ||
      (p.purchasing_branch_name || "").toLowerCase().includes(q) ||
      (p.attribution?.original_inviting_employee_name || "").toLowerCase().includes(q)
    );
  });

  const pendingRecons = Array.isArray(reconciliationQuery.data) ? reconciliationQuery.data : [];
  const policies = Array.isArray(policiesQuery.data) ? policiesQuery.data : [];
  const activePolicy = policies[0];
  const incentiveRows = Array.isArray(incentivesQuery.data) ? incentivesQuery.data : [];

  return (
    <div className="space-y-4">
      <PageHeader
        title="Purchases & Attribution"
        subtitle="Record showroom purchases, resolve unmatched bills, handle returns, and track cross-branch employee credit"
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => {
                purchasesQuery.refetch();
                reconciliationQuery.refetch();
                incentivesQuery.refetch();
              }}
              className="w-full sm:w-auto min-h-[44px] px-3 py-2 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50 inline-flex items-center justify-center gap-1.5"
            >
              <RefreshCw
                className={`w-3.5 h-3.5 ${purchasesQuery.isFetching || reconciliationQuery.isFetching ? "animate-spin" : ""}`}
              />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => {
                setFeedback(null);
                setShowAddForm((prev) => !prev);
              }}
              className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md inline-flex items-center justify-center gap-2"
            >
              <Plus className="w-4 h-4" />
              {showAddForm ? "Close Entry Form" : "Record Purchase"}
            </button>
          </div>
        }
      />

      {feedback && (
        <AlertBanner type={feedback.type} title={feedback.type === "success" ? "Purchase Updated" : "Could Not Save Purchase"}>
          {feedback.text}
        </AlertBanner>
      )}

      {showAddForm && (
        <Card
          title="Record Showroom Purchase"
          subtitle="Cross-branch purchases stay billed at the purchasing branch while attribution stays with the original inviter"
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              createPurchaseMutation.mutate();
            }}
            className="space-y-4"
          >
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="purchase-event" className="block text-xs font-medium text-slate-700 mb-1">
                  Event *
                </label>
                <select
                  id="purchase-event"
                  value={selectedEvent ? String(selectedEvent.id) : ""}
                  onChange={(e) => setEventId(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                >
                  {events.length === 0 && <option value="">No active event</option>}
                  {events.map((ev) => (
                    <option key={ev.id} value={ev.id}>
                      {ev.event_name}
                    </option>
                  ))}
                </select>
                {selectedEvent && (
                  <p className="text-[11px] text-slate-500 mt-1">
                    {selectedEvent.start_date && selectedEvent.end_date
                      ? `Qualifying event window: ${selectedEvent.start_date} to ${selectedEvent.end_date}`
                      : "Event dates are not configured yet (set in Settings)"}
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="purchase-branch" className="block text-xs font-medium text-slate-700 mb-1">
                  Purchasing Branch *
                </label>
                <select
                  id="purchase-branch"
                  required
                  value={purchasingBranchId}
                  onChange={(e) => setPurchasingBranchId(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                >
                  <option value="">Select participating branch</option>
                  {selectableBranches.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.branch_name}
                    </option>
                  ))}
                </select>
                {participatingBranches.length === 0 && branches.length > 0 && (
                  <p className="text-[11px] text-amber-700 mt-1">
                    No branches are currently flagged as participating in Settings; showing all active branches.
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="purchase-invoice-no" className="block text-xs font-medium text-slate-700 mb-1">
                  Invoice / Bill Number *
                </label>
                <input
                  id="purchase-invoice-no"
                  required
                  minLength={2}
                  placeholder="e.g. INV-PADI-2026-001"
                  value={invoiceNumber}
                  onChange={(e) => setInvoiceNumber(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
              </div>

              <div>
                <label htmlFor="purchase-invoice-date" className="block text-xs font-medium text-slate-700 mb-1">
                  Invoice Date *
                </label>
                <input
                  id="purchase-invoice-date"
                  type="date"
                  required
                  value={invoiceDate}
                  onChange={(e) => setInvoiceDate(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
                <p className="text-[11px] text-slate-500 mt-1">
                  Eligibility checks invoice transaction date, not upload date.
                </p>
              </div>
            </div>

            <div className="p-3.5 border border-slate-200 rounded-lg bg-slate-50/60 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <span className="text-xs font-semibold text-navy-900">Customer Identification</span>
                <div className="grid grid-cols-2 gap-1.5 w-full sm:w-auto">
                  <button
                    type="button"
                    onClick={() => setCustomerMode("known")}
                    className={`min-h-[38px] px-3 py-1.5 text-xs font-medium rounded border ${
                      customerMode === "known"
                        ? "bg-navy-900 text-white border-navy-900"
                        : "bg-white text-slate-700 border-slate-300"
                    }`}
                  >
                    Known HNA Customer
                  </button>
                  <button
                    type="button"
                    onClick={() => setCustomerMode("raw")}
                    className={`min-h-[38px] px-3 py-1.5 text-xs font-medium rounded border ${
                      customerMode === "raw"
                        ? "bg-navy-900 text-white border-navy-900"
                        : "bg-white text-slate-700 border-slate-300"
                    }`}
                  >
                    Unmatched / ERP Details
                  </button>
                </div>
              </div>

              {customerMode === "known" ? (
                <div className="space-y-2.5">
                  <input
                    aria-label="Filter customer dropdown"
                    placeholder="Search all customers by name, ERP ID, or mobile..."
                    value={customerFilter}
                    onChange={(e) => {
                      setCustomerFilter(e.target.value);
                      setCustomerPage(1);
                    }}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                  <div>
                    <label htmlFor="purchase-customer-select" className="block text-xs font-medium text-slate-700 mb-1">
                      Select Invited Customer *
                    </label>
                    <select
                      id="purchase-customer-select"
                      required={customerMode === "known"}
                      value={customerId}
                      onChange={(e) => {
                        const val = e.target.value;
                        setCustomerId(val);
                        setSelectedCustomerObj(customers.find((c) => String(c.id) === val) || null);
                      }}
                      className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                    >
                      <option value="">
                        Choose customer ({customers.length} shown{customerTotal > customers.length ? ` of ${customerTotal}` : ""})
                      </option>
                      {customers.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.customer_name}
                          {c.external_customer_id ? ` (${c.external_customer_id})` : ""}
                          {c.mobile_number ? ` · ${c.mobile_number}` : ""}
                        </option>
                      ))}
                    </select>
                    {customerTotal > customerPageItems.length && (
                      <div className="flex flex-wrap items-center justify-between gap-2 mt-1.5 text-[11px] text-slate-600">
                        <span>
                          Showing page {customerPage} of {customerTotalPages} ({customerTotal} total) — type above to search all
                        </span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={customerPage <= 1}
                            onClick={() => setCustomerPage((p) => Math.max(1, p - 1))}
                            className="px-2 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                          >
                            Prev
                          </button>
                          <button
                            type="button"
                            disabled={customerPage >= customerTotalPages}
                            onClick={() => setCustomerPage((p) => p + 1)}
                            className="px-2 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                          >
                            Next
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <div>
                      <label htmlFor="purchase-ext-cust-id" className="block text-xs font-medium text-slate-700 mb-1">
                        ERP Customer ID
                      </label>
                      <input
                        id="purchase-ext-cust-id"
                        placeholder="e.g. CUST-1042"
                        value={externalCustomerId}
                        onChange={(e) => setExternalCustomerId(e.target.value)}
                        className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                      />
                    </div>
                    <div>
                      <label htmlFor="purchase-cust-name-raw" className="block text-xs font-medium text-slate-700 mb-1">
                        Customer Name on Bill
                      </label>
                      <input
                        id="purchase-cust-name-raw"
                        placeholder="Name from bill"
                        value={customerNameRaw}
                        onChange={(e) => setCustomerNameRaw(e.target.value)}
                        className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                      />
                    </div>
                    <div>
                      <label htmlFor="purchase-mobile-raw" className="block text-xs font-medium text-slate-700 mb-1">
                        Mobile Number on Bill
                      </label>
                      <input
                        id="purchase-mobile-raw"
                        placeholder="Mobile number"
                        value={mobileNumberRaw}
                        onChange={(e) => setMobileNumberRaw(e.target.value)}
                        className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                      />
                    </div>
                  </div>
                  <p className="text-[11px] text-slate-600">
                    Provide at least one identifier above (ERP ID, name, or mobile). Unmatched bills enter the Reconciliation Queue without guessing attribution.
                  </p>
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
              <div>
                <label htmlFor="purchase-amount" className="block text-xs font-medium text-slate-700 mb-1">
                  Bill Amount (INR) *
                </label>
                <input
                  id="purchase-amount"
                  type="number"
                  required
                  min="0"
                  step="0.01"
                  placeholder="0.00"
                  value={totalAmount}
                  onChange={(e) => setTotalAmount(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
              </div>
              <div>
                <label htmlFor="purchase-gold" className="block text-xs font-medium text-slate-700 mb-1">
                  Gold (g)
                </label>
                <input
                  id="purchase-gold"
                  type="number"
                  min="0"
                  step="0.001"
                  placeholder="0"
                  value={goldWeight}
                  onChange={(e) => setGoldWeight(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
              </div>
              <div>
                <label htmlFor="purchase-diamond" className="block text-xs font-medium text-slate-700 mb-1">
                  Diamond (Cts)
                </label>
                <input
                  id="purchase-diamond"
                  type="number"
                  min="0"
                  step="0.001"
                  placeholder="0"
                  value={diamondCts}
                  onChange={(e) => setDiamondCts(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
              </div>
              <div>
                <label htmlFor="purchase-silver" className="block text-xs font-medium text-slate-700 mb-1">
                  Silver (g)
                </label>
                <input
                  id="purchase-silver"
                  type="number"
                  min="0"
                  step="0.001"
                  placeholder="0"
                  value={silverWeight}
                  onChange={(e) => setSilverWeight(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
              </div>
            </div>

            <div className="flex flex-col sm:flex-row gap-2">
              <button
                type="submit"
                disabled={createPurchaseMutation.isPending}
                className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
              >
                {createPurchaseMutation.isPending ? "Saving Purchase..." : "Save Purchase"}
              </button>
              <button
                type="button"
                onClick={() => setShowAddForm(false)}
                className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100"
              >
                Cancel
              </button>
            </div>
          </form>
        </Card>
      )}

      {/* Pending Reconciliation Queue */}
      <Card
        title="Pending Reconciliation Queue"
        subtitle={`${pendingRecons.length} bill${pendingRecons.length === 1 ? "" : "s"} needing manual customer verification before employee credit`}
        actions={
          pendingRecons.length > 0 ? (
            <StatusBadge label={`${pendingRecons.length} Pending`} variant="warning" />
          ) : (
            <StatusBadge label="Clear" variant="success" />
          )
        }
      >
        {reconFeedback && (
          <div className="mb-3">
            <AlertBanner type={reconFeedback.type} title={reconFeedback.type === "success" ? "Reconciled" : "Error"}>
              {reconFeedback.text}
            </AlertBanner>
          </div>
        )}

        {pendingRecons.length === 0 ? (
          <p className="text-xs text-slate-500">
            No unmatched or ambiguous bills are currently waiting for reconciliation.
          </p>
        ) : (
          <div className="space-y-2.5">
            {pendingRecons.map((item) => (
              <div
                key={item.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 border border-amber-200 rounded-lg bg-amber-50/50"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-navy-900">
                      Bill #{item.invoice_number || item.purchase_id}
                    </span>
                    <StatusBadge label={item.reason} variant="warning" />
                    <span className="text-xs font-semibold text-navy-900 tabular-nums">
                      {formatINR(item.total_amount)}
                    </span>
                  </div>
                  <div className="text-xs text-slate-600">
                    {item.purchasing_branch_name || "Branch"} · {item.invoice_date || "Date N/A"}
                    {item.customer_name_raw ? ` · Name: ${item.customer_name_raw}` : ""}
                    {item.external_customer_id ? ` · ID: ${item.external_customer_id}` : ""}
                    {item.mobile_number_raw ? ` · Mobile: ${item.mobile_number_raw}` : ""}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setReconFeedback(null);
                    setReconModalError(null);
                    setResolveCustomerId("");
                    setResolveCustomerFilter("");
                    setResolveCustomerPage(1);
                    setResolveNotes("");
                    setResolvingItem(item);
                  }}
                  className="w-full sm:w-auto min-h-[40px] px-3.5 py-1.5 text-xs font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md inline-flex items-center justify-center gap-1.5 shrink-0"
                >
                  <Link2 className="w-3.5 h-3.5" /> Match Customer
                </button>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Recorded Purchases List */}
      <Card>
        <div className="flex flex-col sm:flex-row sm:items-center gap-3 mb-4">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              placeholder="Search by customer name, bill number, branch, or employee..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md"
            />
          </div>
          <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 min-h-[40px] shrink-0">
            <input
              type="checkbox"
              checked={crossBranchOnly}
              onChange={(e) => setCrossBranchOnly(e.target.checked)}
              className="w-4 h-4"
            />
            Cross-Branch Purchases Only
          </label>
        </div>

        {purchasesQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Purchases">
            {extractErrorMessage(purchasesQuery.error)}
          </AlertBanner>
        ) : purchasesQuery.isLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {[1, 2].map((i) => (
              <div key={i} className="h-36 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            icon={<ShoppingBag className="w-5 h-5" />}
            title="No purchases recorded"
            description="Eligible customer purchases will appear here once billed at participating branches."
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {rows.map((p) => {
              const netVal = Number(p.net_amount || 0);
              const totalVal = Number(p.total_amount || 0);
              const hasAdjustments = p.adjustments && p.adjustments.length > 0;
              return (
                <div key={p.id} className="p-4 border border-slate-200 rounded-lg bg-slate-50/50 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-base font-semibold text-navy-900 truncate">
                        {p.customer_name || p.customer_name_raw || "Unmatched Customer"}
                      </div>
                      <div className="text-xs text-slate-500 mt-0.5">
                        Bill #{p.invoice_number} · {p.invoice_date}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="text-base font-semibold text-navy-900 tabular-nums">{formatINR(p.net_amount)}</div>
                      {hasAdjustments && totalVal !== netVal && (
                        <div className="text-[11px] text-slate-500 line-through tabular-nums">
                          {formatINR(p.total_amount)}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2.5 text-xs bg-white p-3 rounded border border-slate-100">
                    <div>
                      <span className="text-slate-400 block">Purchasing Branch</span>
                      <span className="font-semibold text-slate-900">{p.purchasing_branch_name || "—"}</span>
                    </div>
                    <div>
                      <span className="text-slate-400 block">Original Inviting Employee</span>
                      <span className="font-semibold text-navy-900">
                        {p.attribution ? p.attribution.original_inviting_employee_name : "Pending Match"}
                      </span>
                      {p.attribution?.original_inviting_branch_name && (
                        <span className="block text-[11px] text-slate-500">
                          From {p.attribution.original_inviting_branch_name}
                        </span>
                      )}
                    </div>
                  </div>

                  {hasAdjustments && (
                    <div className="p-2.5 rounded border border-rose-200 bg-rose-50/50 space-y-1">
                      <div className="text-[11px] font-semibold text-rose-800 uppercase tracking-wide">
                        Returns / Adjustments
                      </div>
                      {p.adjustments.map((adj) => (
                        <div key={adj.id} className="flex items-center justify-between gap-2 text-xs text-rose-900">
                          <span className="truncate">
                            {adj.adjustment_type.replace("_", " ")}: {adj.reason}
                            {adj.reference_credit_note ? ` (CN ${adj.reference_credit_note})` : ""}
                          </span>
                          <span className="font-semibold shrink-0 tabular-nums">
                            -{formatINR(adj.adjustment_amount)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge
                        label={p.is_event_date_eligible ? "Eligible Event Purchase" : "Outside Event Dates"}
                        variant={p.is_event_date_eligible ? "success" : "danger"}
                      />
                      {(p.reconciliation_status === "needs_reconciliation" || p.reconciliation_status === "pending") && (
                        <StatusBadge label="Needs Reconciliation" variant="warning" />
                      )}
                      {p.reconciliation_status === "no_event_invitation" && (
                        <StatusBadge label="No Event Invitation" variant="neutral" />
                      )}
                      {p.reconciliation_status === "pending_inviter_resolution" && (
                        <StatusBadge label="Pending Inviter" variant="warning" />
                      )}
                      {p.attribution?.is_cross_branch && (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-medium rounded border bg-gold-50 text-gold-700 border-gold-200">
                          <ArrowLeftRight className="w-3 h-3" /> Cross-Branch Credit
                        </span>
                      )}
                    </div>

                    {netVal > 0 && (
                      <button
                        type="button"
                        onClick={() => openAdjustmentModal(p)}
                        className="min-h-[38px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 inline-flex items-center gap-1"
                      >
                        <RotateCcw className="w-3.5 h-3.5" /> Return / Cancel
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* Incentive Policy & Attribution Credit */}
      <Card
        title="Incentives & Policy Status"
        subtitle="Attribution credits are tracked automatically; payout calculation activates only after management approves an official formula"
        actions={
          <div className="flex items-center gap-2">
            {activePolicy?.is_calculation_enabled && (
              <button
                type="button"
                disabled={recalculateMutation.isPending}
                onClick={() => recalculateMutation.mutate()}
                className="min-h-[36px] px-3 py-1 text-xs font-medium bg-navy-900 text-white rounded hover:bg-navy-800 disabled:opacity-50"
              >
                {recalculateMutation.isPending ? "Recalculating..." : "Recalculate"}
              </button>
            )}
            <Award className="w-4 h-4 text-gold-600" />
          </div>
        }
      >
        {incentiveFeedback && (
          <div className="mb-3">
            <AlertBanner
              type={incentiveFeedback.type}
              title={incentiveFeedback.type === "success" ? "Incentive Updated" : "Action Blocked"}
            >
              {incentiveFeedback.text}
            </AlertBanner>
          </div>
        )}

        <div className="mb-4">
          {activePolicy?.is_calculation_enabled ? (
            <AlertBanner type="success" title={`Active Policy: ${activePolicy.policy_name}`}>
              Formula configured and calculation enabled.
            </AlertBanner>
          ) : (
            <AlertBanner
              type="warning"
              title={`${activePolicy?.policy_name || "HNA Event Incentive Policy"} — Pending Management Approval`}
            >
              Incentive percentage calculation is intentionally disabled until management finalizes and approves the official formula. Eligible net purchase amounts remain attributed to the original inviting salesperson.
            </AlertBanner>
          )}
        </div>

        {incentivesQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Incentives">
            {extractErrorMessage(incentivesQuery.error)}
          </AlertBanner>
        ) : incentiveRows.length === 0 ? (
          <p className="text-xs text-slate-500">
            No incentive attribution credits yet. Eligible event purchases automatically create attribution records here.
          </p>
        ) : (
          <div className="space-y-2.5">
            {incentiveRows.map((inc) => {
              const canAct = inc.status !== "cancelled" && inc.status !== "approved" && inc.status !== "rejected";
              return (
                <div
                  key={inc.id}
                  className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 p-3 border border-slate-200 rounded-md bg-slate-50/60"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-navy-900">
                        {inc.employee_name || `Employee #${inc.employee_id}`}
                      </span>
                      <StatusBadge
                        label={inc.status.replace(/_/g, " ")}
                        variant={statusVariant(inc.status)}
                      />
                    </div>
                    <div className="text-xs text-slate-600 mt-0.5">
                      {inc.branch_name || "Inviter Branch"}
                      {inc.invoice_number ? ` · Bill #${inc.invoice_number}` : ""}
                      {inc.customer_name ? ` · ${inc.customer_name}` : ""}
                      {inc.is_cross_branch && inc.purchasing_branch_name
                        ? ` · Purchased at ${inc.purchasing_branch_name}`
                        : ""}
                    </div>
                  </div>
                  <div className="flex flex-col sm:items-end gap-1.5 shrink-0">
                    <div className="text-left sm:text-right">
                      <div className="text-sm font-semibold text-navy-900 tabular-nums">
                        Eligible: {formatINR(inc.eligible_amount)}
                      </div>
                      <div className="text-xs text-slate-500 tabular-nums">
                        Incentive:{" "}
                        {inc.calculated_incentive_amount != null
                          ? formatINR(inc.calculated_incentive_amount)
                          : "Pending formula"}
                      </div>
                    </div>
                    {canAct && (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={!activePolicy?.is_calculation_enabled || incentiveActionMutation.isPending}
                          title={
                            activePolicy?.is_calculation_enabled
                              ? "Approve incentive credit"
                              : "Approval disabled until formula is approved"
                          }
                          onClick={() => incentiveActionMutation.mutate({ id: inc.id, action: "approved" })}
                          className="min-h-[34px] px-2.5 py-1 text-xs font-medium bg-emerald-700 text-white rounded hover:bg-emerald-800 disabled:opacity-40 inline-flex items-center gap-1"
                        >
                          <Check className="w-3 h-3" /> Approve
                        </button>
                        <button
                          type="button"
                          disabled={incentiveActionMutation.isPending}
                          onClick={() => incentiveActionMutation.mutate({ id: inc.id, action: "rejected" })}
                          className="min-h-[34px] px-2.5 py-1 text-xs font-medium border border-rose-300 text-rose-700 bg-white rounded hover:bg-rose-50 disabled:opacity-50 inline-flex items-center gap-1"
                        >
                          <XCircle className="w-3 h-3" /> Reject
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* Reconciliation Resolve Modal */}
      {resolvingItem && (
        <MobileModal
          title={`Match Bill #${resolvingItem.invoice_number || resolvingItem.purchase_id}`}
          subtitle={`${formatINR(resolvingItem.total_amount)} · ${resolvingItem.purchasing_branch_name || "Branch"}`}
          onClose={() => setResolvingItem(null)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              resolveReconMutation.mutate();
            }}
            className="space-y-3"
          >
            {reconModalError && (
              <AlertBanner type="error" title="Could Not Resolve Reconciliation">
                {reconModalError}
              </AlertBanner>
            )}

            <div className="p-3 rounded-md bg-amber-50 border border-amber-200 text-xs text-amber-900 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold">{resolvingItem.reason}</div>
                <div className="mt-0.5">
                  Bill details: {resolvingItem.customer_name_raw || "No name"} · ID:{" "}
                  {resolvingItem.external_customer_id || "—"} · Mobile:{" "}
                  {resolvingItem.mobile_number_raw || "—"}
                </div>
              </div>
            </div>

            <div>
              <label htmlFor="recon-search" className="block text-xs font-medium text-slate-700 mb-1">
                Search HNA Customers
              </label>
              <input
                id="recon-search"
                placeholder="Search customer name, ERP ID, or mobile..."
                value={resolveCustomerFilter}
                onChange={(e) => {
                  setResolveCustomerFilter(e.target.value);
                  setResolveCustomerPage(1);
                }}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>

            <div>
              <label htmlFor="recon-customer-select" className="block text-xs font-medium text-slate-700 mb-1">
                Select Verified Customer *
              </label>
              <select
                id="recon-customer-select"
                required
                value={resolveCustomerId}
                onChange={(e) => setResolveCustomerId(e.target.value)}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                <option value="">
                  Choose customer ({filteredResolveCustomers.length}
                  {reconCustomerTotal > filteredResolveCustomers.length ? ` of ${reconCustomerTotal}` : ""})
                </option>
                {filteredResolveCustomers.map((c) => {
                  const isCandidate = resolvingItem.candidate_customer_ids?.includes(c.id);
                  return (
                    <option key={c.id} value={c.id}>
                      {isCandidate ? "★ Candidate: " : ""}
                      {c.customer_name}
                      {c.external_customer_id ? ` (${c.external_customer_id})` : ""}
                      {c.mobile_number ? ` · ${c.mobile_number}` : ""}
                    </option>
                  );
                })}
              </select>
              {reconCustomerTotal > reconCustomers.length && (
                <div className="flex flex-wrap items-center justify-between gap-2 mt-1.5 text-[11px] text-slate-600">
                  <span>
                    Page {resolveCustomerPage} of {reconCustomerTotalPages} ({reconCustomerTotal} customers)
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={resolveCustomerPage <= 1}
                      onClick={() => setResolveCustomerPage((p) => Math.max(1, p - 1))}
                      className="px-2 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                    >
                      Prev
                    </button>
                    <button
                      type="button"
                      disabled={resolveCustomerPage >= reconCustomerTotalPages}
                      onClick={() => setResolveCustomerPage((p) => p + 1)}
                      className="px-2 py-1 border border-slate-300 rounded bg-white disabled:opacity-50"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>

            <div>
              <label htmlFor="recon-notes" className="block text-xs font-medium text-slate-700 mb-1">
                Verification Notes
              </label>
              <textarea
                id="recon-notes"
                rows={2}
                placeholder="Optional verification remark"
                value={resolveNotes}
                onChange={(e) => setResolveNotes(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>

            <div className="flex flex-col sm:flex-row gap-2 pt-1">
              <button
                type="submit"
                disabled={resolveReconMutation.isPending}
                className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
              >
                {resolveReconMutation.isPending ? "Resolving..." : "Confirm Match"}
              </button>
              <button
                type="button"
                onClick={() => setResolvingItem(null)}
                className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium border border-slate-300 rounded-md"
              >
                Cancel
              </button>
            </div>
          </form>
        </MobileModal>
      )}

      {/* Return / Cancellation Adjustment Modal */}
      {adjustingPurchase && (
        <MobileModal
          title={`Return / Cancel Bill #${adjustingPurchase.invoice_number}`}
          subtitle={`Current Net Amount: ${formatINR(adjustingPurchase.net_amount)}`}
          onClose={() => setAdjustingPurchase(null)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              adjustmentMutation.mutate();
            }}
            className="space-y-3"
          >
            {adjustmentError && (
              <AlertBanner type="error" title="Could Not Save Adjustment">
                {adjustmentError}
              </AlertBanner>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="adj-type" className="block text-xs font-medium text-slate-700 mb-1">
                  Adjustment Type *
                </label>
                <select
                  id="adj-type"
                  value={adjustmentType}
                  onChange={(e) => {
                    const nextType = e.target.value;
                    setAdjustmentType(nextType);
                    if (nextType === "return" || nextType === "cancellation") {
                      setAdjustmentAmount(String(adjustingPurchase.net_amount));
                    }
                  }}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                >
                  {ADJUSTMENT_TYPES.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="adj-date" className="block text-xs font-medium text-slate-700 mb-1">
                  Adjustment Date *
                </label>
                <input
                  id="adj-date"
                  type="date"
                  required
                  value={adjustmentDate}
                  onChange={(e) => setAdjustmentDate(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="adj-amount" className="block text-xs font-medium text-slate-700 mb-1">
                  Adjustment Amount (INR) *
                </label>
                <input
                  id="adj-amount"
                  type="number"
                  required
                  min="0.01"
                  max={adjustingPurchase.net_amount}
                  step="0.01"
                  value={adjustmentAmount}
                  onChange={(e) => setAdjustmentAmount(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
              <div>
                <label htmlFor="adj-credit-note" className="block text-xs font-medium text-slate-700 mb-1">
                  Credit Note Ref
                </label>
                <input
                  id="adj-credit-note"
                  placeholder="Optional CN number"
                  value={referenceCreditNote}
                  onChange={(e) => setReferenceCreditNote(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
            </div>

            <div>
              <label htmlFor="adj-reason" className="block text-xs font-medium text-slate-700 mb-1">
                Reason *
              </label>
              <textarea
                id="adj-reason"
                required
                minLength={3}
                rows={2}
                placeholder="Reason for return, cancellation, or correction"
                value={adjustmentReason}
                onChange={(e) => setAdjustmentReason(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>

            <div className="flex flex-col sm:flex-row gap-2 pt-1">
              <button
                type="submit"
                disabled={adjustmentMutation.isPending}
                className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-rose-700 hover:bg-rose-800 text-white rounded-md disabled:opacity-50"
              >
                {adjustmentMutation.isPending ? "Recording..." : "Save Adjustment"}
              </button>
              <button
                type="button"
                onClick={() => setAdjustingPurchase(null)}
                className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium border border-slate-300 rounded-md"
              >
                Cancel
              </button>
            </div>
          </form>
        </MobileModal>
      )}
    </div>
  );
};
