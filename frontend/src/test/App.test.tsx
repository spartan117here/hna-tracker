import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AxiosError, AxiosHeaders } from "axios";
import { AuthProvider } from "../context/AuthContext";
import { App } from "../App";
import { apiClient, resolveApiBaseUrl } from "../services/apiClient";
import { formatINR, statusVariant } from "../components/UI";

function renderApp(initialPath = "/login") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } });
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

  it("uses relative /api/v1 base URL in local dev for proxy/tunnel safety while preserving Render URL in production builds", () => {
    expect(resolveApiBaseUrl("http://localhost:8000/api/v1", true)).toBe("/api/v1");
    expect(resolveApiBaseUrl("http://127.0.0.1:8000/api/v1/", true)).toBe("/api/v1");
    expect(resolveApiBaseUrl("", true)).toBe("/api/v1");
    expect(resolveApiBaseUrl("https://hna-tracker.onrender.com/api/v1", false)).toBe(
      "https://hna-tracker.onrender.com/api/v1"
    );
    expect(apiClient.defaults.baseURL).toBe("/api/v1");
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
    expect(bottomNav).not.toHaveTextContent("Settings");

    // Removed obsolete app-only sections, clutter headers, refresh button, and bottom customer list card must never appear
    expect(screen.queryByText(/No Response \/ Pending/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Invitation Status Breakdown/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Inviting Staff Summary/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Eligible Purchases/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /^Dashboard$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Refresh$/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Swipe table/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Live summary mirrored from Guest Tracker/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Open Customers/i })).not.toBeInTheDocument();

    // Mobile header contains only "HNA Tracker" + top-right Logout button (no diamond icon, subtext, synced pill, or refresh icon)
    const mobileHeader = document.querySelector("header.md\\:hidden");
    expect(mobileHeader).not.toBeNull();
    expect(mobileHeader?.textContent).toBe("HNA Tracker");
    const mobileBtns = mobileHeader?.querySelectorAll("button") || [];
    expect(mobileBtns.length).toBe(1);
    expect(mobileBtns[0].getAttribute("aria-label")).toBe("Logout");

    // KPI cards have no left-border shade (border-l-4 removed) and table renders single concise title with Branch instead of Source
    expect(await screen.findByText("Branch-Wise Invitation Progress")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /^Branch$/i })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /^Source$/i })).not.toBeInTheDocument();
    expect(screen.getByText(/2 branch rows in Section A/i)).toBeInTheDocument();
    expect(document.querySelectorAll(".border-l-4").length).toBe(0);
    expect(screen.getAllByText("Personal Invites").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Walk-ins")).toBeInTheDocument();
    expect(screen.getByText("Chromepet")).toBeInTheDocument();
    expect(screen.getByText("Padi")).toBeInTheDocument();
    // Unpresent source categories are NOT artificially injected when snapshot owns Section A
    expect(screen.queryByText("Other marketing")).not.toBeInTheDocument();
    expect(screen.getByTitle(/Google Sheet D20 formula: =SUM\(D7:D19\)/i)).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1); // Cleared Padi cell

    // Pull-to-refresh touch gesture at top of viewport refetches active operational data cleanly
    // and root container must NOT have overflow-x-hidden / overscroll-y-contain which trap mobile scroll
    const rootShell = document.querySelector(".min-h-screen.flex.flex-col");
    expect(rootShell).not.toBeNull();
    expect(rootShell?.className).not.toContain("overflow-x-hidden");
    expect(rootShell?.className).not.toContain("overscroll-y-contain");
    fireEvent.touchStart(rootShell!, { touches: [{ clientX: 120, clientY: 10 }] });
    fireEvent.touchMove(rootShell!, { touches: [{ clientX: 120, clientY: 140 }] });
    expect(await screen.findByText(/Release to refresh/i)).toBeInTheDocument();
    fireEvent.touchEnd(rootShell!);

    dashView.unmount();
    const oldRouteView = renderApp("/purchases");
    expect((await screen.findAllByText("Branch-Wise Invitation Progress")).length).toBeGreaterThanOrEqual(1);
    oldRouteView.unmount();
  });

  it("renders Executive Customer Analytics with charts, drill-downs, cards, 13-field drawer, and zero-customer state", async () => {
    const mockSectionB = {
      has_snapshot: true,
      source_id: 1,
      snapshot_id: 4,
      revision_number: 4,
      spreadsheet_title: "PSM HNI Invite Tracker",
      worksheet_name: "Guest Tracker",
      used_range: "'Guest Tracker'!A1:O25",
      last_sync_status: "synced",
      last_error_message: null,
      section_b_title: "Customers list",
      header_row: 23,
      data_start_row: 24,
      columns: [
        { column_letter: "B", column_index: 2, header: "Cust ID", key: "B::Cust ID" },
        { column_letter: "C", column_index: 3, header: "Customers Name", key: "C::Customers Name" },
        { column_letter: "D", column_index: 4, header: "Mobile number", key: "D::Mobile number" },
        { column_letter: "E", column_index: 5, header: "Cust Category", key: "E::Cust Category" },
        { column_letter: "F", column_index: 6, header: "Source", key: "F::Source" },
        { column_letter: "G", column_index: 7, header: "Cust Invite person", key: "G::Cust Invite person" },
        { column_letter: "H", column_index: 8, header: "Gold -  Weight", key: "H::Gold -  Weight" },
        { column_letter: "I", column_index: 9, header: "Diamond - Cts", key: "I::Diamond - Cts" },
        { column_letter: "J", column_index: 10, header: "Silver - Weight", key: "J::Silver - Weight" },
        { column_letter: "K", column_index: 11, header: "Feb 6th", key: "K::Feb 6th" },
        { column_letter: "L", column_index: 12, header: "M/A/E (Morning/Afternoon/Evening)", key: "L::M/A/E (Morning/Afternoon/Evening)" },
        { column_letter: "M", column_index: 13, header: "Feb 7th", key: "M::Feb 7th" },
        { column_letter: "N", column_index: 14, header: "M/A/E (Morning/Afternoon/Evening)", key: "N::M/A/E (Morning/Afternoon/Evening)" },
        { column_letter: "O", column_index: 15, header: "City", key: "O::City" },
      ],
      column_roles: {
        cust_id: "B",
        customer_name: "C",
        mobile_number: "D",
        customer_category: "E",
        source: "F",
        inviter_name: "G",
        gold_weight: "H",
        diamond_cts: "I",
        silver_weight: "J",
        feb6: "K",
        feb6_session: "L",
        feb7: "M",
        feb7_session: "N",
      },
      source_options: ["Chromepet", "Padi"],
      category_options: ["VIP HNI", "New HNI"],
      analytics: {
        total_customers: 2,
        total_gold_weight: 225.5,
        total_diamond_cts: 3.5,
        total_silver_weight: 40,
        feb6_count: 1,
        feb7_count: 2,
        category_distribution: [
          { key: "vip hni", label: "VIP HNI", count: 1, gold_weight: 150.5, diamond_cts: 2.5, silver_weight: 15 },
          { key: "new hni", label: "New HNI", count: 1, gold_weight: 75, diamond_cts: 1, silver_weight: 25 },
        ],
        source_distribution: [
          { key: "chromepet", label: "Chromepet", count: 1, gold_weight: 150.5, diamond_cts: 2.5, silver_weight: 15 },
          { key: "padi", label: "Padi", count: 1, gold_weight: 75, diamond_cts: 1, silver_weight: 25 },
        ],
        date_distribution: [],
        session_distribution: [
          { key: "M", label: "Morning", feb6_count: 1, feb7_count: 0, total_count: 1 },
          { key: "A", label: "Afternoon", feb6_count: 0, feb7_count: 1, total_count: 1 },
          { key: "E", label: "Evening", feb6_count: 0, feb7_count: 1, total_count: 1 },
        ],
      },
      items: [
        {
          row_number: 24,
          cells: {
            B: { coordinate: "B24", value: "CHR-1001", display_value: "CHR-1001", value_type: "text" },
            C: { coordinate: "C24", value: "Anitha Krishnan", display_value: "Anitha Krishnan", value_type: "text" },
            D: { coordinate: "D24", value: "9840777888", display_value: "9840777888", value_type: "text" },
            E: { coordinate: "E24", value: "VIP HNI", display_value: "VIP HNI", value_type: "text" },
            F: { coordinate: "F24", value: "Chromepet", display_value: "Chromepet", value_type: "text" },
            G: { coordinate: "G24", value: "Meera Krishnan", display_value: "Meera Krishnan", value_type: "text" },
            H: { coordinate: "H24", value: "150.5", display_value: "150.5", value_type: "number" },
            I: { coordinate: "I24", value: "2.5", display_value: "2.5", value_type: "number" },
            J: { coordinate: "J24", value: "15", display_value: "15", value_type: "number" },
            K: { coordinate: "K24", value: "Confirmed", display_value: "Confirmed", value_type: "text" },
            L: { coordinate: "L24", value: "Morning", display_value: "Morning", value_type: "text" },
            M: { coordinate: "M24", value: "Attended", display_value: "Attended", value_type: "text" },
            N: { coordinate: "N24", value: "Evening", display_value: "Evening", value_type: "text" },
            O: { coordinate: "O24", value: "Chennai", display_value: "Chennai", value_type: "text" },
          },
        },
        {
          row_number: 25,
          cells: {
            B: { coordinate: "B25", value: "PAD-2001", display_value: "PAD-2001", value_type: "text" },
            C: { coordinate: "C25", value: "Ramesh Iyer", display_value: "Ramesh Iyer", value_type: "text" },
            D: { coordinate: "D25", value: "9840111222", display_value: "9840111222", value_type: "text" },
            E: { coordinate: "E25", value: "New HNI", display_value: "New HNI", value_type: "text" },
            F: { coordinate: "F25", value: "Padi", display_value: "Padi", value_type: "text" },
            G: { coordinate: "G25", value: "Suresh Babu", display_value: "Suresh Babu", value_type: "text" },
            H: { coordinate: "H25", value: "75", display_value: "75", value_type: "number" },
            I: { coordinate: "I25", value: "1", display_value: "1", value_type: "number" },
            J: { coordinate: "J25", value: "25", display_value: "25", value_type: "number" },
            M: { coordinate: "M25", value: "Invited", display_value: "Invited", value_type: "text" },
            N: { coordinate: "N25", value: "Afternoon", display_value: "Afternoon", value_type: "text" },
          },
        },
      ],
      total: 2,
      page: 1,
      page_size: 50,
      total_pages: 1,
    };

    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return {
          status: 200,
          headers: { etag: '"s4-h123456-t100-src1-ok"' },
          data: {
            revision: "s4-h123456-t100-src1-ok",
            snapshot_revision: 4,
            active_sources_count: 1,
            sync_enabled: true,
            poll_interval_seconds: 8,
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

    const custView = renderApp("/customers");

    // 1. No raw spreadsheet table or Refresh button exists; KPI totals & cards render
    expect(await screen.findByText("Anitha Krishnan")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Refresh$/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Export Excel/i })).toBeInTheDocument();
    expect(screen.getByText("225.5 g")).toBeInTheDocument();
    expect(screen.getByText("3.5 cts")).toBeInTheDocument();
    expect(screen.getByText("40 g")).toBeInTheDocument();
    expect(screen.getByText("Category Distribution")).toBeInTheDocument();
    expect(screen.getByText("Source Distribution")).toBeInTheDocument();
    expect(screen.getByText("Event Dates & Sessions (M/A/E)")).toBeInTheDocument();

    // 2. Drill-down filtering & search triggers exact backend query parameters
    fireEvent.change(screen.getByLabelText(/Search customers/i), { target: { value: "CHR-1001" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("search=CHR-1001"));

    fireEvent.change(screen.getByLabelText(/Filter by Category/i), { target: { value: "VIP HNI" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("category=VIP+HNI"));

    fireEvent.change(screen.getByLabelText(/Filter by Source/i), { target: { value: "Padi" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("source=Padi"));

    fireEvent.change(screen.getByLabelText(/Filter by Date/i), { target: { value: "feb7" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("event_date=feb7"));

    fireEvent.change(screen.getByLabelText(/Filter by Session/i), { target: { value: "E" } });
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining("session=E"));

    // 3. Slide-over profile drawer displays all 13 fields cleanly + distinct Col L (Morning) vs Col N (Evening)
    fireEvent.click(screen.getByRole("button", { name: /View profile for Anitha Krishnan/i }));
    const drawer = await screen.findByRole("dialog", { name: "Anitha Krishnan" });
    expect(drawer).toHaveTextContent("CHR-1001");
    expect(drawer).toHaveTextContent("9840777888");
    expect(drawer).toHaveTextContent("Meera Krishnan");
    expect(drawer).toHaveTextContent("150.5 g");
    expect(drawer).toHaveTextContent("2.5 cts");
    expect(drawer).toHaveTextContent("15 g");
    expect(drawer).toHaveTextContent("Confirmed");
    expect(drawer).toHaveTextContent("Morning");
    expect(drawer).toHaveTextContent("Attended");
    expect(drawer).toHaveTextContent("Evening");
    expect(drawer).toHaveTextContent("Chennai");
    // Internal sheet row/cell coordinates & edit button remain hidden from business profile drawer
    expect(drawer).not.toHaveTextContent("O24");
    expect(screen.queryByRole("button", { name: /Edit Details/i })).not.toBeInTheDocument();

    custView.unmount();

    // 4. Graceful zero-customer state renders cleanly without charts or fake placeholder records
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        return { data: { revision: "s3-empty", active_sources_count: 1, sync_enabled: true, poll_interval_seconds: 8 } } as any;
      }
      if (url.startsWith("/sheets-sync/section-b")) {
        return {
          data: {
            has_snapshot: true,
            revision_number: 3,
            columns: mockSectionB.columns.slice(0, 13),
            source_options: ["Chromepet"],
            category_options: [],
            analytics: {
              total_customers: 0,
              total_gold_weight: 0,
              total_diamond_cts: 0,
              total_silver_weight: 0,
              feb6_count: 0,
              feb7_count: 0,
              category_distribution: [],
              source_distribution: [],
              date_distribution: [],
              session_distribution: [],
            },
            items: [],
            total: 0,
            page: 1,
            page_size: 50,
            total_pages: 1,
          },
        } as any;
      }
      return { data: [] } as any;
    });

    renderApp("/customers");
    expect(await screen.findByText(/No Customer Records Synced Yet/i)).toBeInTheDocument();
    expect(screen.queryByText("Category Distribution")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Refresh$/i })).not.toBeInTheDocument();
    const catSelect = screen.getByLabelText(/Filter by Category/i) as HTMLSelectElement;
    const catOptionTexts = Array.from(catSelect.options).map((o) => o.value);
    expect(catOptionTexts).toEqual([
      "",
      "New HNI",
      "Existing Swarna Mahal customer",
      "Pothys textile HNI",
      "Top vendor",
      "Other",
    ]);
  });

  it("formats INR currency and badge variants accurately", () => {
    expect(formatINR(645000)).toContain("6,45,000");
    expect(statusVariant("Confirmed")).toBe("success");
    expect(statusVariant("ambiguous")).toBe("warning");
    expect(statusVariant("No-show")).toBe("danger");
  });

  it("removes Settings from navigation and redirects /settings cleanly to Dashboard", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/snapshot") {
        return {
          data: {
            has_snapshot: true,
            section_a_present: true,
            section_a_columns: [
              { key: "source", label: "Source", col_index: 2, col_letter: "B" },
              { key: "invite_target", label: "Invite target", col_index: 3, col_letter: "C" },
            ],
            section_a_rows: [],
            section_a_totals: null,
            section_b_meta: { columns: [], non_empty_row_count: 0 },
          },
        } as any;
      }
      return { data: { kpis: {}, source_progress: [] } } as any;
    });

    localStorage.setItem("hna_access_token", "mock-jwt-token");
    localStorage.setItem("hna_user", JSON.stringify(mockUser));

    renderApp("/settings");
    expect(await screen.findByText("Branch-Wise Invitation Progress")).toBeInTheDocument();
    expect(screen.queryByText("Google Sheets Sync Status")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Settings/i })).not.toBeInTheDocument();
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

    expect(await screen.findByText("Branch-Wise Invitation Progress")).toBeInTheDocument();
    expect(postSpy).toHaveBeenCalledWith("/auth/login", { username: "HNA_TRACKER", password: "test-secret" });

    firstRender.unmount();
    renderApp("/");
    expect(await screen.findByText("Branch-Wise Invitation Progress")).toBeInTheDocument();

    // Clicking Logout asks for confirmation first; Cancel keeps session active; Confirm Logout logs out
    fireEvent.click((await screen.findAllByRole("button", { name: /^Logout$/i }))[0]);
    expect(await screen.findByText(/Are you sure you want to log out of HNA Tracker\?/i)).toBeInTheDocument();
    expect(postSpy).not.toHaveBeenCalledWith("/auth/logout");

    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/i }));
    expect(screen.queryByText(/Are you sure you want to log out of HNA Tracker\?/i)).not.toBeInTheDocument();
    expect(localStorage.getItem("hna_access_token")).toBe("live-jwt-token");

    fireEvent.click((await screen.findAllByRole("button", { name: /^Logout$/i }))[0]);
    fireEvent.click(await screen.findByRole("button", { name: /^Confirm Logout$/i }));
    expect(await screen.findByText(/HNA Tracker Sign In/i)).toBeInTheDocument();
    expect(localStorage.getItem("hna_access_token")).toBeNull();
    expect(postSpy).toHaveBeenCalledWith("/auth/logout");
  });

  it("updates D7 (123 -> 150) automatically via 8s ETag/304 polling without manual refresh and shows sync error safely", async () => {
    let rev = "s1-h11111-t100-src1-ok";
    let d7Val: number | null = 123;
    let c7Val: number | null = 300;
    let totalPersonal: number | null = 123;
    let snapError: string | null = null;
    let snapshotFetchCount = 0;
    let notModifiedCount = 0;
    const seenIfNoneMatch: string[] = [];

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string, config?: any) => {
      if (url === "/auth/me") return { data: mockUser } as any;
      if (url === "/sheets-sync/live-revision") {
        const reqEtag = config?.headers?.["If-None-Match"];
        if (reqEtag) seenIfNoneMatch.push(reqEtag);
        const currentEtag = `"${rev}"`;
        if (reqEtag && reqEtag === currentEtag) {
          notModifiedCount += 1;
          return { status: 304, headers: { etag: currentEtag }, data: "" } as any;
        }
        return {
          status: 200,
          headers: { etag: currentEtag },
          data: {
            revision: rev,
            snapshot_revision: rev.startsWith("s1-") ? 1 : 2,
            active_sources_count: 1,
            last_synced_at: "2026-12-30T12:00:00Z",
            last_run_status: snapError ? "error" : "completed",
            last_sync_status: snapError ? "error" : "synced",
            last_error_message: snapError,
            sync_enabled: true,
            poll_interval_seconds: 8,
          },
        } as any;
      }
      if (url === "/sheets-sync/snapshot") {
        snapshotFetchCount += 1;
        return {
          data: {
            has_snapshot: true,
            source_id: 1,
            snapshot_id: rev.startsWith("s1-") ? 10 : 11,
            revision_number: rev.startsWith("s1-") ? 1 : 2,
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
    expect(await screen.findByText("Branch-Wise Invitation Progress")).toBeInTheDocument();
    expect((await screen.findAllByText("123")).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("300").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByTitle(/Google Sheet D20 formula: =SUM\(D7:D19\)/i)).toBeInTheDocument();
    const snapshotCountBeforeNoopCheck = snapshotFetchCount;

    // Poll with unchanged revision returns HTTP 304 and does NOT refetch snapshot/dashboard queries
    window.dispatchEvent(new Event("visibilitychange"));
    await vi.waitFor(() => expect(notModifiedCount).toBeGreaterThanOrEqual(1));
    expect(snapshotFetchCount).toBe(snapshotCountBeforeNoopCheck);

    // Simulate automatic background revision update detected without manual Refresh click
    rev = "s2-h22222-t200-src1-ok";
    d7Val = 150;
    c7Val = 350;
    totalPersonal = 150;
    window.dispatchEvent(new Event("visibilitychange"));

    expect((await screen.findAllByText("150")).length).toBeGreaterThanOrEqual(2);
    expect((await screen.findAllByText("350")).length).toBeGreaterThanOrEqual(2);
    expect(seenIfNoneMatch.length).toBeGreaterThanOrEqual(2);

    // Sync failure shows visible warning while retaining last valid snapshot values
    view.unmount();
    snapError = "Google Sheets API temporarily unreachable";
    rev = "s2-h22222-t200-src1-err";
    renderApp("/");
    expect((await screen.findAllByText(/Google Sheets API temporarily unreachable/i)).length).toBeGreaterThanOrEqual(1);
    expect((await screen.findAllByText("150")).length).toBeGreaterThanOrEqual(2);
  });
});
