import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, Search, ShoppingBag } from "lucide-react";
import { apiClient } from "../services/apiClient";
import type { Purchase } from "../types/api";
import { Card, EmptyState, PageHeader, StatusBadge, formatINR } from "../components/UI";

export const PurchasesPage: React.FC = () => {
  const [search, setSearch] = useState("");
  const [crossBranchOnly, setCrossBranchOnly] = useState(false);

  const purchasesQuery = useQuery({
    queryKey: ["purchases", crossBranchOnly],
    queryFn: async () =>
      (await apiClient.get<Purchase[]>(`/purchases?cross_branch_only=${crossBranchOnly}`)).data,
  });

  const rows = (purchasesQuery.data || []).filter((p) => {
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    return (
      (p.customer_name || "").toLowerCase().includes(q) ||
      p.invoice_number.toLowerCase().includes(q) ||
      (p.purchasing_branch_name || "").toLowerCase().includes(q)
    );
  });

  return (
    <div>
      <PageHeader
        title="Purchases"
        subtitle="View customer purchases, purchasing branch, and original inviting employee credit"
      />

      <Card>
        <div className="flex flex-col sm:flex-row sm:items-center gap-3 mb-4">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              placeholder="Search by customer name, bill number, or branch..."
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

        {rows.length === 0 ? (
          <EmptyState
            icon={<ShoppingBag className="w-5 h-5" />}
            title="No purchases recorded"
            description="Eligible customer purchases will appear here once billed at participating branches."
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {rows.map((p) => (
              <div key={p.id} className="p-4 border border-slate-200 rounded-lg bg-slate-50/50 space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-base font-semibold text-navy-900 truncate">{p.customer_name || "Customer"}</div>
                    <div className="text-xs text-slate-500 mt-0.5">
                      Bill #{p.invoice_number} · {p.invoice_date}
                    </div>
                  </div>
                  <div className="text-right shrink-0">
                    <div className="text-base font-semibold text-navy-900 tabular-nums">{formatINR(p.net_amount)}</div>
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

                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge
                    label={p.is_event_date_eligible ? "Eligible Event Purchase" : "Outside Event Dates"}
                    variant={p.is_event_date_eligible ? "success" : "danger"}
                  />
                  {p.attribution?.is_cross_branch && (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-medium rounded border bg-gold-50 text-gold-700 border-gold-200">
                      <ArrowLeftRight className="w-3 h-3" /> Cross-Branch Credit
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};
