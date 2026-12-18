import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Building2,
  CalendarDays,
  Download,
  Eye,
  FileSpreadsheet,
  KeyRound,
  LogOut,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Upload,
  Users,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { apiClient, extractErrorMessage } from "../services/apiClient";
import { fetchPagedSearch } from "../utils/paginatedFetch";
import { useAuth } from "../context/AuthContext";
import type { Branch, Employee, EventItem } from "../types/api";
import { AlertBanner, Card, EmptyState, MobileModal, PageHeader, StatusBadge } from "../components/UI";

export const SettingsPage: React.FC = () => {
  const { logout } = useAuth();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const [eventFeedback, setEventFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [branchFeedback, setBranchFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [empFeedback, setEmpFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [pwFeedback, setPwFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [empSearch, setEmpSearch] = useState("");
  const [empBranchFilter, setEmpBranchFilter] = useState("");
  const [empStatusFilter, setEmpStatusFilter] = useState<"all" | "active" | "inactive">("all");
  const [empPage, setEmpPage] = useState(1);
  const [showAddEmployee, setShowAddEmployee] = useState(false);
  const [newEmpCode, setNewEmpCode] = useState("");
  const [newEmpName, setNewEmpName] = useState("");
  const [newEmpBranchId, setNewEmpBranchId] = useState("");
  const [newEmpDesignation, setNewEmpDesignation] = useState("");
  const [newEmpMobile, setNewEmpMobile] = useState("");

  const [viewingEmployee, setViewingEmployee] = useState<Employee | null>(null);
  const [editingEmployee, setEditingEmployee] = useState<Employee | null>(null);
  const [editModalError, setEditModalError] = useState<string | null>(null);
  const [editEmpName, setEditEmpName] = useState("");
  const [editEmpBranchId, setEditEmpBranchId] = useState("");
  const [editEmpDesignation, setEditEmpDesignation] = useState("");
  const [editEmpMobile, setEditEmpMobile] = useState("");
  const [editEmpActive, setEditEmpActive] = useState(true);
  const [editTransferReason, setEditTransferReason] = useState("");
  const [editTransferDate, setEditTransferDate] = useState(() => new Date().toISOString().slice(0, 10));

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

  const employeesQuery = useQuery({
    queryKey: ["employees-settings", empSearch.trim(), empBranchFilter, empStatusFilter, empPage],
    queryFn: async () =>
      fetchPagedSearch<Employee>("/employees", {
        search: empSearch,
        page: empPage,
        pageSize: 50,
        extraParams: {
          branch_id: empBranchFilter || undefined,
          active_only: empStatusFilter === "active" ? true : undefined,
        },
      }),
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

  const invalidateEmployeeQueries = () => {
    qc.invalidateQueries({ queryKey: ["employees-settings"] });
    qc.invalidateQueries({ queryKey: ["employees-all"] });
    qc.invalidateQueries({ queryKey: ["invitations"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
  };

  const createEmployeeMutation = useMutation({
    mutationFn: async () =>
      (
        await apiClient.post<Employee>("/employees", {
          employee_code: newEmpCode.trim(),
          employee_name: newEmpName.trim(),
          current_branch_id: newEmpBranchId ? Number(newEmpBranchId) : null,
          designation: newEmpDesignation.trim() || null,
          mobile_number: newEmpMobile.trim() || null,
          is_active: true,
        })
      ).data,
    onSuccess: (created) => {
      invalidateEmployeeQueries();
      setShowAddEmployee(false);
      setNewEmpCode("");
      setNewEmpName("");
      setNewEmpBranchId("");
      setNewEmpDesignation("");
      setNewEmpMobile("");
      setEmpFeedback({ type: "success", text: `Employee ${created.employee_name} (${created.employee_code}) added.` });
    },
    onError: (err) => setEmpFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const toggleEmployeeActiveMutation = useMutation({
    mutationFn: async (emp: Employee) =>
      (await apiClient.patch<Employee>(`/employees/${emp.id}`, { is_active: !emp.is_active })).data,
    onSuccess: (updated) => {
      invalidateEmployeeQueries();
      setEmpFeedback({
        type: "success",
        text: `${updated.employee_name} marked ${updated.is_active ? "Active" : "Inactive"}.`,
      });
    },
    onError: (err) => setEmpFeedback({ type: "error", text: extractErrorMessage(err) }),
  });

  const updateEmployeeMutation = useMutation({
    mutationFn: async () => {
      if (!editingEmployee) throw new Error("No employee selected");
      const profileChanged =
        editEmpName.trim() !== editingEmployee.employee_name ||
        (editEmpDesignation.trim() || "") !== (editingEmployee.designation || "") ||
        (editEmpMobile.trim() || "") !== (editingEmployee.mobile_number || "") ||
        editEmpActive !== editingEmployee.is_active;

      let latest = editingEmployee;
      if (profileChanged) {
        latest = (
          await apiClient.patch<Employee>(`/employees/${editingEmployee.id}`, {
            employee_name: editEmpName.trim(),
            designation: editEmpDesignation.trim() || null,
            mobile_number: editEmpMobile.trim() || null,
            is_active: editEmpActive,
          })
        ).data;
      }

      const nextBranchId = editEmpBranchId ? Number(editEmpBranchId) : null;
      if (nextBranchId !== null && nextBranchId !== (editingEmployee.current_branch_id ?? null)) {
        latest = (
          await apiClient.post<Employee>(`/employees/${editingEmployee.id}/transfer`, {
            new_branch_id: nextBranchId,
            effective_from: editTransferDate || new Date().toISOString().slice(0, 10),
            transfer_reason: editTransferReason.trim() || "Branch updated in Settings",
          })
        ).data;
      }
      return latest;
    },
    onSuccess: (updated) => {
      invalidateEmployeeQueries();
      setEditModalError(null);
      setEditingEmployee(null);
      setEditTransferReason("");
      setEmpFeedback({ type: "success", text: `Updated ${updated.employee_name}.` });
    },
    onError: (err) => setEditModalError(extractErrorMessage(err)),
  });

  const openEditEmployee = (emp: Employee) => {
    setEmpFeedback(null);
    setEditModalError(null);
    setEditingEmployee(emp);
    setEditEmpName(emp.employee_name);
    setEditEmpBranchId(emp.current_branch_id ? String(emp.current_branch_id) : "");
    setEditEmpDesignation(emp.designation || "");
    setEditEmpMobile(emp.mobile_number || "");
    setEditEmpActive(emp.is_active);
    setEditTransferReason("");
    setEditTransferDate(new Date().toISOString().slice(0, 10));
  };

  const allEmployees = employeesQuery.data?.items || [];
  const empTotal = employeesQuery.data?.total ?? allEmployees.length;
  const empTotalPages = Math.max(1, employeesQuery.data?.total_pages || Math.ceil(empTotal / 50) || 1);
  const filteredEmployees = allEmployees.filter((emp) => {
    if (empStatusFilter === "active" && !emp.is_active) return false;
    if (empStatusFilter === "inactive" && emp.is_active) return false;
    return true;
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

        {/* 3. Employee Management */}
        <Card
          title="Employee Management"
          subtitle={`${allEmployees.filter((e) => e.is_active).length} active of ${employeesQuery.data?.total ?? allEmployees.length} staff members`}
          actions={
            <button
              type="button"
              onClick={() => {
                setEmpFeedback(null);
                setShowAddEmployee((prev) => !prev);
              }}
              className="min-h-[40px] px-3 py-1.5 text-xs font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md inline-flex items-center gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" />
              {showAddEmployee ? "Close Form" : "Add Employee"}
            </button>
          }
        >
          {empFeedback && (
            <div className="mb-3">
              <AlertBanner type={empFeedback.type} title={empFeedback.type === "success" ? "Updated" : "Error"}>
                {empFeedback.text}
              </AlertBanner>
            </div>
          )}

          {showAddEmployee && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                createEmployeeMutation.mutate();
              }}
              className="mb-4 p-4 border border-slate-200 rounded-lg bg-slate-50/70 space-y-3"
            >
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-sm font-semibold text-navy-900">New Employee Record</h4>
                <Users className="w-4 h-4 text-gold-600" />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="new-emp-code" className="block text-xs font-medium text-slate-600 mb-1">
                    Employee Code *
                  </label>
                  <input
                    id="new-emp-code"
                    required
                    minLength={2}
                    placeholder="e.g. EMP-CHR-01"
                    value={newEmpCode}
                    onChange={(e) => setNewEmpCode(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
                <div>
                  <label htmlFor="new-emp-name" className="block text-xs font-medium text-slate-600 mb-1">
                    Employee Name *
                  </label>
                  <input
                    id="new-emp-name"
                    required
                    minLength={2}
                    placeholder="Full name"
                    value={newEmpName}
                    onChange={(e) => setNewEmpName(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
                <div>
                  <label htmlFor="new-emp-branch" className="block text-xs font-medium text-slate-600 mb-1">
                    Branch
                  </label>
                  <select
                    id="new-emp-branch"
                    value={newEmpBranchId}
                    onChange={(e) => setNewEmpBranchId(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  >
                    <option value="">Select branch (optional)</option>
                    {branchesQuery.data?.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.branch_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="new-emp-designation" className="block text-xs font-medium text-slate-600 mb-1">
                    Designation
                  </label>
                  <input
                    id="new-emp-designation"
                    placeholder="e.g. Sales Executive"
                    value={newEmpDesignation}
                    onChange={(e) => setNewEmpDesignation(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label htmlFor="new-emp-mobile" className="block text-xs font-medium text-slate-600 mb-1">
                    Mobile Number
                  </label>
                  <input
                    id="new-emp-mobile"
                    placeholder="10-digit mobile number"
                    value={newEmpMobile}
                    onChange={(e) => setNewEmpMobile(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
              </div>
              <div className="flex flex-col sm:flex-row gap-2 pt-1">
                <button
                  type="submit"
                  disabled={createEmployeeMutation.isPending}
                  className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
                >
                  {createEmployeeMutation.isPending ? "Adding..." : "Save Employee"}
                </button>
                <button
                  type="button"
                  onClick={() => setShowAddEmployee(false)}
                  className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100"
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 mb-4">
            <div className="relative sm:col-span-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3.5" />
              <input
                aria-label="Search employees"
                placeholder="Search name or code..."
                value={empSearch}
                onChange={(e) => {
                  setEmpSearch(e.target.value);
                  setEmpPage(1);
                }}
                className="w-full min-h-[44px] pl-9 pr-3 py-2 border border-slate-300 rounded-md bg-white"
              />
            </div>
            <select
              aria-label="Filter employees by branch"
              value={empBranchFilter}
              onChange={(e) => {
                setEmpBranchFilter(e.target.value);
                setEmpPage(1);
              }}
              className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
            >
              <option value="">All Branches</option>
              {branchesQuery.data?.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.branch_name}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter employees by status"
              value={empStatusFilter}
              onChange={(e) => {
                setEmpStatusFilter(e.target.value as "all" | "active" | "inactive");
                setEmpPage(1);
              }}
              className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
            >
              <option value="all">All Statuses</option>
              <option value="active">Active Only</option>
              <option value="inactive">Inactive Only</option>
            </select>
          </div>

          {filteredEmployees.length === 0 ? (
            <EmptyState
              icon={<Users className="w-5 h-5" />}
              title="No matching employees"
              description="Add an employee record or adjust your search and branch filters."
            />
          ) : (
            <div className="space-y-2.5">
              {filteredEmployees.map((emp) => (
                <div
                  key={emp.id}
                  className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 border border-slate-200 rounded-md bg-slate-50/60"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-navy-900">{emp.employee_name}</span>
                      <span className="text-xs font-mono text-slate-500">{emp.employee_code}</span>
                      <StatusBadge label={emp.is_active ? "Active" : "Inactive"} variant={emp.is_active ? "success" : "danger"} />
                    </div>
                    <div className="text-xs text-slate-600 mt-1">
                      {emp.current_branch_name || "Unassigned branch"}
                      {emp.designation ? ` · ${emp.designation}` : ""}
                      {emp.mobile_number ? ` · ${emp.mobile_number}` : ""}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => setViewingEmployee(emp)}
                      className="min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 inline-flex items-center gap-1"
                    >
                      <Eye className="w-3.5 h-3.5" /> View
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditEmployee(emp)}
                      className="min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 inline-flex items-center gap-1"
                    >
                      <Pencil className="w-3.5 h-3.5" /> Edit
                    </button>
                    <button
                      type="button"
                      disabled={toggleEmployeeActiveMutation.isPending}
                      onClick={() => toggleEmployeeActiveMutation.mutate(emp)}
                      className="min-h-[40px] px-3 py-1.5 text-xs font-medium border border-slate-300 rounded-md bg-white hover:bg-slate-100 disabled:opacity-50"
                    >
                      {emp.is_active ? "Deactivate" : "Activate"}
                    </button>
                  </div>
                </div>
              ))}
              {empTotalPages > 1 && (
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
                  <span>
                    Page {empPage} of {empTotalPages} ({empTotal} total staff)
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={empPage <= 1}
                      onClick={() => setEmpPage((p) => Math.max(1, p - 1))}
                      className="min-h-[38px] px-3 py-1 border border-slate-300 rounded-md bg-white disabled:opacity-50"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={empPage >= empTotalPages}
                      onClick={() => setEmpPage((p) => p + 1)}
                      className="min-h-[38px] px-3 py-1 border border-slate-300 rounded-md bg-white disabled:opacity-50"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </Card>

        {/* 4. Real-Time Google Sheets & Excel Import */}
        <Card
          title="Google Sheets Live Sync & Excel Export"
          subtitle="Connect continuously updated Google Sheets or upload/download Excel workbooks"
          actions={<FileSpreadsheet className="w-4 h-4 text-gold-600" />}
        >
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
            <Link
              to="/sheets-sync"
              className="min-h-[46px] inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-medium bg-gold-600 hover:bg-gold-700 text-white rounded-md"
            >
              <RefreshCw className="w-4 h-4" />
              Google Sheets Sync
            </Link>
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

        {/* 6. Logout */}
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

      {viewingEmployee && (
        <MobileModal
          title={viewingEmployee.employee_name}
          subtitle={`${viewingEmployee.employee_code} · Employee Details`}
          onClose={() => setViewingEmployee(null)}
        >
          <div className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs bg-slate-50 p-3.5 rounded-lg border border-slate-200">
              <div>
                <span className="text-slate-400 block">Current Branch</span>
                <span className="font-semibold text-navy-900">
                  {viewingEmployee.current_branch_name || "Unassigned"}
                </span>
              </div>
              <div>
                <span className="text-slate-400 block">Status</span>
                <div className="mt-0.5">
                  <StatusBadge
                    label={viewingEmployee.is_active ? "Active" : "Inactive"}
                    variant={viewingEmployee.is_active ? "success" : "danger"}
                  />
                </div>
              </div>
              <div>
                <span className="text-slate-400 block">Designation</span>
                <span className="font-medium text-slate-800">{viewingEmployee.designation || "—"}</span>
              </div>
              <div>
                <span className="text-slate-400 block">Mobile Number</span>
                <span className="font-medium text-slate-800">{viewingEmployee.mobile_number || "—"}</span>
              </div>
            </div>

            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-2">
                Branch Assignment History
              </h4>
              {viewingEmployee.branch_history.length === 0 ? (
                <p className="text-xs text-slate-500">No historical branch transfers recorded.</p>
              ) : (
                <div className="space-y-2">
                  {viewingEmployee.branch_history.map((h) => (
                    <div key={h.id} className="p-2.5 border border-slate-200 rounded-md text-xs flex justify-between gap-2">
                      <div>
                        <div className="font-semibold text-navy-900">{h.branch_name || `Branch #${h.branch_id}`}</div>
                        {h.transfer_reason && <div className="text-slate-500 mt-0.5">{h.transfer_reason}</div>}
                      </div>
                      <div className="text-right text-slate-500 shrink-0">
                        <div>From {h.effective_from}</div>
                        <div>{h.effective_to ? `To ${h.effective_to}` : "Current"}</div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="flex flex-col sm:flex-row gap-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  const emp = viewingEmployee;
                  setViewingEmployee(null);
                  openEditEmployee(emp);
                }}
                className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium bg-navy-900 text-white rounded-md"
              >
                Edit Employee
              </button>
              <button
                type="button"
                onClick={() => setViewingEmployee(null)}
                className="w-full sm:w-auto min-h-[44px] px-4 py-2 text-sm font-medium border border-slate-300 rounded-md"
              >
                Close
              </button>
            </div>
          </div>
        </MobileModal>
      )}

      {editingEmployee && (
        <MobileModal
          title={`Edit ${editingEmployee.employee_name}`}
          subtitle={editingEmployee.employee_code}
          onClose={() => setEditingEmployee(null)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              updateEmployeeMutation.mutate();
            }}
            className="space-y-3"
          >
            {editModalError && (
              <AlertBanner type="error" title="Could Not Update Employee">
                {editModalError}
              </AlertBanner>
            )}

            <div>
              <label htmlFor="edit-emp-name" className="block text-xs font-medium text-slate-700 mb-1">
                Employee Name *
              </label>
              <input
                id="edit-emp-name"
                required
                minLength={2}
                value={editEmpName}
                onChange={(e) => setEditEmpName(e.target.value)}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
              />
            </div>

            <div>
              <label htmlFor="edit-emp-branch" className="block text-xs font-medium text-slate-700 mb-1">
                Branch Assignment
              </label>
              <select
                id="edit-emp-branch"
                value={editEmpBranchId}
                onChange={(e) => setEditEmpBranchId(e.target.value)}
                className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
              >
                {editingEmployee.current_branch_id == null && <option value="">Unassigned</option>}
                {branchesQuery.data?.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.branch_name}
                  </option>
                ))}
              </select>
              <p className="text-[11px] text-slate-500 mt-1">
                Reassigning creates a branch history entry while preserving original invitation credit.
              </p>
            </div>

            {Boolean(editEmpBranchId) && Number(editEmpBranchId) !== (editingEmployee.current_branch_id ?? null) && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-3 bg-gold-50/70 border border-gold-200 rounded-md">
                <div>
                  <label htmlFor="edit-transfer-date" className="block text-xs font-medium text-slate-700 mb-1">
                    Transfer Effective Date
                  </label>
                  <input
                    id="edit-transfer-date"
                    type="date"
                    value={editTransferDate}
                    onChange={(e) => setEditTransferDate(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
                <div>
                  <label htmlFor="edit-transfer-reason" className="block text-xs font-medium text-slate-700 mb-1">
                    Transfer Reason
                  </label>
                  <input
                    id="edit-transfer-reason"
                    placeholder="e.g. Branch transfer"
                    value={editTransferReason}
                    onChange={(e) => setEditTransferReason(e.target.value)}
                    className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md bg-white"
                  />
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="edit-emp-designation" className="block text-xs font-medium text-slate-700 mb-1">
                  Designation
                </label>
                <input
                  id="edit-emp-designation"
                  value={editEmpDesignation}
                  onChange={(e) => setEditEmpDesignation(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
              <div>
                <label htmlFor="edit-emp-mobile" className="block text-xs font-medium text-slate-700 mb-1">
                  Mobile Number
                </label>
                <input
                  id="edit-emp-mobile"
                  value={editEmpMobile}
                  onChange={(e) => setEditEmpMobile(e.target.value)}
                  className="w-full min-h-[44px] px-3 py-2 border border-slate-300 rounded-md"
                />
              </div>
            </div>

            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 min-h-[40px]">
              <input
                type="checkbox"
                checked={editEmpActive}
                onChange={(e) => setEditEmpActive(e.target.checked)}
                className="w-4 h-4"
              />
              Active employee (can invite customers)
            </label>

            <div className="flex flex-col sm:flex-row gap-2 pt-2">
              <button
                type="submit"
                disabled={updateEmployeeMutation.isPending}
                className="w-full sm:w-auto min-h-[44px] px-5 py-2 text-sm font-medium bg-navy-900 hover:bg-navy-800 text-white rounded-md disabled:opacity-50"
              >
                {updateEmployeeMutation.isPending ? "Saving..." : "Save Changes"}
              </button>
              <button
                type="button"
                onClick={() => setEditingEmployee(null)}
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
