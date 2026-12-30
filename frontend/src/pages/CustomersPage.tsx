import React, { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Award,
  Calendar,
  Clock,
  FileSpreadsheet,
  Filter,
  Gem,
  Phone,
  RefreshCw,
  Search,
  Sparkles,
  UserCheck,
  Users,
  X,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import type { WorksheetSectionBResponse, WorksheetSectionBRow } from "../types/api";
import { invalidateHnaOperationalQueries } from "../utils/cacheInvalidation";
import {
  deriveFallbackAnalytics,
  formatSessionLabel,
  formatWeight,
  getRowCellNumber,
  getRowCellText,
  resolveSectionBColumnRoles,
} from "../utils/customerAnalytics";
import { AlertBanner, Card, EmptyState, KpiCard, PageHeader, StatusBadge } from "../components/UI";

function displayOrDash(val: string): string {
  return val && val.trim() !== "" ? val : "—";
}

function sessionDisplayWithCode(raw: string): string {
  if (!raw || raw.trim() === "") return "—";
  const friendly = formatSessionLabel(raw);
  const code = raw.trim().toUpperCase();
  if (friendly === "Morning" && code !== "MORNING") return "Morning (M)";
  if (friendly === "Afternoon" && code !== "AFTERNOON") return "Afternoon (A)";
  if (friendly === "Evening" && code !== "EVENING") return "Evening (E)";
  return friendly;
}

export const CustomersPage: React.FC = () => {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [eventDateFilter, setEventDateFilter] = useState("");
  const [sessionFilter, setSessionFilter] = useState("");
  const [page, setPage] = useState(1);
  const [selectedRow, setSelectedRow] = useState<WorksheetSectionBRow | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const sectionBQuery = useQuery({
    queryKey: ["sheets-section-b", search, sourceFilter, categoryFilter, eventDateFilter, sessionFilter, page],
    placeholderData: (prev) => prev,
    queryFn: async () => {
      const params = new URLSearchParams({ page: String(page), page_size: "50" });
      if (search.trim()) params.set("search", search.trim());
      if (sourceFilter) params.set("source", sourceFilter);
      if (categoryFilter) params.set("category", categoryFilter);
      if (eventDateFilter) params.set("event_date", eventDateFilter);
      if (sessionFilter) params.set("session", sessionFilter);
      return (
        await apiClient.get<WorksheetSectionBResponse>(`/sheets-sync/section-b?${params.toString()}`)
      ).data;
    },
  });

  useEffect(() => {
    if (!selectedRow) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSelectedRow(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedRow]);

  const data = sectionBQuery.data;
  const columns = data?.columns || [];
  const rows = data?.items || [];
  const roles = useMemo(
    () => resolveSectionBColumnRoles(columns, data?.column_roles),
    [columns, data?.column_roles]
  );

  const analytics = useMemo(
    () => data?.analytics ?? deriveFallbackAnalytics(rows, roles),
    [data?.analytics, rows, roles]
  );

  const sourceOptions = useMemo(() => {
    if (data?.source_options && data.source_options.length > 0) return data.source_options;
    return analytics.source_distribution.map((s) => s.label).filter((s) => s !== "Unspecified");
  }, [data?.source_options, analytics.source_distribution]);

  const categoryOptions = useMemo(() => {
    if (data?.category_options && data.category_options.length > 0) return data.category_options;
    return analytics.category_distribution.map((c) => c.label).filter((c) => c !== "Uncategorized");
  }, [data?.category_options, analytics.category_distribution]);

  const totalMatching = data?.total ?? rows.length;
  const totalPages = Math.max(1, data?.total_pages || 1);
  const hasAnyCustomers = analytics.total_customers > 0;
  const hasActiveFilters = Boolean(
    search.trim() || sourceFilter || categoryFilter || eventDateFilter || sessionFilter
  );

  const clearAllFilters = () => {
    setSearch("");
    setSourceFilter("");
    setCategoryFilter("");
    setEventDateFilter("");
    setSessionFilter("");
    setPage(1);
  };

  const toggleCategory = (catLabelOrKey: string) => {
    const val = catLabelOrKey === "__uncategorized__" ? "__uncategorized__" : catLabelOrKey;
    setCategoryFilter((prev) => (prev.toLowerCase() === val.toLowerCase() ? "" : val));
    setPage(1);
  };

  const toggleSource = (srcLabelOrKey: string) => {
    const val = srcLabelOrKey === "__unspecified__" ? "__unspecified__" : srcLabelOrKey;
    setSourceFilter((prev) => (prev.toLowerCase() === val.toLowerCase() ? "" : val));
    setPage(1);
  };

  const toggleEventDate = (dateKey: string) => {
    setEventDateFilter((prev) => (prev === dateKey ? "" : dateKey));
    setPage(1);
  };

  const toggleSession = (sessKey: string, specificDate?: "feb6" | "feb7") => {
    if (specificDate) {
      if (eventDateFilter === specificDate && sessionFilter === sessKey) {
        setEventDateFilter("");
        setSessionFilter("");
      } else {
        setEventDateFilter(specificDate);
        setSessionFilter(sessKey);
      }
    } else {
      setSessionFilter((prev) => (prev === sessKey ? "" : sessKey));
    }
    setPage(1);
  };

  const handleExportExcel = async () => {
    try {
      setExportError(null);
      const params = new URLSearchParams({ export: "xlsx" });
      if (search.trim()) params.set("search", search.trim());
      if (sourceFilter) params.set("source", sourceFilter);
      if (categoryFilter) params.set("category", categoryFilter);
      if (eventDateFilter) params.set("event_date", eventDateFilter);
      if (sessionFilter) params.set("session", sessionFilter);
      const resp = await apiClient.get<Blob>(`/sheets-sync/section-b?${params.toString()}`, {
        responseType: "blob",
      });
      const url = URL.createObjectURL(resp.data);
      const link = document.createElement("a");
      link.href = url;
      link.download = "guest-tracker-customers.xlsx";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setExportError(extractErrorMessage(err));
    }
  };

  const handleRefresh = () => {
    invalidateHnaOperationalQueries(qc);
    sectionBQuery.refetch();
  };

  const coreRoleLetters = useMemo(() => {
    return new Set(Object.values(roles).filter((v): v is string => Boolean(v)));
  }, [roles]);

  const extraDynamicColumns = useMemo(
    () => columns.filter((col) => !coreRoleLetters.has(col.column_letter)),
    [columns, coreRoleLetters]
  );

  const selectedProfile = useMemo(() => {
    if (!selectedRow) return null;
    const headerByLetter = new Map(columns.map((c) => [c.column_letter, c.header]));
    const labelFor = (roleLetter: string | null | undefined, fallback: string) =>
      (roleLetter && headerByLetter.get(roleLetter)) || fallback;

    return {
      custId: getRowCellText(selectedRow, roles.cust_id),
      custIdLabel: labelFor(roles.cust_id, "Cust ID"),
      name: getRowCellText(selectedRow, roles.customer_name) || "Customer Profile",
      nameLabel: labelFor(roles.customer_name, "Customers Name"),
      mobile: getRowCellText(selectedRow, roles.mobile_number),
      mobileLabel: labelFor(roles.mobile_number, "Mobile number"),
      category: getRowCellText(selectedRow, roles.customer_category),
      categoryLabel: labelFor(roles.customer_category, "Cust Category"),
      source: getRowCellText(selectedRow, roles.source),
      sourceLabel: labelFor(roles.source, "Source"),
      inviter: getRowCellText(selectedRow, roles.inviter_name),
      inviterLabel: labelFor(roles.inviter_name, "Cust Invite person"),
      gold: getRowCellText(selectedRow, roles.gold_weight),
      goldNum: getRowCellNumber(selectedRow, roles.gold_weight),
      goldLabel: labelFor(roles.gold_weight, "Gold - Weight"),
      diamond: getRowCellText(selectedRow, roles.diamond_cts),
      diamondNum: getRowCellNumber(selectedRow, roles.diamond_cts),
      diamondLabel: labelFor(roles.diamond_cts, "Diamond - Cts"),
      silver: getRowCellText(selectedRow, roles.silver_weight),
      silverNum: getRowCellNumber(selectedRow, roles.silver_weight),
      silverLabel: labelFor(roles.silver_weight, "Silver - Weight"),
      feb6: getRowCellText(selectedRow, roles.feb6),
      feb6Label: labelFor(roles.feb6, "Feb 6th"),
      feb6Session: getRowCellText(selectedRow, roles.feb6_session),
      feb6SessionLabel: labelFor(roles.feb6_session, "M/A/E (Morning/Afternoon/Evening)"),
      feb7: getRowCellText(selectedRow, roles.feb7),
      feb7Label: labelFor(roles.feb7, "Feb 7th"),
      feb7Session: getRowCellText(selectedRow, roles.feb7_session),
      feb7SessionLabel: labelFor(roles.feb7_session, "M/A/E (Morning/Afternoon/Evening)"),
      extras: extraDynamicColumns.map((col) => ({
        letter: col.column_letter,
        header: col.header,
        value: getRowCellText(selectedRow, col.column_letter),
      })),
    };
  }, [selectedRow, columns, roles, extraDynamicColumns]);

  return (
    <div>
      <PageHeader
        title="Customers"
        subtitle={
          hasAnyCustomers
            ? `Executive portfolio analytics and directory across ${analytics.total_customers} synced guest${
                analytics.total_customers === 1 ? "" : "s"
              }`
            : "Executive customer analytics and searchable guest directory"
        }
        actions={
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <button
              type="button"
              onClick={handleRefresh}
              className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-50 text-navy-900"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${sectionBQuery.isFetching ? "animate-spin" : ""}`} />
              Refresh
            </button>
            <button
              type="button"
              onClick={handleExportExcel}
              disabled={!hasAnyCustomers}
              className="w-full sm:w-auto min-h-[40px] inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 text-xs font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
            >
              <FileSpreadsheet className="w-3.5 h-3.5 text-gold-400" /> Export Excel
            </button>
          </div>
        }
      />

      {data?.last_error_message && (
        <div className="mb-4">
          <AlertBanner type="warning" title="Latest Sync Issue (Showing Last Valid Snapshot)">
            {data.last_error_message}
          </AlertBanner>
        </div>
      )}

      {exportError && (
        <div className="mb-4">
          <AlertBanner type="error" title="Export Failed">
            {exportError}
          </AlertBanner>
        </div>
      )}

      {/* Tier 1: Executive Summary KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 mb-5">
        <KpiCard
          label="Total Customers"
          value={analytics.total_customers.toLocaleString("en-IN")}
          sublabel="Synced records"
          icon={<Users className="w-4 h-4" />}
          accent="navy"
        />
        <KpiCard
          label="Gold Portfolio"
          value={formatWeight(analytics.total_gold_weight, "g")}
          sublabel="Total Gold weight"
          icon={<Award className="w-4 h-4 text-gold-600" />}
          accent="gold"
        />
        <KpiCard
          label="Diamond Carats"
          value={formatWeight(analytics.total_diamond_cts, "cts")}
          sublabel="Total Diamond cts"
          icon={<Gem className="w-4 h-4 text-gold-600" />}
          accent="gold"
        />
        <KpiCard
          label="Silver Portfolio"
          value={formatWeight(analytics.total_silver_weight, "g")}
          sublabel="Total Silver weight"
          icon={<Sparkles className="w-4 h-4 text-slate-500" />}
          accent="navy"
        />
        <KpiCard
          label="Feb 6th Invites"
          value={analytics.feb6_count.toLocaleString("en-IN")}
          sublabel="Day 1 scheduled"
          icon={<Calendar className="w-4 h-4 text-emerald-700" />}
          accent="emerald"
        />
        <KpiCard
          label="Feb 7th Invites"
          value={analytics.feb7_count.toLocaleString("en-IN")}
          sublabel="Day 2 scheduled"
          icon={<Calendar className="w-4 h-4 text-emerald-700" />}
          accent="emerald"
        />
      </div>

      {/* Tier 2: Interactive Analytics Panels (shown only when real customer rows exist) */}
      {hasAnyCustomers && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 mb-5">
          {/* Category Distribution */}
          <Card
            title="Category Distribution"
            subtitle="Click a segment to drill down"
            actions={
              categoryFilter ? (
                <button
                  type="button"
                  onClick={() => setCategoryFilter("")}
                  className="text-[11px] font-medium text-gold-700 hover:underline"
                >
                  Reset
                </button>
              ) : undefined
            }
          >
            {analytics.category_distribution.length === 0 ? (
              <p className="text-xs text-slate-500 py-4">No category classifications recorded.</p>
            ) : (
              <div className="space-y-2.5">
                {analytics.category_distribution.map((cat) => {
                  const pct =
                    analytics.total_customers > 0
                      ? Math.round((cat.count / analytics.total_customers) * 100)
                      : 0;
                  const isActive =
                    categoryFilter.toLowerCase() === cat.label.toLowerCase() ||
                    categoryFilter.toLowerCase() === cat.key.toLowerCase();
                  return (
                    <button
                      key={cat.key}
                      type="button"
                      onClick={() => toggleCategory(cat.key === "__uncategorized__" ? cat.key : cat.label)}
                      className={`w-full text-left p-2.5 rounded-lg border transition-colors ${
                        isActive
                          ? "border-gold-500 bg-gold-50/70"
                          : "border-slate-200 bg-slate-50/50 hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-navy-900 truncate">{cat.label}</span>
                        <span className="font-semibold text-navy-900 tabular-nums shrink-0">
                          {cat.count} <span className="text-slate-500 font-normal">({pct}%)</span>
                        </span>
                      </div>
                      <div className="mt-1.5 h-1.5 w-full bg-slate-200 rounded-full overflow-hidden">
                        <div
                          className={`h-full rounded-full ${isActive ? "bg-gold-500" : "bg-navy-900"}`}
                          style={{ width: `${Math.max(4, pct)}%` }}
                        />
                      </div>
                      <div className="mt-1.5 flex items-center gap-3 text-[11px] text-slate-500 tabular-nums">
                        <span>Gold: {formatWeight(cat.gold_weight, "g")}</span>
                        <span>Dia: {formatWeight(cat.diamond_cts, "cts")}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </Card>

          {/* Source Distribution */}
          <Card
            title="Source Distribution"
            subtitle="Click a bar or branch pill to filter"
            actions={
              sourceFilter ? (
                <button
                  type="button"
                  onClick={() => setSourceFilter("")}
                  className="text-[11px] font-medium text-gold-700 hover:underline"
                >
                  Reset
                </button>
              ) : undefined
            }
          >
            {analytics.source_distribution.length === 0 ? (
              <p className="text-xs text-slate-500 py-4">No source distribution available.</p>
            ) : (
              <div className="space-y-3">
                <div className="h-44 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={analytics.source_distribution.slice(0, 8)}
                      margin={{ top: 6, right: 8, left: -20, bottom: 4 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                      <XAxis dataKey="label" tick={{ fontSize: 10, fill: "#475569" }} interval={0} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 10, fill: "#475569" }} />
                      <Tooltip
                        contentStyle={{
                          borderRadius: 8,
                          borderColor: "#E2E8F0",
                          fontSize: 12,
                        }}
                      />
                      <Bar
                        dataKey="count"
                        name="Customers"
                        radius={[4, 4, 0, 0]}
                        cursor="pointer"
                        onClick={(entry) => {
                          if (entry?.label) {
                            toggleSource(entry.key === "__unspecified__" ? entry.key : String(entry.label));
                          }
                        }}
                      >
                        {analytics.source_distribution.slice(0, 8).map((item) => {
                          const selected =
                            sourceFilter.toLowerCase() === item.label.toLowerCase() ||
                            sourceFilter.toLowerCase() === item.key.toLowerCase();
                          return (
                            <Cell key={item.key} fill={selected ? "#B8860B" : "#0B162C"} />
                          );
                        })}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {analytics.source_distribution.map((src) => {
                    const selected =
                      sourceFilter.toLowerCase() === src.label.toLowerCase() ||
                      sourceFilter.toLowerCase() === src.key.toLowerCase();
                    return (
                      <button
                        key={src.key}
                        type="button"
                        onClick={() => toggleSource(src.key === "__unspecified__" ? src.key : src.label)}
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors ${
                          selected
                            ? "bg-navy-900 text-white border-navy-900"
                            : "bg-white text-slate-700 border-slate-200 hover:border-navy-700"
                        }`}
                      >
                        <span>{src.label}</span>
                        <span className={selected ? "text-gold-400" : "text-slate-400"}>{src.count}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </Card>

          {/* Showcase Dates & Morning/Afternoon/Evening Mix */}
          <Card
            title="Event Dates & Sessions (M/A/E)"
            subtitle="Feb 6th vs Feb 7th session distribution"
            actions={
              eventDateFilter || sessionFilter ? (
                <button
                  type="button"
                  onClick={() => {
                    setEventDateFilter("");
                    setSessionFilter("");
                  }}
                  className="text-[11px] font-medium text-gold-700 hover:underline"
                >
                  Reset
                </button>
              ) : undefined
            }
          >
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => toggleEventDate("feb6")}
                  className={`p-2.5 rounded-lg border text-left transition-colors ${
                    eventDateFilter === "feb6"
                      ? "border-navy-900 bg-navy-900 text-white"
                      : "border-slate-200 bg-slate-50 hover:border-navy-700 text-navy-900"
                  }`}
                >
                  <div className={`text-[11px] font-medium ${eventDateFilter === "feb6" ? "text-gold-400" : "text-slate-500"}`}>
                    Feb 6th (Day 1)
                  </div>
                  <div className="text-lg font-semibold tabular-nums mt-0.5">{analytics.feb6_count}</div>
                </button>
                <button
                  type="button"
                  onClick={() => toggleEventDate("feb7")}
                  className={`p-2.5 rounded-lg border text-left transition-colors ${
                    eventDateFilter === "feb7"
                      ? "border-gold-600 bg-gold-50 border-2 text-navy-900"
                      : "border-slate-200 bg-slate-50 hover:border-gold-500 text-navy-900"
                  }`}
                >
                  <div className="text-[11px] font-medium text-slate-500">Feb 7th (Day 2)</div>
                  <div className="text-lg font-semibold tabular-nums mt-0.5">{analytics.feb7_count}</div>
                </button>
              </div>

              <div className="h-36 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={analytics.session_distribution}
                    margin={{ top: 4, right: 8, left: -20, bottom: 0 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                    <XAxis dataKey="label" tick={{ fontSize: 10, fill: "#475569" }} />
                    <YAxis allowDecimals={false} tick={{ fontSize: 10, fill: "#475569" }} />
                    <Tooltip
                      contentStyle={{
                        borderRadius: 8,
                        borderColor: "#E2E8F0",
                        fontSize: 12,
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Bar
                      dataKey="feb6_count"
                      name="Feb 6th"
                      fill="#0B162C"
                      radius={[3, 3, 0, 0]}
                      cursor="pointer"
                      onClick={(entry) => entry?.key && toggleSession(String(entry.key), "feb6")}
                    />
                    <Bar
                      dataKey="feb7_count"
                      name="Feb 7th"
                      fill="#D4AF37"
                      radius={[3, 3, 0, 0]}
                      cursor="pointer"
                      onClick={(entry) => entry?.key && toggleSession(String(entry.key), "feb7")}
                    />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {analytics.session_distribution.map((s) => {
                  const active = sessionFilter.toLowerCase() === s.key.toLowerCase();
                  return (
                    <button
                      key={s.key}
                      type="button"
                      onClick={() => toggleSession(s.key)}
                      className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border ${
                        active
                          ? "bg-navy-900 text-white border-navy-900"
                          : "bg-white text-slate-700 border-slate-200 hover:border-navy-700"
                      }`}
                    >
                      <Clock className="w-3 h-3 text-gold-500" />
                      <span>{s.label}</span>
                      <span className={active ? "text-gold-400" : "text-slate-400"}>
                        {s.feb6_count + s.feb7_count}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          </Card>
        </div>
      )}

      {/* Tier 3 & 4: Search, Faceted Filters & Curated Customer Directory Cards */}
      <Card
        title="Customer Directory"
        subtitle={
          hasAnyCustomers
            ? `${totalMatching} customer${totalMatching === 1 ? "" : "s"}${hasActiveFilters ? " matching active filters" : " in directory"}`
            : "Awaiting customer entries from Guest Tracker"
        }
        actions={
          hasActiveFilters ? (
            <button
              type="button"
              onClick={clearAllFilters}
              className="inline-flex items-center gap-1 text-xs font-medium text-gold-700 hover:text-navy-900"
            >
              <X className="w-3.5 h-3.5" /> Clear filters
            </button>
          ) : undefined
        }
      >
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2.5 mb-4">
          <div className="relative sm:col-span-2">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
            <input
              aria-label="Search customers"
              placeholder="Search name, Cust ID, mobile, or inviter..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md text-sm"
            />
          </div>

          <select
            aria-label="Filter by Category"
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value);
              setPage(1);
            }}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
          >
            <option value="">All Categories</option>
            {categoryOptions.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Source"
            value={sourceFilter}
            onChange={(e) => {
              setSourceFilter(e.target.value);
              setPage(1);
            }}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
          >
            <option value="">All Sources</option>
            {sourceOptions.map((src) => (
              <option key={src} value={src}>
                {src}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Date"
            value={eventDateFilter}
            onChange={(e) => {
              setEventDateFilter(e.target.value);
              setPage(1);
            }}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
          >
            <option value="">All Dates</option>
            <option value="feb6">Feb 6th</option>
            <option value="feb7">Feb 7th</option>
            <option value="both">Both Days</option>
          </select>

          <select
            aria-label="Filter by Session"
            value={sessionFilter}
            onChange={(e) => {
              setSessionFilter(e.target.value);
              setPage(1);
            }}
            className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white text-sm"
          >
            <option value="">All Sessions</option>
            <option value="M">Morning (M)</option>
            <option value="A">Afternoon (A)</option>
            <option value="E">Evening (E)</option>
          </select>
        </div>

        {hasActiveFilters && (
          <div className="flex flex-wrap items-center gap-2 mb-4 text-xs">
            <span className="inline-flex items-center gap-1 text-slate-500">
              <Filter className="w-3.5 h-3.5" /> Active:
            </span>
            {categoryFilter && (
              <button
                type="button"
                onClick={() => setCategoryFilter("")}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-gold-50 border border-gold-200 text-navy-900 font-medium"
              >
                Category: {categoryFilter === "__uncategorized__" ? "Uncategorized" : categoryFilter}
                <X className="w-3 h-3" />
              </button>
            )}
            {sourceFilter && (
              <button
                type="button"
                onClick={() => setSourceFilter("")}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-navy-900 text-white font-medium"
              >
                Source: {sourceFilter === "__unspecified__" ? "Unspecified" : sourceFilter}
                <X className="w-3 h-3 text-gold-400" />
              </button>
            )}
            {eventDateFilter && (
              <button
                type="button"
                onClick={() => setEventDateFilter("")}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-900 font-medium"
              >
                Date: {eventDateFilter === "feb6" ? "Feb 6th" : eventDateFilter === "feb7" ? "Feb 7th" : "Both Days"}
                <X className="w-3 h-3" />
              </button>
            )}
            {sessionFilter && (
              <button
                type="button"
                onClick={() => setSessionFilter("")}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-gold-50 border border-gold-200 text-navy-900 font-medium"
              >
                Session: {formatSessionLabel(sessionFilter)}
                <X className="w-3 h-3" />
              </button>
            )}
          </div>
        )}

        {sectionBQuery.isError ? (
          <AlertBanner type="error" title="Could Not Load Customers">
            {extractErrorMessage(sectionBQuery.error)}
          </AlertBanner>
        ) : sectionBQuery.isLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5">
            {[1, 2, 3, 4, 5, 6].map((i) => (
              <div key={i} className="h-44 bg-slate-100 rounded-lg animate-pulse" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          hasActiveFilters ? (
            <EmptyState
              icon={<Search className="w-5 h-5" />}
              title="No customers match your selected filters"
              description="Try adjusting your search query or clearing one of the active analytics filters."
              action={
                <button
                  type="button"
                  onClick={clearAllFilters}
                  className="px-4 py-2 text-xs font-medium bg-navy-900 text-white rounded-md hover:bg-navy-800"
                >
                  Clear Filters
                </button>
              }
            />
          ) : (
            <EmptyState
              icon={<Users className="w-5 h-5" />}
              title="No Customer Records Synced Yet"
              description="Executive metrics, distribution charts, and individual guest profiles will populate automatically as customer rows are added to Guest Tracker."
            />
          )
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5">
              {rows.map((row) => {
                const custId = getRowCellText(row, roles.cust_id);
                const name = getRowCellText(row, roles.customer_name) || custId || "Unnamed Customer";
                const category = getRowCellText(row, roles.customer_category);
                const source = getRowCellText(row, roles.source);
                const inviter = getRowCellText(row, roles.inviter_name);
                const mobile = getRowCellText(row, roles.mobile_number);
                const goldVal = getRowCellNumber(row, roles.gold_weight);
                const diamondVal = getRowCellNumber(row, roles.diamond_cts);
                const silverVal = getRowCellNumber(row, roles.silver_weight);
                const feb6 = getRowCellText(row, roles.feb6);
                const feb6Session = getRowCellText(row, roles.feb6_session);
                const feb7 = getRowCellText(row, roles.feb7);
                const feb7Session = getRowCellText(row, roles.feb7_session);

                return (
                  <button
                    key={row.row_number}
                    type="button"
                    onClick={() => setSelectedRow(row)}
                    aria-label={`View profile for ${name}`}
                    className="group text-left bg-white border border-slate-200 hover:border-gold-400 rounded-lg p-4 shadow-sm transition-all flex flex-col justify-between gap-3.5"
                  >
                    <div className="space-y-2.5 w-full">
                      {/* Header */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          {custId && (
                            <span className="inline-block text-[11px] font-semibold tracking-wide text-gold-700 bg-gold-50 border border-gold-200 px-2 py-0.5 rounded mb-1">
                              {custId}
                            </span>
                          )}
                          <h3 className="text-base font-semibold text-navy-900 group-hover:text-navy-700 truncate">
                            {name}
                          </h3>
                        </div>
                        {category && <StatusBadge label={category} variant="gold" />}
                      </div>

                      {/* Source, Inviter & Mobile */}
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
                        {source && <StatusBadge label={source} variant="navy" />}
                        {inviter && (
                          <span className="inline-flex items-center gap-1 truncate">
                            <UserCheck className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                            <span>{inviter}</span>
                          </span>
                        )}
                        {mobile && (
                          <span className="inline-flex items-center gap-1 tabular-nums text-slate-500">
                            <Phone className="w-3 h-3 text-slate-400 shrink-0" />
                            <span>{mobile}</span>
                          </span>
                        )}
                      </div>

                      {/* Jewellery Metrics */}
                      <div className="grid grid-cols-3 gap-2 bg-slate-50 border border-slate-100 rounded-md p-2.5 text-xs">
                        <div>
                          <span className="text-[10px] uppercase tracking-wider text-slate-400 block">Gold</span>
                          <span className="font-semibold text-navy-900 tabular-nums">
                            {formatWeight(goldVal, "g")}
                          </span>
                        </div>
                        <div>
                          <span className="text-[10px] uppercase tracking-wider text-slate-400 block">Diamond</span>
                          <span className="font-semibold text-navy-900 tabular-nums">
                            {formatWeight(diamondVal, "cts")}
                          </span>
                        </div>
                        <div>
                          <span className="text-[10px] uppercase tracking-wider text-slate-400 block">Silver</span>
                          <span className="font-semibold text-navy-900 tabular-nums">
                            {formatWeight(silverVal, "g")}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* Schedule & Profile CTA */}
                    <div className="pt-2 border-t border-slate-100 flex items-center justify-between gap-2 w-full">
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        {(feb6 || feb6Session) && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-navy-900/5 text-navy-900 font-medium">
                            <span>Feb 6:</span>
                            <span>{feb6 || "Scheduled"}</span>
                            {feb6Session && (
                              <span className="text-gold-700 font-semibold">· {formatSessionLabel(feb6Session)}</span>
                            )}
                          </span>
                        )}
                        {(feb7 || feb7Session) && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-gold-50 text-navy-900 border border-gold-200 font-medium">
                            <span>Feb 7:</span>
                            <span>{feb7 || "Scheduled"}</span>
                            {feb7Session && (
                              <span className="text-gold-700 font-semibold">· {formatSessionLabel(feb7Session)}</span>
                            )}
                          </span>
                        )}
                        {!feb6 && !feb6Session && !feb7 && !feb7Session && (
                          <span className="text-slate-400">No showcase dates set</span>
                        )}
                      </div>
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-gold-700 group-hover:translate-x-0.5 transition-transform shrink-0">
                        Profile <ArrowRight className="w-3.5 h-3.5" />
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>

            {totalPages > 1 && (
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
                <span>
                  Page {data?.page || page} of {totalPages} ({totalMatching} total customers)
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

      {/* Tier 5: Slide-Over Customer Profile Drawer (All 13 Fields Cleanly Presented) */}
      {selectedProfile && (
        <div
          className="fixed inset-0 z-50 bg-navy-950/60 flex justify-end"
          onClick={() => setSelectedRow(null)}
        >
          <aside
            role="dialog"
            aria-modal="true"
            aria-label={selectedProfile.name}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg bg-white h-full shadow-2xl flex flex-col overflow-hidden"
          >
            {/* Luxury Navy/Gold Drawer Header */}
            <div className="px-5 py-4 bg-navy-900 text-white border-b border-navy-800 flex items-start justify-between gap-3 shrink-0">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2 mb-1">
                  {selectedProfile.custId && (
                    <span className="px-2 py-0.5 text-[11px] font-semibold rounded bg-navy-800 border border-gold-500/40 text-gold-400">
                      {selectedProfile.custId}
                    </span>
                  )}
                  {selectedProfile.category && <StatusBadge label={selectedProfile.category} variant="gold" />}
                </div>
                <h2 className="text-lg font-semibold tracking-tight truncate">{selectedProfile.name}</h2>
                {selectedProfile.source && (
                  <p className="text-xs text-slate-300 mt-0.5">{selectedProfile.source}</p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setSelectedRow(null)}
                aria-label="Close profile drawer"
                className="w-10 h-10 flex items-center justify-center rounded-md text-slate-300 hover:text-white hover:bg-navy-800 shrink-0"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Structured All-13-Fields Body */}
            <div className="p-5 overflow-y-auto flex-1 space-y-5 bg-slate-50/50">
              {/* Group 1: Client & Attribution */}
              <section className="bg-white border border-slate-200 rounded-lg p-4 space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Client & Attribution Details
                </h3>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                  <div>
                    <span className="text-slate-400 block">{selectedProfile.custIdLabel}</span>
                    <span className="font-semibold text-navy-900 mt-0.5 block">
                      {displayOrDash(selectedProfile.custId)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block">{selectedProfile.nameLabel}</span>
                    <span className="font-semibold text-navy-900 mt-0.5 block">
                      {displayOrDash(selectedProfile.name)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block">{selectedProfile.mobileLabel}</span>
                    <span className="font-medium text-navy-900 mt-0.5 block tabular-nums">
                      {displayOrDash(selectedProfile.mobile)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block">{selectedProfile.categoryLabel}</span>
                    <span className="font-medium text-navy-900 mt-0.5 block">
                      {displayOrDash(selectedProfile.category)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block">{selectedProfile.sourceLabel}</span>
                    <span className="font-medium text-navy-900 mt-0.5 block">
                      {displayOrDash(selectedProfile.source)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block">{selectedProfile.inviterLabel}</span>
                    <span className="font-medium text-navy-900 mt-0.5 block">
                      {displayOrDash(selectedProfile.inviter)}
                    </span>
                  </div>
                </div>
              </section>

              {/* Group 2: Jewellery Portfolio */}
              <section className="bg-white border border-slate-200 rounded-lg p-4 space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Jewellery Portfolio
                </h3>
                <div className="grid grid-cols-3 gap-2.5">
                  <div className="p-3 rounded-md bg-gold-50/70 border border-gold-200">
                    <span className="text-[11px] text-gold-700 font-medium block truncate">
                      {selectedProfile.goldLabel}
                    </span>
                    <span className="text-base font-semibold text-navy-900 tabular-nums mt-1 block">
                      {selectedProfile.gold ? formatWeight(selectedProfile.goldNum, "g") : "—"}
                    </span>
                  </div>
                  <div className="p-3 rounded-md bg-gold-50/70 border border-gold-200">
                    <span className="text-[11px] text-gold-700 font-medium block truncate">
                      {selectedProfile.diamondLabel}
                    </span>
                    <span className="text-base font-semibold text-navy-900 tabular-nums mt-1 block">
                      {selectedProfile.diamond ? formatWeight(selectedProfile.diamondNum, "cts") : "—"}
                    </span>
                  </div>
                  <div className="p-3 rounded-md bg-slate-50 border border-slate-200">
                    <span className="text-[11px] text-slate-600 font-medium block truncate">
                      {selectedProfile.silverLabel}
                    </span>
                    <span className="text-base font-semibold text-navy-900 tabular-nums mt-1 block">
                      {selectedProfile.silver ? formatWeight(selectedProfile.silverNum, "g") : "—"}
                    </span>
                  </div>
                </div>
              </section>

              {/* Group 3: Showcase Schedule & Sessions (Col K+L vs Col M+N strictly separated) */}
              <section className="bg-white border border-slate-200 rounded-lg p-4 space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Showcase Dates & Sessions
                </h3>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                  <div className="p-3.5 rounded-lg border border-slate-200 bg-slate-50/60 space-y-2">
                    <div className="font-semibold text-navy-900 flex items-center gap-1.5">
                      <Calendar className="w-3.5 h-3.5 text-gold-600" />
                      <span>{selectedProfile.feb6Label}</span>
                    </div>
                    <div>
                      <span className="text-slate-400 block">Invitation / Attendance</span>
                      <span className="font-medium text-navy-900 mt-0.5 block">
                        {displayOrDash(selectedProfile.feb6)}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-400 block">Feb 6th {selectedProfile.feb6SessionLabel}</span>
                      <span className="font-medium text-navy-900 mt-0.5 block">
                        {sessionDisplayWithCode(selectedProfile.feb6Session)}
                      </span>
                    </div>
                  </div>

                  <div className="p-3.5 rounded-lg border border-gold-200 bg-gold-50/40 space-y-2">
                    <div className="font-semibold text-navy-900 flex items-center gap-1.5">
                      <Calendar className="w-3.5 h-3.5 text-gold-600" />
                      <span>{selectedProfile.feb7Label}</span>
                    </div>
                    <div>
                      <span className="text-slate-400 block">Invitation / Attendance</span>
                      <span className="font-medium text-navy-900 mt-0.5 block">
                        {displayOrDash(selectedProfile.feb7)}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-400 block">Feb 7th {selectedProfile.feb7SessionLabel}</span>
                      <span className="font-medium text-navy-900 mt-0.5 block">
                        {sessionDisplayWithCode(selectedProfile.feb7Session)}
                      </span>
                    </div>
                  </div>
                </div>
              </section>

              {selectedProfile.extras.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4 space-y-3">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                    Additional Guest Fields
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                    {selectedProfile.extras.map((item) => (
                      <div key={item.letter}>
                        <span className="text-slate-400 block">{item.header}</span>
                        <span className="font-medium text-navy-900 mt-0.5 block">
                          {displayOrDash(item.value)}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              <p className="text-[11px] text-slate-500 text-center">
                Synchronized live from Pothys Swarna Mahal Google Sheets (Guest Tracker).
              </p>
            </div>
          </aside>
        </div>
      )}
    </div>
  );
};
