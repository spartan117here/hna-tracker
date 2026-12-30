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

describe("HNA Tracker Single-Source-of-Truth Frontend Suite", () => {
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

  it("renders exact worksheet Section A columns, rows, formulas, and zero obsolete app-only metrics", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return {
          data: {
            revision: "r10-s3-a5",
            snapshot_revision: 3,
            active_sources_count: 1,
            last_synced_at: "2026-12-30T12:00:00Z",
            last_run_status: "completed",
            last_sync_status: "synced",
            last_error_message: null,
            sync_enabled: true,
            poll_interval_seconds: 15,
          },
        } as any;
      }
      if (url === "/sheets-sync/snapshot") {
        return {
          data: {
            has_snapshot: true,
            source_id: 1,
            snapshot_id: 3,
            revision_number: 3,
            spreadsheet_title: "PSM HNI Invite Tracker",
            worksheet_name: "Guest Tracker",
            used_range: "'Guest Tracker'!A1:O28",
            row_count: 28,
            column_count: 15,
            populated_cell_count: 95,
            last_sync_status: "synced",
            last_error_message: null,
            section_a_present: true,
            section_a_title: "Invite progress by source",
            section_a_sheet_banners: ["Pothys Swarna Mahal HNI Invite Tracker", "Customers Tracker"],
            section_a_header_row: 6,
            section_a_columns: [
              { key: "source", label: "Source", col_index: 2, col_letter: "B" },
              { key: "invite_target", label: "Invite target", col_index: 3, col_letter: "C" },
              { key: "personal_invitation", label: "Personal Invites", col_index: 4, col_letter: "D" },
              { key: "confirmed_customers", label: "Confirmed Cust", col_index: 5, col_letter: "E" },
              { key: "gold_weight", label: "Gold - Weight", col_index: 6, col_letter: "F" },
              { key: "walk_ins", label: "Walk-ins", col_index: 7, col_letter: "G" },
            ],
            section_a_rows: [
              {
                row_number: 7,
                source: "Chromepet",
                canonical_source: "Chromepet",
                is_total_row: false,
                invite_target: 350,
                personal_invitation: 150,
                confirmed_customers: 0,
                gold_weight: 500,
                cells: {
                  source: { coordinate: "B7", value: "Chromepet", display_value: "Chromepet", value_type: "text" },
                  invite_target: { coordinate: "C7", value: 350, display_value: "350", value_type: "number" },
                  personal_invitation: { coordinate: "D7", value: 150, display_value: "150", value_type: "number" },
                  confirmed_customers: { coordinate: "E7", value: 0, display_value: "0", value_type: "number" },
                  gold_weight: { coordinate: "F7", value: 500, display_value: "500", value_type: "number" },
                  walk_ins: { coordinate: "G7", value: 14, display_value: "14", value_type: "number" },
                },
              },
              {
                row_number: 8,
                source: "Padi",
                canonical_source: "Padi",
                is_total_row: false,
                invite_target: 300,
                personal_invitation: null, // Cleared cell -> "—"
                confirmed_customers: 0,
                gold_weight: null,
                cells: {
                  source: { coordinate: "B8", value: "Padi", display_value: "Padi", value_type: "text" },
                  invite_target: { coordinate: "C8", value: 300, display_value: "300", value_type: "number" },
                  personal_invitation: { coordinate: "D8", value: null, display_value: null, value_type: "blank" },
                  confirmed_customers: { coordinate: "E8", value: 0, display_value: "0", value_type: "number" },
                  gold_weight: { coordinate: "F8", value: null, display_value: null, value_type: "blank" },
                  walk_ins: { coordinate: "G8", value: 6, display_value: "6", value_type: "number" },
                },
              },
            ],
            section_a_totals: {
              row_number: 20,
              source: "Total",
              canonical_source: "Total",
              is_total_row: true,
              invite_target: 650,
              personal_invitation: 150,
              confirmed_customers: 0,
              gold_weight: 500,
              cells: {
                source: { coordinate: "B20", value: "Total", display_value: "Total", value_type: "text" },
                invite_target: { coordinate: "C20", value: 650, display_value: "650", value_type: "number" },
                personal_invitation: {
                  coordinate: "D20",
                  value: 150,
                  display_value: "150",
                  formula: "=SUM(D7:D19)",
                  value_type: "formula",
                },
                confirmed_customers: { coordinate: "E20", value: 0, display_value: "0", value_type: "number" },
                gold_weight: { coordinate: "F20", value: 500, display_value: "500", value_type: "number" },
                walk_ins: { coordinate: "G20", value: 20, display_value: "20", value_type: "number" },
              },
            },
            section_b_meta: {
              title: "Customers list",
              header_row: 23,
              data_start_row: 24,
              non_empty_row_count: 5,
              columns: [
                { column_letter: "B", column_index: 2, header: "Client Code", key: "B::Client Code" },
                { column_letter: "C", column_index: 3, header: "Guest Full Name", key: "C::Guest Full Name" },
              ],
            },
          },
        } as any;
      }
      if (url === "/reports/dashboard") {
        return { data: { event: null, kpis: {}, source_progress: [], branch_progress: [], employee_performance: [] } } as any;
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

    // Removed obsolete app-only sections must never appear
    expect(screen.queryByText(/No Response \/ Pending/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Invitation Status Breakdown/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Inviting Staff Summary/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Eligible Purchases/i)).not.toBeInTheDocument();

    // Exact worksheet banners, dynamic Section A headers (Personal Invites, Walk-ins), rows, and formulas appear
    expect(await screen.findByText(/Pothys Swarna Mahal HNI Invite Tracker/i)).toBeInTheDocument();
    expect(screen.getAllByText("Personal Invites").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Walk-ins")).toBeInTheDocument();
    expect(screen.getByText("Chromepet")).toBeInTheDocument();
    expect(screen.getByText("Padi")).toBeInTheDocument();
    // Unpresent source categories are NOT artificially injected when snapshot owns Section A
    expect(screen.queryByText("Other marketing")).not.toBeInTheDocument();
    expect(screen.getByTitle(/Google Sheet D20 formula: =SUM\(D7:D19\)/i)).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1); // Cleared Padi cell

    dashView.unmount();
    const oldRouteView = renderApp("/purchases");
    expect((await screen.findAllByText("Invite progress by source")).length).toBeGreaterThanOrEqual(1);
    oldRouteView.unmount();
  });

  it("renders dynamic Section B Customers table from worksheet snapshot, supports search/filter/export, and is read-only", async () => {
    const mockSectionB = {
      has_snapshot: true,
      source_id: 1,
      snapshot_id: 4,
      revision_number: 4,
      spreadsheet_title: "PSM HNI Invite Tracker",
      worksheet_name: "Guest Tracker",
      used_range: "'Guest Tracker'!A1:O24",
      last_sync_status: "synced",
      last_error_message: null,
      section_b_title: "Customers list",
      header_row: 23,
      data_start_row: 24,
      columns: [
        { column_letter: "B", column_index: 2, header: "Client Code", key: "B::Client Code" },
        { column_letter: "C", column_index: 3, header: "Guest Full Name", key: "C::Guest Full Name" },
        { column_letter: "D", column_index: 4, header: "Mobile number", key: "D::Mobile number" },
        { column_letter: "F", column_index: 6, header: "Source", key: "F::Source" },
        { column_letter: "H", column_index: 8, header: "Gold - Weight", key: "H::Gold - Weight" },
        { column_letter: "O", column_index: 15, header: "City", key: "O::City" },
      ],
      source_options: ["Chromepet", "Padi"],
      items: [
        {
          row_number: 24,
          cells: {
            B: { coordinate: "B24", value: "CHR-1001", display_value: "CHR-1001", value_type: "text" },
            C: { coordinate: "C24", value: "Anitha Krishnan", display_value: "Anitha Krishnan", value_type: "text" },
            D: { coordinate: "D24", value: "9840777888", display_value: "9840777888", value_type: "text" },
            F: { coordinate: "F24", value: "Chromepet", display_value: "Chromepet", value_type: "text" },
            H: { coordinate: "H24", value: "0", display_value: "0", value_type: "number" },
            O: { coordinate: "O24", value: "Chennai", display_value: "Chennai", value_type: "text" },
          },
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      total_pages: 1,
    };

    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return {
          data: {
            revision: "r12-s4-a6",
            snapshot_revision: 4,
            active_sources_count: 1,
            sync_enabled: true,
            poll_interval_seconds: 15,
          },
        } as any;
      }
      if (url.startsWith("/sheets-sync/section-b")) {
        return { data: mockSectionB } as any;
      }
      return { data: [] } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/customers");

    expect((await screen.findAllByText("Client Code")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Guest Full Name").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("City").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("CHR-1001").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Anitha Krishnan").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Chennai").length).toBeGreaterThanOrEqual(1);

    // Obsolete app-only fields and local Edit button must not exist
    expect(screen.queryByText(/Invitation Status/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit Details/i })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Search customers/i), { target: { value: "CHR-1001" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("/sheets-sync/section-b"));
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("search=CHR-1001"));

    fireEvent.change(screen.getByLabelText(/Filter by Source/i), { target: { value: "Padi" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("source=Padi"));

    // Read-only detail modal displays coordinate metadata & Single Source of Truth notice
    fireEvent.click(screen.getAllByRole("button", { name: /View Anitha Krishnan/i })[0]);
    expect(await screen.findByText(/Google Sheets is the single source of truth/i)).toBeInTheDocument();
    expect(screen.getByText("O24")).toBeInTheDocument();
  });

  it("formats INR currency and badge variants accurately", () => {
    expect(formatINR(645000)).toContain("6,45,000");
    expect(statusVariant("Confirmed")).toBe("success");
    expect(statusVariant("ambiguous")).toBe("warning");
    expect(statusVariant("No-show")).toBe("danger");
  });

  it("renders infrastructure-only Settings without obsolete branch, event, or employee forms", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return {
          data: {
            revision: "r12-s4-a6",
            snapshot_revision: 4,
            active_sources_count: 1,
            last_synced_at: "2026-12-30T12:00:00Z",
            last_sync_status: "synced",
            sync_enabled: true,
            poll_interval_seconds: 15,
          },
        } as any;
      }
      if (url === "/sheets-sync/snapshot") {
        return {
          data: {
            has_snapshot: true,
            revision_number: 4,
            worksheet_name: "Guest Tracker",
            used_range: "'Guest Tracker'!A1:N30",
          },
        } as any;
      }
      return { data: [] } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/settings");
    expect(await screen.findByText("Google Sheets Sync Infrastructure")).toBeInTheDocument();
    expect(await screen.findByText(/Every 15 seconds/i)).toBeInTheDocument();
    expect(screen.getByText(/Every 5 minutes/i)).toBeInTheDocument();
    expect(screen.getByText("Account / Change Password")).toBeInTheDocument();

    expect(screen.queryByText(/Participating Branches/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Employee Management/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Event Details/i)).not.toBeInTheDocument();
  });

  it("distinguishes connection, rate-limit, server, and 401 credential errors on LoginPage", async () => {
    const postSpy = vi.spyOn(apiClient, "post");

    postSpy.mockRejectedValueOnce(new AxiosError("Network Error", "ERR_NETWORK"));
    renderApp("/login");
    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "HNA_TRACKER" } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "wrong-pw" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText(/Connection Error/i)).toBeInTheDocument();

    postSpy.mockRejectedValueOnce(
      new AxiosError("Too Many Requests", "ERR_BAD_REQUEST", undefined, undefined, {
        status: 429,
        statusText: "Too Many Requests",
        headers: new AxiosHeaders(),
        config: { headers: new AxiosHeaders() } as any,
        data: { detail: "Too many failed login attempts. Try again later." },
      })
    );
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText(/Too Many Attempts/i)).toBeInTheDocument();

    postSpy.mockRejectedValueOnce(
      new AxiosError("Unauthorized", "ERR_BAD_REQUEST", undefined, undefined, {
        status: 401,
        statusText: "Unauthorized",
        headers: new AxiosHeaders(),
        config: { headers: new AxiosHeaders() } as any,
        data: { detail: "Invalid username or password" },
      })
    );
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));
    expect(await screen.findByText(/Invalid Credentials/i)).toBeInTheDocument();
  });

  it("submits clean username/password payload, restores persisted session, and logs out across sessions", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      return { data: { has_snapshot: false, section_a_columns: [], section_a_rows: [], section_b_meta: {} } } as any;
    });
    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/auth/login") {
        return { data: { access_token: "live-jwt-token", token_type: "bearer", user: mockUser } } as any;
      }
      if (url === "/auth/logout") return { data: { message: "Logged out" } } as any;
      return { data: {} } as any;
    });

    const firstRender = renderApp("/login");
    fireEvent.change(screen.getByLabelText(/^Username$/i), { target: { value: "  HNA_TRACKER " } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "test-secret" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));

    expect(await screen.findByText("Invite progress by source")).toBeInTheDocument();
    expect(postSpy).toHaveBeenCalledWith("/auth/login", { username: "HNA_TRACKER", password: "test-secret" });

    firstRender.unmount();
    renderApp("/");
    expect(await screen.findByText("Invite progress by source")).toBeInTheDocument();

    fireEvent.click((await screen.findAllByRole("button", { name: /Logout/i }))[0]);
    expect(await screen.findByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
    expect(localStorage.getItem("hna_access_token")).toBeNull();
    expect(postSpy).toHaveBeenCalledWith("/auth/logout");
  });

  it("updates D7 (123 -> 150), C7 (300 -> 350), formulas, and keeps last snapshot visible on sync error via 15s polling", async () => {
    let rev = "r10-s1-a1";
    let d7Val: number | null = 123;
    let c7Val: number | null = 300;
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
            last_synced_at: "2026-12-30T12:00:00Z",
            last_run_status: snapError ? "error" : "completed",
            last_sync_status: snapError ? "error" : "synced",
            last_error_message: snapError,
            sync_enabled: true,
            poll_interval_seconds: 15,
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
            section_a_columns: [
              { key: "source", label: "Source", col_index: 2, col_letter: "B" },
              { key: "invite_target", label: "Invite target", col_index: 3, col_letter: "C" },
              { key: "personal_invitation", label: "Personal Invitation", col_index: 4, col_letter: "D" },
              { key: "confirmed_customers", label: "Confirmed Cust", col_index: 5, col_letter: "E" },
            ],
            section_a_rows: [
              {
                row_number: 7,
                source: "Chromepet",
                canonical_source: "Chromepet",
                is_total_row: false,
                invite_target: c7Val,
                personal_invitation: d7Val,
                confirmed_customers: 0,
                cells: {
                  source: { coordinate: "B7", value: "Chromepet", display_value: "Chromepet", value_type: "text" },
                  invite_target: { coordinate: "C7", value: c7Val, display_value: String(c7Val), value_type: "number" },
                  personal_invitation: { coordinate: "D7", value: d7Val, display_value: String(d7Val), value_type: "number" },
                  confirmed_customers: { coordinate: "E7", value: 0, display_value: "0", value_type: "number" },
                },
              },
            ],
            section_a_totals: {
              row_number: 20,
              source: "Total",
              canonical_source: "Total",
              is_total_row: true,
              invite_target: c7Val,
              personal_invitation: totalPersonal,
              confirmed_customers: 0,
              cells: {
                source: { coordinate: "B20", value: "Total", display_value: "Total", value_type: "text" },
                invite_target: { coordinate: "C20", value: c7Val, display_value: String(c7Val), value_type: "number" },
                personal_invitation: {
                  coordinate: "D20",
                  value: totalPersonal,
                  display_value: String(totalPersonal),
                  formula: "=SUM(D7:D19)",
                  value_type: "formula",
                },
                confirmed_customers: { coordinate: "E20", value: 0, display_value: "0", value_type: "number" },
              },
            },
            section_b_meta: { title: "Customers list", header_row: 23, non_empty_row_count: 1, columns: [] },
          },
        } as any;
      }
      return { data: { event: null, kpis: {}, source_progress: [], branch_progress: [], employee_performance: [] } } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    const view = renderApp("/");
    expect(await screen.findByText(/Live Section A snapshot from Guest Tracker · Revision #1/i)).toBeInTheDocument();
    expect(screen.getAllByText("123").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("300").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByTitle(/Google Sheet D20 formula: =SUM\(D7:D19\)/i)).toBeInTheDocument();

    // Simulate D7 (123 -> 150) and C7 (300 -> 350) update in Google Sheet
    rev = "r11-s2-a2";
    d7Val = 150;
    c7Val = 350;
    totalPersonal = 150;
    fireEvent.click(screen.getAllByRole("button", { name: /Refresh synchronized data/i })[0]);

    expect(await screen.findByText(/Live Section A snapshot from Guest Tracker · Revision #2/i)).toBeInTheDocument();
    expect((await screen.findAllByText("150")).length).toBeGreaterThanOrEqual(2);
    expect((await screen.findAllByText("350")).length).toBeGreaterThanOrEqual(2);

    // Sync failure shows visible warning while still retaining valid last published snapshot values
    view.unmount();
    snapError = "Google Sheets API temporarily unreachable";
    renderApp("/");
    expect((await screen.findAllByText(/Google Sheets API temporarily unreachable/i)).length).toBeGreaterThanOrEqual(1);
    expect((await screen.findAllByText("150")).length).toBeGreaterThanOrEqual(2);
  });
});
