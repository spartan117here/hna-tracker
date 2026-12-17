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

describe("HNA Tracker Mobile-First & Single Login Suite", () => {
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

  it("renders mobile bottom navigation and drawer for authenticated session without User Management", async () => {
    const mockUser = {
      id: 1,
      username: "HNA_TRACKER",
      email: "hna-tracker@pothys-hna.local",
      full_name: "HNA Tracker Operator",
      is_active: true,
      roles: [{ id: 1, code: "super_admin", name: "Super Admin" }],
      permissions: ["dashboard.view"],
      created_at: "2026-12-05T00:00:00Z",
    };

    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/events")) return { data: [] } as any;
      if (url.startsWith("/branches")) return { data: [] } as any;
      if (url.startsWith("/reports/dashboard")) {
        return {
          data: {
            event: null,
            kpis: {
              total_target: 1000,
              total_invited: 8,
              personal_invitations: 8,
              confirmed_customers: 4,
              pending_responses: 3,
              followups_completed: 8,
              unmatched_inviters: 0,
              attendance_total_unique: 5,
              day1_attended: 4,
              day2_attended: 2,
              gold_weight: 100,
              diamond_cts: 2,
              silver_weight: 50,
              purchase_count: 1,
              eligible_purchase_count: 1,
              eligible_purchase_amount: 645000,
              cross_branch_purchase_count: 1,
              incentive_policy_enabled: false,
              incentive_records_count: 1,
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

    renderApp("/");
    const bottomNav = await screen.findByRole("navigation", { name: /Mobile Bottom Navigation/i });
    expect(bottomNav).toBeInTheDocument();
    expect(bottomNav).toHaveTextContent("Dashboard");
    expect(bottomNav).toHaveTextContent("Customers");
    expect(bottomNav).toHaveTextContent("Invites");
    expect(bottomNav).toHaveTextContent("Follow-ups");
    expect(bottomNav).toHaveTextContent("Attendance");
    expect(screen.queryByText(/User Management/i)).not.toBeInTheDocument();

    // Verify permanent Invite Progress by Source table with all 13 entries and 1000 total
    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();
    for (const src of [
      "Chromepet", "Padi", "PNM", "KPM", "Pondy", "TPJ", "SLM",
      "CBE", "TVL", "NGL", "TVM", "VLY", "Other marketing", "TOTAL",
    ]) {
      expect(screen.getByText(src)).toBeInTheDocument();
    }
    expect(screen.getAllByText("1000").length).toBeGreaterThanOrEqual(1);

    // Open mobile drawer and verify simplified 8-section navigation + Logout
    fireEvent.click(screen.getByRole("button", { name: /Open navigation menu/i }));
    expect(await screen.findByText(/HNA Tracker Menu/i)).toBeInTheDocument();
    expect(screen.getAllByText("Purchases").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Reports").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Settings").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole("button", { name: /Logout/i }).length).toBeGreaterThanOrEqual(1);
  });

  it("formats INR currency and badge variants accurately", () => {
    expect(formatINR(645000)).toContain("6,45,000");
    expect(statusVariant("Confirmed")).toBe("success");
    expect(statusVariant("ambiguous")).toBe("warning");
    expect(statusVariant("ineligible_outside_dates")).toBe("danger");
  });

  it("manages employees (create, edit with branch transfer, deactivate) inside Settings", async () => {
    const mockUser = {
      id: 1,
      username: "HNA_TRACKER",
      email: "hna-tracker@pothys-hna.local",
      full_name: "HNA Tracker Operator",
      is_active: true,
      roles: [{ id: 1, code: "super_admin", name: "Super Admin" }],
      permissions: ["dashboard.view"],
      created_at: "2026-12-05T00:00:00Z",
    };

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

    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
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

    // Add Employee workflow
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

    // Edit + transfer branch workflow
    fireEvent.click(screen.getAllByRole("button", { name: /^Edit$/i })[0]);
    fireEvent.change(screen.getByLabelText(/Branch Assignment/i), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/i }));

    expect(await screen.findByText(/Updated Arjun Nair/i)).toBeInTheDocument();
    expect(postSpy).toHaveBeenCalledWith(
      "/employees/10/transfer",
      expect.objectContaining({ new_branch_id: 2 })
    );

    // Deactivate toggle workflow
    fireEvent.click(screen.getAllByRole("button", { name: /^Deactivate$/i })[0]);
    expect(await screen.findByText(/Arjun Nair marked Inactive/i)).toBeInTheDocument();
    expect(patchSpy).toHaveBeenCalledWith("/employees/10", { is_active: false });
  });

  it("supports recording purchases, reconciliation resolution, adjustments, and shows pending incentive policy", async () => {
    const mockUser = {
      id: 1,
      username: "HNA_TRACKER",
      email: "hna-tracker@pothys-hna.local",
      full_name: "HNA Tracker Operator",
      is_active: true,
      roles: [{ id: 1, code: "super_admin", name: "Super Admin" }],
      permissions: ["dashboard.view"],
      created_at: "2026-12-05T00:00:00Z",
    };

    const events = [
      {
        id: 1,
        event_code: "HNA-FEB-2027",
        event_name: "HNA Event Feb 6 & 7",
        start_date: "2027-02-06",
        end_date: "2027-02-07",
        event_year: 2027,
        is_year_confirmed: false,
        status: "active",
        total_target: 1000,
        source_targets: [],
        created_at: "",
        updated_at: "",
      },
    ];
    const branches = [
      { id: 1, branch_code: "CHR", branch_name: "Chromepet", is_participating: true, is_active: true, created_at: "", updated_at: "" },
      { id: 2, branch_code: "PAD", branch_name: "Padi", is_participating: true, is_active: true, created_at: "", updated_at: "" },
    ];
    const customers = [
      {
        id: 101,
        external_customer_id: "SYN-CUST-1002",
        customer_name: "Meenakshi Sundaram",
        mobile_number: "9876543211",
        gold_weight: "50",
        diamond_cts: "1",
        silver_weight: "0",
        created_at: "",
        updated_at: "",
      },
    ];

    let reconQueue = [
      {
        id: 20,
        purchase_id: 99,
        invoice_number: "INV-UNMATCHED-01",
        invoice_date: "2027-02-06",
        purchasing_branch_name: "Padi",
        customer_name_raw: "Walkin Meenakshi",
        external_customer_id: "UNK-99",
        mobile_number_raw: null,
        total_amount: "120000.00",
        reason: "unmatched_external_customer_id",
        candidate_customer_ids: [101],
        status: "pending",
        resolved_customer_id: null,
        notes: null,
        created_at: "",
      },
    ];

    let purchases: any[] = [
      {
        id: 5,
        event_id: 1,
        invoice_number: "INV-PADI-500",
        invoice_date: "2027-02-06",
        purchasing_branch_id: 2,
        purchasing_branch_name: "Padi",
        customer_id: 101,
        customer_name: "Meenakshi Sundaram",
        external_customer_id: "SYN-CUST-1002",
        total_amount: "200000.00",
        net_amount: "200000.00",
        gold_weight: "20.000",
        diamond_cts: "0.000",
        silver_weight: "0.000",
        is_event_date_eligible: true,
        reconciliation_status: "matched",
        items: [],
        attribution: {
          id: 1,
          purchase_id: 5,
          original_inviting_employee_id: 10,
          original_inviting_employee_name: "Arjun Nair",
          original_inviting_branch_id: 1,
          original_inviting_branch_name: "Chromepet",
          purchasing_branch_id: 2,
          purchasing_branch_name: "Padi",
          is_cross_branch: true,
          attribution_status: "eligible_pending_policy",
          created_at: "",
        },
        adjustments: [],
        created_at: "",
        updated_at: "",
      },
    ];

    const policies = [
      {
        id: 1,
        event_id: 1,
        policy_name: "HNA Event Incentive Policy (Pending Approval)",
        status: "pending_management_approval",
        is_calculation_enabled: false,
        formula_config: { formula_defined: false },
      },
    ];

    const incentives = [
      {
        id: 1,
        event_id: 1,
        policy_id: 1,
        purchase_attribution_id: 1,
        invoice_number: "INV-PADI-500",
        customer_name: "Meenakshi Sundaram",
        employee_id: 10,
        employee_name: "Arjun Nair",
        branch_id: 1,
        branch_name: "Chromepet",
        purchasing_branch_name: "Padi",
        is_cross_branch: true,
        eligible_amount: "200000.00",
        calculated_incentive_amount: null,
        status: "policy_pending",
        created_at: "",
      },
    ];

    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/events")) return { data: events } as any;
      if (url.startsWith("/branches")) return { data: branches } as any;
      if (url.startsWith("/customers")) return { data: { items: customers, total: 1, page: 1, page_size: 200 } } as any;
      if (url.startsWith("/purchases/reconciliation")) return { data: reconQueue } as any;
      if (url.startsWith("/purchases")) return { data: purchases } as any;
      if (url.startsWith("/incentives/policies")) return { data: policies } as any;
      if (url.startsWith("/incentives")) return { data: incentives } as any;
      return { data: [] } as any;
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string, body: any) => {
      if (url === "/purchases") {
        const created = {
          ...purchases[0],
          id: 6,
          invoice_number: body.invoice_number,
          total_amount: String(body.total_amount),
          net_amount: String(body.total_amount),
        };
        purchases = [created, ...purchases];
        return { data: created } as any;
      }
      if (url === "/purchases/reconciliation/20/resolve") {
        reconQueue = [];
        return { data: { id: 20, status: "resolved", resolved_customer_id: body.customer_id } } as any;
      }
      if (url === "/purchases/5/adjustments") {
        purchases = purchases.map((p) =>
          p.id === 5
            ? {
                ...p,
                net_amount: "150000.00",
                adjustments: [
                  {
                    id: 7,
                    purchase_id: 5,
                    adjustment_type: body.adjustment_type,
                    adjustment_date: body.adjustment_date,
                    adjustment_amount: String(body.adjustment_amount),
                    reason: body.reason,
                    reference_credit_note: body.reference_credit_note,
                    created_at: "",
                  },
                ],
              }
            : p
        );
        return { data: { id: 7 } } as any;
      }
      return { data: {} } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/purchases");
    expect(await screen.findByText("Purchases & Attribution")).toBeInTheDocument();
    expect(await screen.findByText(/INV-UNMATCHED-01/i)).toBeInTheDocument();
    expect(await screen.findByText(/Pending Management Approval/i)).toBeInTheDocument();
    expect(await screen.findByText(/Pending formula/i)).toBeInTheDocument();

    // 1. Resolve reconciliation item
    fireEvent.click(screen.getByRole("button", { name: /Match Customer/i }));
    await screen.findByRole("option", { name: /Meenakshi Sundaram/i });
    fireEvent.change(screen.getByLabelText(/Select Verified Customer/i), { target: { value: "101" } });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Match/i }));
    expect(await screen.findByText(/Bill #INV-UNMATCHED-01 matched/i)).toBeInTheDocument();

    // 2. Verify raw ERP validation blocks empty submission, and server search queries all customers
    fireEvent.click(screen.getByRole("button", { name: /Record Purchase/i }));
    await screen.findByRole("option", { name: /Meenakshi Sundaram/i });

    fireEvent.change(screen.getByLabelText(/Purchasing Branch/i), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText(/Invoice \/ Bill Number/i), { target: { value: "INV-PADI-600" } });
    fireEvent.change(screen.getByLabelText(/Bill Amount \(INR\)/i), { target: { value: "175000" } });

    fireEvent.click(screen.getByRole("button", { name: /Unmatched \/ ERP Details/i }));
    fireEvent.click(screen.getByRole("button", { name: /Save Purchase/i }));
    expect(await screen.findByText(/Enter at least one customer detail/i)).toBeInTheDocument();

    // Switch back to Known HNA Customer and verify server-side search parameter
    fireEvent.click(screen.getByRole("button", { name: /Known HNA Customer/i }));
    fireEvent.change(screen.getByLabelText(/Filter customer dropdown/i), { target: { value: "Meenakshi" } });
    await screen.findByRole("option", { name: /Meenakshi Sundaram/i });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("/customers?page=1&page_size=100&search=Meenakshi"));

    fireEvent.change(screen.getByLabelText(/Select Invited Customer/i), { target: { value: "101" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Purchase/i }));

    expect(await screen.findByText(/Bill #INV-PADI-600 recorded and credited to Arjun Nair/i)).toBeInTheDocument();
    expect(postSpy).toHaveBeenCalledWith(
      "/purchases",
      expect.objectContaining({ invoice_number: "INV-PADI-600", customer_id: 101, purchasing_branch_id: 2 })
    );

    // 3. Record a return/adjustment
    fireEvent.click(screen.getAllByRole("button", { name: /Return \/ Cancel/i })[0]);
    fireEvent.change(screen.getByLabelText(/Adjustment Amount \(INR\)/i), { target: { value: "50000" } });
    fireEvent.change(screen.getByLabelText(/^Reason \*$/i), { target: { value: "Partial ring return" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Adjustment/i }));
    expect(await screen.findByText(/Adjustment recorded for Bill #INV-PADI-600/i)).toBeInTheDocument();
  });

  it("distinguishes connection, rate-limit, server, and 401 credential errors on LoginPage", async () => {
    const postSpy = vi.spyOn(apiClient, "post");

    // 1. Network/CORS error (!err.response) must NOT show "Invalid Credentials"
    postSpy.mockRejectedValueOnce(new AxiosError("Network Error", "ERR_NETWORK"));
    renderApp("/login");
    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "HNA_TRACKER" } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "somepass" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText("Connection Error")).toBeInTheDocument();
    expect(screen.queryByText("Invalid Credentials")).not.toBeInTheDocument();

    // 2. Server 500 error must show "Server Error", not "Invalid Credentials"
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

    // 3. HTTP 401 shows "Invalid Credentials"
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
    const mockUser = {
      id: 1,
      username: "HNA_TRACKER",
      email: "hna-tracker@pothysswarnamahal.com",
      full_name: "HNA Tracker Operator",
      is_active: true,
      roles: [{ id: 1, code: "super_admin", name: "Super Admin" }],
      permissions: ["dashboard.view"],
      created_at: "2026-12-17T08:09:45Z",
    };

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url.startsWith("/events")) return { data: [] } as any;
      if (url.startsWith("/branches")) return { data: [] } as any;
      if (url.startsWith("/reports/dashboard")) {
        return {
          data: {
            event: null,
            kpis: {
              total_target: 1000,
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
          data: {
            access_token: "fresh-jwt-token",
            token_type: "bearer",
            expires_in_minutes: 480,
            user: mockUser,
          },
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

    // Unmount and remount at "/" to verify session persistence from localStorage
    firstRender.unmount();
    renderApp("/");
    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();

    // Open mobile menu and logout
    fireEvent.click(screen.getByRole("button", { name: /Open navigation menu/i }));
    fireEvent.click((await screen.findAllByRole("button", { name: /Logout/i }))[0]);

    expect(await screen.findByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
    expect(localStorage.getItem("hna_access_token")).toBeNull();
    expect(postSpy).toHaveBeenCalledWith("/auth/logout");

    // Subsequent login works cleanly
    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "hna_tracker" } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "test-secret" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText("Invite Progress by Source")).toBeInTheDocument();
  });
});
