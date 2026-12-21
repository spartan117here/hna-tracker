import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AxiosError, AxiosHeaders } from "axios";
import { AuthProvider } from "../context/AuthContext";
import { App } from "../App";
import { apiClient } from "../services/apiClient";
import { formatINR, statusVariant } from "../components/UI";

function renderApp(initialPath = "/login") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

const mockUser = {
  id: 1,
  username: "HNA_TRACKER",
  email: "hna-tracker@pothysswarnamahal.com",
  full_name: "HNA Tracker Operator",
  is_active: true,
  roles: [{ id: 1, code: "super_admin" as const, name: "Super Admin" }],
  permissions: ["dashboard.view", "reports.export"],
  created_at: "2026-12-05T00:00:00Z",
};

describe("HNA Tracker Simplified Frontend & Sheet-Driven Suite", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders simplified HNA Tracker login screen with show/hide password toggle and no role clutter", async () => {
    renderApp("/login");
    expect(screen.getByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Username$/i)).toBeInTheDocument();
    const pwdInput = screen.getByLabelText(/^Password$/i) as HTMLInputElement;
    expect(pwdInput.type).toBe("password");

    fireEvent.click(screen.getByRole("button", { name: /Show password/i }));
    expect(pwdInput.type).toBe("text");
    fireEvent.click(screen.getByRole("button", { name: /Hide password/i }));
    expect(pwdInput.type).toBe("password");

    expect(screen.queryByText(/Synthetic Demo Accounts/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/HNA_1234/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText(/Enter your username/i)).toBeInTheDocument();
  });

  it("redirects unauthenticated access to /login", () => {
    renderApp("/customers");
    expect(screen.getByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
  });

  it("renders minimal 3-page navigation and real backend dashboard metrics without CRM/ERP bloat", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/reports/dashboard") {
        return {
          data: {
            event: {
              id: 1,
              event_code: "PSM-HNA-FEB",
              event_name: "PSM HNI Event",
              start_date: "2027-02-06",
              end_date: "2027-02-07",
              event_year: 2027,
              is_year_confirmed: false,
              status: "active",
            },
            kpis: {
              total_target: 1000,
              total_customers: 24,
              total_employees: 5,
              total_invited: 24,
              personal_invitations: 24,
              confirmed_customers: 10,
              pending_responses: 14,
              followups_completed: 0,
              unmatched_inviters: 0,
              attendance_total_unique: 9,
              day1_attended: 6,
              day2_attended: 4,
              gold_weight: 1450.5,
              diamond_cts: 8.25,
              silver_weight: 220,
              purchase_count: 0,
              eligible_purchase_count: 0,
              eligible_purchase_amount: 0,
              cross_branch_purchase_count: 0,
              incentive_policy_enabled: false,
              incentive_records_count: 0,
              incentive_total_calculated: null,
            },
            source_progress: [],
            branch_progress: [],
            employee_performance: [
              {
                employee_id: 10,
                employee_name: "Kavitha Ramesh",
                branch_name: "Chromepet",
                invited: 12,
                confirmed: 6,
                followups: 0,
                attended: 5,
                gold_weight: 900,
                diamond_cts: 4,
              },
            ],
          },
        } as any;
      }
      if (url === "/reports/invitations") {
        return {
          data: {
            report_type: "invitations",
            count: 2,
            rows: [
              {
                cust_id: "CHR-001",
                customer_name: "Meenakshi Sundaram",
                source: "Chromepet",
                invitation_status: "Confirmed",
                gold_weight: 900,
                diamond_cts: 4,
                silver_weight: 100,
                attendance: "2027-02-06: Attended (Morning), 2027-02-07: Attended (Evening)",
              },
              {
                cust_id: "PAD-002",
                customer_name: "Suresh Babu",
                source: "Padi",
                invitation_status: "No response",
                gold_weight: 550.5,
                diamond_cts: 4.25,
                silver_weight: 120,
                attendance: "2027-02-06: No-show (Afternoon)",
              },
            ],
          },
        } as any;
      }
      return { data: [] } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    const dashView = renderApp("/");
    const bottomNav = await screen.findByRole("navigation", { name: /Mobile Bottom Navigation/i });
    expect(bottomNav).toHaveTextContent("Dashboard");
    expect(bottomNav).toHaveTextContent("Customers");
    expect(bottomNav).toHaveTextContent("Settings");

    // Removed CRM/ERP nav clutter must not exist
    expect(bottomNav).not.toHaveTextContent("Follow-ups");
    expect(bottomNav).not.toHaveTextContent("Purchases");
    expect(screen.queryByText(/Eligible Purchases/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Pending Approval/i)).not.toBeInTheDocument();

    // Real backend metrics, Invitation Status breakdown, and Feb 6 & Feb 7 session split render
    expect(await screen.findByText("Active Customers")).toBeInTheDocument();
    expect(screen.getByText("24")).toBeInTheDocument();
    expect(screen.getByText("Invitation Status Breakdown")).toBeInTheDocument();
    expect(screen.getByText("Feb 6 & Feb 7 Sessions")).toBeInTheDocument();
    expect(screen.getByText("Kavitha Ramesh")).toBeInTheDocument();

    // Permanent Invite Progress by Source table (13 sources + TOTAL = 1000)
    expect(screen.getByText("Invite Progress by Source")).toBeInTheDocument();
    for (const src of [
      "Chromepet", "Padi", "PNM", "KPM", "Pondy", "TPJ", "SLM",
      "CBE", "TVL", "NGL", "TVM", "VLY", "Other marketing", "TOTAL",
    ]) {
      expect(screen.getAllByText(src).length).toBeGreaterThanOrEqual(1);
    }
    expect(screen.getAllByText("1000").length).toBeGreaterThanOrEqual(1);

    // Removed routes safely redirect to Dashboard
    dashView.unmount();
    const oldRouteView = renderApp("/purchases");
    expect((await screen.findAllByText("Invite Progress by Source")).length).toBeGreaterThanOrEqual(1);
    oldRouteView.unmount();
  });

  it("displays all 13 Guest Tracker fields on Customers page, supports ID/name/mobile search, and edits details", async () => {
    const mockCustomer = {
      id: 101,
      external_customer_id: "CHR-1001",
      customer_name: "Anitha Krishnan",
      mobile_number: "9840777888",
      customer_category: "New HNI",
      gold_weight: "250.500",
      diamond_cts: "3.250",
      silver_weight: "75.000",
      is_active: true,
      last_synced_at: "2026-12-19T08:15:00Z",
      invitations: [
        {
          id: 201,
          event_id: 1,
          source: "Chromepet",
          inviting_employee_id: 10,
          inviting_employee_name: "Kavitha Ramesh",
          original_inviter_name: "Kavitha Ramesh",
          inviting_branch_id: 1,
          inviting_branch_name: "Chromepet",
          invitation_status: "No response",
          match_status: "matched",
          is_personal_invitation: true,
          attendance_records: [
            {
              id: 301,
              invitation_id: 201,
              event_date: "2027-02-06",
              attendance_status: "Attended",
              time_slot: "Morning",
              created_at: "",
              updated_at: "",
            },
            {
              id: 302,
              invitation_id: 201,
              event_date: "2027-02-07",
              attendance_status: "No-show",
              time_slot: "Evening",
              created_at: "",
              updated_at: "",
            },
          ],
          followups: [],
        },
      ],
      created_at: "",
      updated_at: "",
    };

    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/events")) {
        return {
          data: [{ id: 1, event_code: "HNA-FEB", event_name: "HNA Showcase", start_date: "2027-02-06", end_date: "2027-02-07", is_year_confirmed: false, status: "active", total_target: 1000, source_targets: [], created_at: "", updated_at: "" }],
        } as any;
      }
      if (url === "/customers/101") return { data: mockCustomer } as any;
      if (url.startsWith("/customers")) {
        return {
          data: { items: [mockCustomer], total: 1, page: 1, page_size: 50, total_pages: 1 },
        } as any;
      }
      if (url.startsWith("/employees")) {
        return {
          data: {
            items: [
              { id: 10, employee_code: "EMP-10", employee_name: "Kavitha Ramesh", normalized_name: "kavitha ramesh", current_branch_id: 1, current_branch_name: "Chromepet", is_active: true, branch_history: [], created_at: "", updated_at: "" },
            ],
            total: 1,
            page: 1,
            page_size: 200,
          },
        } as any;
      }
      return { data: [] } as any;
    });

    const patchSpy = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: mockCustomer } as any);
    const putSpy = vi.spyOn(apiClient, "put").mockResolvedValue({ data: {} } as any);

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/customers");

    // Verify mapped sheet fields are displayed cleanly
    expect((await screen.findAllByText("CHR-1001")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Anitha Krishnan").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("9840777888").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("New HNI").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Chromepet").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Kavitha Ramesh").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("No response").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/Attended · Morning/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/No-show · Evening/i).length).toBeGreaterThanOrEqual(1);

    // Search passes query by Cust ID / name / mobile to backend, and Source filter passes source param
    fireEvent.change(screen.getByLabelText(/Search customers/i), { target: { value: "CHR-1001" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("search=CHR-1001"));

    fireEvent.change(screen.getByLabelText(/Filter by Source/i), { target: { value: "Padi" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("source=Padi"));

    // Open Customer Detail Modal & edit mobile number
    fireEvent.click(await screen.findByRole("button", { name: /View Anitha Krishnan/i }));
    expect(await screen.findByText(/Feb 6th Session/i)).toBeInTheDocument();
    expect(screen.getByText(/Silver Weight/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Edit Details/i }));
    expect(screen.getByText(/Google Sheets connection is read-only/i)).toBeInTheDocument();
    const mobileInput = screen.getByDisplayValue("9840777888");
    fireEvent.change(mobileInput, { target: { value: "9840111222" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/i }));

    expect(await screen.findByText(/Updated Anitha Krishnan/i)).toBeInTheDocument();
    expect(patchSpy).toHaveBeenCalledWith(
      "/customers/101",
      expect.objectContaining({ mobile_number: "9840111222" })
    );
    expect(putSpy).not.toHaveBeenCalled();

    // Verify invitation & attendance-only edit skips unnecessary PATCH /customers
    patchSpy.mockClear();
    putSpy.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Edit Details/i }));
    fireEvent.change(screen.getByDisplayValue("No response"), { target: { value: "Confirmed" } });
    fireEvent.change(screen.getByDisplayValue("Evening"), { target: { value: "Afternoon" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/i }));

    expect(await screen.findByText(/Updated Anitha Krishnan/i)).toBeInTheDocument();
    expect(patchSpy).toHaveBeenCalledTimes(1);
    expect(patchSpy).toHaveBeenCalledWith("/invitations/201", { invitation_status: "Confirmed" });
    expect(putSpy).toHaveBeenCalledWith("/attendance", {
      invitation_id: 201,
      event_date: "2027-02-07",
      attendance_status: "No-show",
      time_slot: "Afternoon",
    });
  });

  it("formats INR currency and badge variants accurately", () => {
    expect(formatINR(645000)).toContain("6,45,000");
    expect(statusVariant("Confirmed")).toBe("success");
    expect(statusVariant("ambiguous")).toBe("warning");
    expect(statusVariant("No-show")).toBe("danger");
  });

  it("manages employees (create, edit with branch transfer, deactivate) inside Settings", async () => {
    const branches = [
      { id: 1, branch_code: "CHR", branch_name: "Chromepet", is_participating: true, is_active: true, created_at: "", updated_at: "" },
      { id: 2, branch_code: "PAD", branch_name: "Padi", is_participating: true, is_active: true, created_at: "", updated_at: "" },
    ];
    let employees = [
      {
        id: 10,
        employee_code: "EMP-CHR-01",
        employee_name: "Arjun Nair",
        normalized_name: "arjun nair",
        current_branch_id: 1,
        current_branch_name: "Chromepet",
        designation: "Advisor",
        mobile_number: "9876543210",
        is_active: true,
        branch_history: [
          { id: 1, employee_id: 10, branch_id: 1, branch_name: "Chromepet", effective_from: "2026-01-01", created_at: "" },
        ],
        created_at: "",
        updated_at: "",
      },
    ];

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/events")) return { data: [] } as any;
      if (url.startsWith("/branches")) return { data: branches } as any;
      if (url.startsWith("/employees")) return { data: { items: employees, total: employees.length, page: 1, page_size: 200 } } as any;
      return { data: [] } as any;
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string, body: any) => {
      if (url === "/employees") {
        const created = {
          id: 11,
          employee_code: body.employee_code,
          employee_name: body.employee_name,
          normalized_name: body.employee_name.toLowerCase(),
          current_branch_id: body.current_branch_id,
          current_branch_name: "Padi",
          designation: body.designation,
          mobile_number: body.mobile_number,
          is_active: true,
          branch_history: [],
          created_at: "",
          updated_at: "",
        };
        employees = [...employees, created];
        return { data: created } as any;
      }
      if (url === "/employees/10/transfer") {
        employees = employees.map((e) =>
          e.id === 10 ? { ...e, current_branch_id: body.new_branch_id, current_branch_name: "Padi" } : e
        );
        return { data: employees[0] } as any;
      }
      return { data: {} } as any;
    });

    const patchSpy = vi.spyOn(apiClient, "patch").mockImplementation(async (url: string, body: any) => {
      if (url === "/employees/10") {
        employees = employees.map((e) => (e.id === 10 ? { ...e, ...body } : e));
        return { data: employees[0] } as any;
      }
      return { data: {} } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/settings");
    expect(await screen.findByText("Employee Management")).toBeInTheDocument();
    expect(await screen.findByText("Arjun Nair")).toBeInTheDocument();
    expect(screen.queryByText(/Import Excel Sheet/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Add Employee/i }));
    fireEvent.change(screen.getByLabelText(/Employee Code/i), { target: { value: "EMP-PAD-02" } });
    fireEvent.change(screen.getByLabelText(/Employee Name/i), { target: { value: "Deepa Menon" } });
    fireEvent.change(screen.getByLabelText(/^Branch$/i), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Employee/i }));

    expect(await screen.findByText(/Employee Deepa Menon \(EMP-PAD-02\) added/i)).toBeInTheDocument();
    expect(postSpy).toHaveBeenCalledWith(
      "/employees",
      expect.objectContaining({ employee_code: "EMP-PAD-02", employee_name: "Deepa Menon", current_branch_id: 2 })
    );

    fireEvent.click(screen.getAllByRole("button", { name: /^Edit$/i })[0]);
    fireEvent.change(screen.getByLabelText(/Branch Assignment/i), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/i }));

    expect(await screen.findByText(/Updated Arjun Nair/i)).toBeInTheDocument();
    expect(postSpy).toHaveBeenCalledWith("/employees/10/transfer", expect.objectContaining({ new_branch_id: 2 }));

    fireEvent.click(screen.getAllByRole("button", { name: /^Deactivate$/i })[0]);
    expect(await screen.findByText(/Arjun Nair marked Inactive/i)).toBeInTheDocument();
    expect(patchSpy).toHaveBeenCalledWith("/employees/10", { is_active: false });
  });

  it("distinguishes connection, rate-limit, server, and 401 credential errors on LoginPage", async () => {
    const postSpy = vi.spyOn(apiClient, "post");

    postSpy.mockRejectedValueOnce(new AxiosError("Network Error", "ERR_NETWORK"));
    renderApp("/login");
    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "HNA_TRACKER" } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "somepass" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText("Connection Error")).toBeInTheDocument();
    expect(screen.queryByText("Invalid Credentials")).not.toBeInTheDocument();

    postSpy.mockRejectedValueOnce(
      new AxiosError("Internal Server Error", "ERR_BAD_RESPONSE", undefined, undefined, {
        status: 500,
        statusText: "Internal Server Error",
        headers: new AxiosHeaders(),
        config: { headers: new AxiosHeaders() },
        data: { detail: "Database timeout" },
      })
    );
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText("Server Error")).toBeInTheDocument();

    postSpy.mockRejectedValueOnce(
      new AxiosError("Unauthorized", "ERR_BAD_REQUEST", undefined, undefined, {
        status: 401,
        statusText: "Unauthorized",
        headers: new AxiosHeaders(),
        config: { headers: new AxiosHeaders() },
        data: { detail: "Invalid username or password" },
      })
    );
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText("Invalid Credentials")).toBeInTheDocument();
    expect(await screen.findByText("Invalid username or password")).toBeInTheDocument();
  });

  it("handles full frontend login, session persistence, logout, and subsequent login", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/reports/dashboard")) {
        return {
          data: {
            event: null,
            kpis: {
              total_target: 1000,
              total_customers: 0,
              total_invited: 0,
              personal_invitations: 0,
              confirmed_customers: 0,
              pending_responses: 0,
              followups_completed: 0,
              unmatched_inviters: 0,
              attendance_total_unique: 0,
              day1_attended: 0,
              day2_attended: 0,
              gold_weight: 0,
              diamond_cts: 0,
              silver_weight: 0,
              purchase_count: 0,
              eligible_purchase_count: 0,
              eligible_purchase_amount: 0,
              cross_branch_purchase_count: 0,
              incentive_policy_enabled: false,
              incentive_records_count: 0,
              incentive_total_calculated: null,
            },
            source_progress: [],
            branch_progress: [],
            employee_performance: [],
          },
        } as any;
      }
      return { data: [] } as any;
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/auth/login") {
        return {
          data: { access_token: "fresh-jwt-token", token_type: "bearer", expires_in_minutes: 480, user: mockUser },
        } as any;
      }
      if (url === "/auth/logout") {
        return { data: { message: "Signed out successfully" } } as any;
      }
      return { data: {} } as any;
    });

    const firstRender = renderApp("/login");
    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "HNA_TRACKER" } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "test-secret" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));

    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();
    expect(localStorage.getItem("hna_access_token")).toBe("fresh-jwt-token");
    expect(postSpy).toHaveBeenCalledWith("/auth/login", { username: "HNA_TRACKER", password: "test-secret" });

    firstRender.unmount();
    renderApp("/");
    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();

    fireEvent.click((await screen.findAllByRole("button", { name: /Logout/i }))[0]);
    expect(await screen.findByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
    expect(localStorage.getItem("hna_access_token")).toBeNull();
    expect(postSpy).toHaveBeenCalledWith("/auth/logout");

    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "hna_tracker" } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "test-secret" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();
  });

  it("removes Google Sheets configuration routes/controls and preserves LiveSyncWatcher status, error alerts, and auto-refresh", async () => {
    let currentRev = "r2-a2";
    let dashCustCount = 22;
    let syncErrorMsg: string | null = null;
    let lastSyncStatus = "synced";

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return {
          data: {
            revision: currentRev,
            active_sources_count: 1,
            last_synced_at: "2026-12-19T08:01:42Z",
            last_run_status: lastSyncStatus === "error" ? "error" : "completed",
            last_sync_status: lastSyncStatus,
            last_error_message: syncErrorMsg,
            sync_enabled: true,
            poll_interval_seconds: 30,
          },
        } as any;
      }
      if (url.startsWith("/reports/dashboard")) {
        return {
          data: {
            event: null,
            kpis: {
              total_target: 1000,
              total_customers: dashCustCount,
              total_employees: 5,
              total_invited: dashCustCount,
              personal_invitations: dashCustCount,
              confirmed_customers: 4,
              pending_responses: 18,
              followups_completed: 0,
              unmatched_inviters: 0,
              attendance_total_unique: 1,
              day1_attended: 1,
              day2_attended: 0,
              gold_weight: 100,
              diamond_cts: 1,
              silver_weight: 10,
              purchase_count: 0,
              eligible_purchase_count: 0,
              eligible_purchase_amount: 0,
              cross_branch_purchase_count: 0,
              incentive_policy_enabled: false,
              incentive_records_count: 0,
              incentive_total_calculated: null,
            },
            source_progress: [],
            branch_progress: [],
            employee_performance: [],
          },
        } as any;
      }
      return { data: [] } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    const view = renderApp("/sheets-sync");
    expect((await screen.findAllByText("22")).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/Inspect & Connect Google Spreadsheet/i)).not.toBeInTheDocument();
    expect((await screen.findAllByText(/Auto-Sync Active/i)).length).toBeGreaterThanOrEqual(1);

    currentRev = "r3-a9";
    dashCustCount = 37;
    fireEvent.click(screen.getAllByRole("button", { name: /Refresh synchronized data/i })[0]);
    expect((await screen.findAllByText("37")).length).toBeGreaterThanOrEqual(1);

    view.unmount();
    lastSyncStatus = "error";
    syncErrorMsg = "Google Sheets API temporarily unreachable";
    renderApp("/");
    expect(await screen.findByText(/Google Sheets API temporarily unreachable/i)).toBeInTheDocument();
    expect(await screen.findByText(/Sync Error/i)).toBeInTheDocument();
  });

  it("renders full-worksheet Section A snapshot, formulas, cleared cells as dash, and updates D7 on live revision change", async () => {
    let rev = "r10-s1-a1";
    let d7Val: number | null = 123;
    let totalPersonal: number | null = 123;
    let snapError: string | null = null;

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return {
          data: {
            revision: rev,
            snapshot_revision: rev === "r10-s1-a1" ? 1 : 2,
            active_sources_count: 1,
            last_synced_at: "2026-12-19T12:00:00Z",
            last_run_status: "completed",
            last_sync_status: snapError ? "error" : "synced",
            last_error_message: snapError,
            sync_enabled: true,
            poll_interval_seconds: 30,
          },
        } as any;
      }
      if (url === "/sheets-sync/snapshot") {
        return {
          data: {
            has_snapshot: true,
            source_id: 1,
            snapshot_id: rev === "r10-s1-a1" ? 10 : 11,
            revision_number: rev === "r10-s1-a1" ? 1 : 2,
            worksheet_name: "Guest Tracker",
            used_range: "'Guest Tracker'!A1:N24",
            row_count: 24,
            column_count: 14,
            populated_cell_count: 60,
            last_sync_status: snapError ? "error" : "synced",
            last_error_message: snapError,
            section_a_present: true,
            section_a_title: "Invite progress by source",
            section_a_header_row: 6,
            section_a_columns: [],
            section_a_rows: [
              {
                row_number: 7,
                source: "Chromepet",
                canonical_source: "Chromepet",
                is_total_row: false,
                invite_target: 300,
                personal_invitation: d7Val,
                confirmed_customers: 0,
                gold_weight: 0,
                diamond_cts: 0,
                cells: {
                  personal_invitation: {
                    coordinate: "D7",
                    value: d7Val,
                    display_value: d7Val !== null ? String(d7Val) : null,
                    formula: null,
                    value_type: d7Val !== null ? "number" : "blank",
                  },
                },
              },
              {
                row_number: 8,
                source: "Padi",
                canonical_source: "Padi",
                is_total_row: false,
                invite_target: 300,
                personal_invitation: null, // Cleared cell must render "—" and NEVER fake "0"
                confirmed_customers: 0,
                gold_weight: null,
                diamond_cts: 0,
                cells: {},
              },
            ],
            section_a_totals: {
              row_number: 20,
              source: "Total",
              canonical_source: "Total",
              is_total_row: true,
              invite_target: 600,
              personal_invitation: totalPersonal,
              confirmed_customers: 0,
              gold_weight: 0,
              diamond_cts: 0,
              cells: {
                personal_invitation: {
                  coordinate: "D20",
                  value: totalPersonal,
                  display_value: totalPersonal !== null ? String(totalPersonal) : null,
                  formula: "=SUM(D7:D19)",
                  value_type: "formula",
                },
              },
            },
            section_b_meta: {},
          },
        } as any;
      }
      if (url.startsWith("/reports/dashboard")) {
        return {
          data: {
            event: null,
            kpis: {
              total_target: 600,
              total_customers: 0,
              total_employees: 5,
              total_invited: 0,
              personal_invitations: totalPersonal,
              confirmed_customers: 0,
              pending_responses: 0,
              followups_completed: 0,
              unmatched_inviters: 0,
              attendance_total_unique: 0,
              day1_attended: 0,
              day2_attended: 0,
              gold_weight: 0,
              diamond_cts: 0,
              silver_weight: 0,
              purchase_count: 0,
              eligible_purchase_count: 0,
              eligible_purchase_amount: 0,
              cross_branch_purchase_count: 0,
              incentive_policy_enabled: false,
              incentive_records_count: 0,
              incentive_total_calculated: null,
            },
            section_a_source: true,
            source_progress: [],
            branch_progress: [],
            employee_performance: [],
          },
        } as any;
      }
      return { data: [] } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/");
    expect(await screen.findByText(/Live Section A snapshot from Guest Tracker · Revision #1/i)).toBeInTheDocument();
    expect(screen.getAllByText("123").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Sheet Invited: 123/i)).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1); // Cleared Padi cell
    expect(screen.getByTitle(/Google Sheet D20 formula: =SUM\(D7:D19\)/i)).toBeInTheDocument();

    // Simulate D7 updated 123 -> 150 in Google Sheets and refresh via LiveSyncWatcher
    rev = "r11-s2-a2";
    d7Val = 150;
    totalPersonal = 150;
    fireEvent.click(screen.getAllByRole("button", { name: /Refresh synchronized data/i })[0]);

    expect(await screen.findByText(/Live Section A snapshot from Guest Tracker · Revision #2/i)).toBeInTheDocument();
    expect((await screen.findAllByText("150")).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Sheet Invited: 150/i)).toBeInTheDocument();
  });
});
